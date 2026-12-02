"""Opt-in integration test using an isolated, disposable PostgreSQL container."""
import os
from contextlib import closing
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
import uuid


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/migration_setup.py'


@unittest.skipUnless(os.environ.get('LOOP_RUN_POSTGRES_TESTS') == '1',
                     'set LOOP_RUN_POSTGRES_TESTS=1 to run the Docker PostgreSQL test')
class PostgreSQLMigrationTests(unittest.TestCase):
    def test_failed_tenant_migration_can_be_recovered(self):
        try:
            import psycopg2
        except ImportError:
            self.fail('Install psycopg2 to run the optional PostgreSQL integration test')

        name = 'loop-migration-test-' + uuid.uuid4().hex
        password = secrets.token_hex(16)
        def docker(*args):
            return subprocess.run(['docker', *args], capture_output=True, text=True,
                                  env=dict(os.environ, POSTGRES_PASSWORD=password),
                                  timeout=60, check=True)

        # Register cleanup before creation in case the client fails after starting it.
        def remove_container():
            subprocess.run(['docker', 'rm', '-f', name], capture_output=True,
                           text=True, timeout=60, check=False)
        self.addCleanup(remove_container)
        docker('run', '--detach', '--rm', '--pull=never', '--name', name,
               '-e', 'POSTGRES_PASSWORD',
               '-p', '127.0.0.1::5432', 'postgres:16-alpine')
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            probe = subprocess.run(['docker', 'exec', name, 'pg_isready', '-U', 'postgres'],
                                   capture_output=True, timeout=10)
            if probe.returncode == 0:
                break
            time.sleep(1)
        else:
            self.fail('Disposable PostgreSQL did not become ready within 60 seconds')
        port = int(docker('port', name, '5432/tcp').stdout.strip().rsplit(':', 1)[1])
        for tenant in ('tenant_a', 'tenant_b'):
            docker('exec', name, 'createdb', '-U', 'postgres', tenant)

        def connect(tenant):
            return psycopg2.connect(host='127.0.0.1', port=port, user='postgres',
                                    password=password, dbname=tenant)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run([sys.executable, str(SCRIPT), '--root', str(root)],
                           check=True, capture_output=True, text=True)
            versions = root / 'migrations' / 'versions'
            (versions / '001_initial.py').write_text('''\
from alembic import op
import sqlalchemy as sa
revision = "001"
down_revision = None
branch_labels = None
depends_on = None
def upgrade():
    op.create_table("widgets", sa.Column("id", sa.Integer, primary_key=True))
def downgrade():
    op.drop_table("widgets")
''')
            (versions / '002_expand.py').write_text('''\
from alembic import op
import sqlalchemy as sa
revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None
def upgrade():
    if op.get_bind().execute(sa.text("SELECT count(*) FROM widgets WHERE id = 42")).scalar():
        raise RuntimeError("fixture data blocks migration")
    op.add_column("widgets", sa.Column("label", sa.Text, nullable=True))
def downgrade():
    op.drop_column("widgets", "label")
''')

            def migrate(tenant, action, target):
                url = f'postgresql+psycopg2://postgres:{password}@127.0.0.1:{port}/{tenant}'
                return subprocess.run([sys.executable, '-m', 'alembic', action, target],
                                      cwd=root, env=dict(os.environ, LOOP_DATABASE_URL=url),
                                      capture_output=True, text=True, timeout=60)

            def state(tenant):
                with closing(connect(tenant)) as conn, conn, conn.cursor() as cur:
                    cur.execute('SELECT version_num FROM alembic_version')
                    revision = cur.fetchone()[0]
                    cur.execute("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'widgets' ORDER BY ordinal_position")
                    return revision, cur.fetchall()

            for tenant in ('tenant_a', 'tenant_b'):
                result = migrate(tenant, 'upgrade', '001')
                self.assertEqual(result.returncode, 0, result.stderr)
            with closing(connect('tenant_b')) as conn, conn, conn.cursor() as cur:
                cur.execute('INSERT INTO widgets (id) VALUES (42)')
            success = migrate('tenant_a', 'upgrade', 'head')
            self.assertEqual(success.returncode, 0, success.stderr)
            failed = migrate('tenant_b', 'upgrade', 'head')
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('fixture data blocks migration', failed.stderr)
            self.assertEqual(state('tenant_a')[0], '002')
            self.assertEqual(state('tenant_b')[0], '001')
            self.assertEqual([c[0] for c in state('tenant_b')[1]], ['id'])
            with closing(connect('tenant_b')) as conn, conn, conn.cursor() as cur:
                cur.execute('DELETE FROM widgets WHERE id = 42')
            self.assertEqual(migrate('tenant_b', 'upgrade', 'head').returncode, 0)
            for tenant in ('tenant_a', 'tenant_b'):
                for action, target in (('downgrade', '001'), ('upgrade', 'head')):
                    result = migrate(tenant, action, target)
                    self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(state('tenant_a'), state('tenant_b'))
            self.assertEqual(state('tenant_a')[0], '002')
            self.assertEqual([c[0] for c in state('tenant_a')[1]], ['id', 'label'])


if __name__ == '__main__':
    unittest.main()
