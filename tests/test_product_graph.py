import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/product_graph.py"


class ProductGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.folder = self.root / "docs/graph"
        self.folder.mkdir(parents=True)
        (self.root / "app.py").write_text("pass\n")

    def merge(self):
        return subprocess.run(["python3", str(SCRIPT), "--root", str(self.root), "merge", "1"],
                              text=True, capture_output=True)

    def write_patch(self, edges):
        patch = {"story": "S1-01", "sprint": 1,
                 "nodes_added": [{"id": "api", "type": "service", "label": "API", "file": "app.py"},
                                 {"id": "db", "type": "datastore", "label": "DB"}],
                 "edges_added": edges}
        (self.folder / "graph-patch-sprint1-S1-01.yaml").write_text(json.dumps(patch))

    def test_merge_is_repeatable_and_keeps_patches_and_offline_visualization(self):
        self.write_patch([{"from": "api", "to": "db", "type": "stores-in"}])
        first = self.merge()
        self.assertEqual(first.returncode, 0, first.stderr)
        graph = json.loads((self.folder / "product-graph.yaml").read_text())
        self.assertEqual(len(graph["nodes"]), 2)
        self.assertEqual(len(graph["edges"]), 1)
        self.assertTrue((self.folder / "graph-patch-sprint1-S1-01.yaml").is_file())
        html = (self.folder / "product-graph.html").read_text()
        self.assertIn("api", html)
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertFalse((self.folder / "knowledge-graph-sprint1.html").exists())
        self.assertFalse((self.folder / "knowledge-graph-sprint-1-story-S1-01.html").exists())
        self.assertIn('S1-01', html)
        self.assertIn('Filter by story', html)
        self.assertIn('Reset view', html)
        self.assertEqual(self.merge().returncode, 0)
        self.assertEqual(len(json.loads((self.folder / "product-graph.yaml").read_text())["nodes"]), 2)

    def test_new_sprint_preserves_existing_graph_and_legacy_files(self):
        self.write_patch([{"from": "api", "to": "db", "type": "stores-in"}])
        self.assertEqual(self.merge().returncode, 0)
        legacy = self.folder / "knowledge-graph-sprint1.html"
        legacy.write_text('previous user snapshot')
        (self.folder / "graph-patch-sprint2-S2-01.yaml").write_text(json.dumps({
            "story": "S2-01", "sprint": 2,
            "nodes_added": [{"id": "worker", "type": "service", "label": "Worker"}],
            "edges_added": [{"from": "worker", "to": "api", "type": "calls"}]}))
        result = subprocess.run(["python3", str(SCRIPT), "--root", str(self.root), "merge", "2"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(legacy.read_text(), 'previous user snapshot')
        self.assertFalse((self.folder / "knowledge-graph-sprint2.html").exists())
        html = (self.folder / "product-graph.html").read_text()
        self.assertIn('S1-01', html)
        self.assertIn('S2-01', html)
        self.assertEqual(len(json.loads((self.folder / "product-graph.yaml").read_text())["nodes"]), 3)

    def test_unknown_edge_blocks_merge_without_writing_graph(self):
        self.write_patch([{"from": "api", "to": "missing", "type": "calls"}])
        self.assertNotEqual(self.merge().returncode, 0)
        self.assertFalse((self.folder / "product-graph.yaml").exists())

    def test_symlinked_output_is_never_overwritten(self):
        self.write_patch([])
        outside = self.root / 'user-notes.html'
        outside.write_text('keep these notes')
        (self.folder / 'product-graph.html').symlink_to(outside)
        result = self.merge()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(outside.read_text(), 'keep these notes')
        self.assertFalse((self.folder / 'product-graph.yaml').exists())

    def test_sprint_story_cards_require_a_patch_for_each_story(self):
        stories = self.root / 'docs/sprint-1/stories'
        stories.mkdir(parents=True)
        (stories / 'S1-01.md').write_text('# First\n')
        (stories / 'S1-02.md').write_text('# Second\n')
        self.write_patch([])
        result = subprocess.run(["python3", str(SCRIPT), "--root", str(self.root), "merge", "1", "--require-complete"], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('S1-02', result.stderr)
        self.assertFalse((self.folder / 'product-graph.yaml').exists())

    def test_nonstructural_story_patch_remains_in_graph_provenance(self):
        (self.folder / 'graph-patch-sprint1-S1-01.yaml').write_text(json.dumps({
            'story': 'S1-01', 'sprint': 1, 'description': 'Documentation only',
            'nodes_added': [], 'edges_added': []}))
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('S1-01', (self.folder / 'product-graph.html').read_text())
        self.assertEqual(len(json.loads((self.folder / 'product-graph.yaml').read_text())['nodes']), 0)

    def test_story_can_reference_node_added_by_a_later_patch(self):
        first = {"story": "S1-01", "sprint": 1,
                 "nodes_added": [{"id": "api", "type": "service", "label": "API"}],
                 "edges_added": [{"from": "api", "to": "db", "type": "stores-in"}]}
        second = {"story": "S1-02", "sprint": 1,
                  "nodes_added": [{"id": "db", "type": "datastore", "label": "DB"}]}
        (self.folder / "graph-patch-sprint1-S1-01.yaml").write_text(json.dumps(first))
        (self.folder / "graph-patch-sprint1-S1-02.yaml").write_text(json.dumps(second))
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads((self.folder / "product-graph.yaml").read_text())["edges"]), 1)

    def test_changed_applied_patch_is_not_silently_replayed(self):
        self.write_patch([{"from": "api", "to": "db", "type": "stores-in"}])
        self.assertEqual(self.merge().returncode, 0)
        before = (self.folder / "product-graph.yaml").read_text()
        self.write_patch([{"from": "api", "to": "db", "type": "calls"}])
        self.assertNotEqual(self.merge().returncode, 0)
        self.assertEqual((self.folder / "product-graph.yaml").read_text(), before)


    def test_audit_reports_stale_python_function_lines_without_changing_graph(self):
        source = self.root / 'app.py'
        source.write_text('def run():\n    pass\n')
        graph_path = self.folder / 'product-graph.yaml'
        graph_path.write_text(json.dumps({'nodes': [
            {'id': 'run', 'type': 'function', 'label': 'run', 'file': 'app.py', 'line': 1},
            {'id': 'external', 'type': 'service', 'label': 'API', 'file': 'app.py'}], 'edges': []}))
        before = graph_path.read_bytes()
        cmd = ['python3', str(SCRIPT), '--root', str(self.root), 'audit']
        result = subprocess.run(cmd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        findings = {item['id']: item for item in json.loads(result.stdout)['nodes']}
        self.assertEqual(findings['run']['status'], 'match')
        self.assertEqual(findings['external']['status'], 'unverified')
        source.write_text('# new line\ndef run():\n    pass\n')
        result = subprocess.run(cmd, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        findings = {item['id']: item for item in json.loads(result.stdout)['nodes']}
        self.assertEqual(findings['run']['status'], 'stale')
        self.assertEqual(findings['run']['recorded_line'], 1)
        self.assertEqual(findings['run']['actual_line'], 2)
        self.assertEqual(graph_path.read_bytes(), before)

    def test_audit_does_not_guess_between_duplicate_python_definitions(self):
        (self.root / 'app.py').write_text('class A:\n    def run(self): pass\nclass B:\n    def run(self): pass\n')
        (self.folder / 'product-graph.yaml').write_text(json.dumps({'nodes': [
            {'id': 'run', 'type': 'function', 'label': 'run', 'file': 'app.py', 'line': 2}], 'edges': []}))
        result = subprocess.run(['python3', str(SCRIPT), '--root', str(self.root), 'audit'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['nodes'][0]['status'], 'unverified')

    def test_audit_refuses_sources_outside_the_project(self):
        (self.folder / 'product-graph.yaml').write_text(json.dumps({'nodes': [
            {'id': 'escape', 'type': 'function', 'label': 'run', 'file': '../outside.py', 'line': 1}], 'edges': []}))
        result = subprocess.run(['python3', str(SCRIPT), '--root', str(self.root), 'audit'], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outside project', result.stderr)

    def test_later_patch_can_correct_a_source_line_without_changing_old_patch(self):
        (self.root / 'app.py').write_text('def run():\n    pass\n')
        original = self.folder / 'graph-patch-sprint1-S1-01.yaml'
        original.write_text(json.dumps({'sprint': 1, 'story': 'S1-01', 'nodes_added': [
            {'id': 'run', 'type': 'function', 'label': 'run', 'file': 'app.py', 'line': 1}]}))
        self.assertEqual(self.merge().returncode, 0)
        before = original.read_bytes()
        (self.root / 'app.py').write_text('# header\ndef run():\n    pass\n')
        (self.folder / 'graph-patch-sprint2-S2-01.yaml').write_text(json.dumps({
            'sprint': 2, 'story': 'S2-01', 'nodes_modified': [
                {'id': 'run', 'changes': 'Source line moved', 'line': 2}]}))
        result = subprocess.run(['python3', str(SCRIPT), '--root', str(self.root), 'merge', '2'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        graph = json.loads((self.folder / 'product-graph.yaml').read_text())
        self.assertEqual(graph['nodes'][0]['line'], 2)
        self.assertEqual(original.read_bytes(), before)
        result = subprocess.run(['python3', str(SCRIPT), '--root', str(self.root), 'audit'], text=True, capture_output=True)
        self.assertEqual(json.loads(result.stdout)['nodes'][0]['status'], 'match')

    def test_invalid_line_correction_blocks_merge_without_writing(self):
        self.write_patch([])
        self.assertEqual(self.merge().returncode, 0)
        graph = self.folder / 'product-graph.yaml'
        before = graph.read_bytes()
        (self.folder / 'graph-patch-sprint2-S2-01.yaml').write_text(json.dumps({
            'sprint': 2, 'story': 'S2-01', 'nodes_modified': [
                {'id': 'api', 'changes': 'Invalid location', 'line': 0}]}))
        result = subprocess.run(['python3', str(SCRIPT), '--root', str(self.root), 'merge', '2'], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(graph.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
