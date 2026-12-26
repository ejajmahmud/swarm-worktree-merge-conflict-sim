"""Unit tests for swarm-worktree-merge-conflict-sim."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from swarm_worktree_merge_conflict_sim import (
    LineEdit,
    MergeSimConfig,
    WorkerPatch,
    WorktreeSimError,
    simulate_swarm_merge,
)
from swarm_worktree_merge_conflict_sim.cli import main as cli_main


class TestSwarmWorktreeMergeConflictSim(unittest.TestCase):
    def test_disjoint_shared_file_edits_merge_cleanly(self) -> None:
        patches = [
            WorkerPatch("w1", "wt/1", [LineEdit("app.py", 5, 15)]),
            WorkerPatch("w2", "wt/2", [LineEdit("app.py", 80, 95)]),
        ]
        rep = simulate_swarm_merge(patches)
        self.assertTrue(rep.conflict_free)
        self.assertEqual(rep.clean_shared_files, ("app.py",))

    def test_overlapping_and_adjacent_hunks_detected(self) -> None:
        patches = [
            WorkerPatch("w1", "wt/1", [LineEdit("api.py", 10, 20)]),
            WorkerPatch("w2", "wt/2", [LineEdit("api.py", 15, 25)]),
            WorkerPatch("w3", "wt/3", [LineEdit("api.py", 27, 32)]),
        ]
        rep = simulate_swarm_merge(patches, config=MergeSimConfig(adjacency_margin=3))
        ctypes = {c.conflict_type for c in rep.conflicts}
        self.assertFalse(rep.conflict_free)
        self.assertIn("OVERLAPPING_LINES", ctypes)
        self.assertIn("ADJACENT_HUNK_COLLISION", ctypes)

    def test_topological_merge_order_respects_dependencies(self) -> None:
        patches = [
            WorkerPatch("w-ui", "wt/ui", [LineEdit("ui.py", 1, 10)], depends_on=("w-api",)),
            WorkerPatch("w-api", "wt/api", [LineEdit("api.py", 1, 10)], depends_on=("w-db",)),
            WorkerPatch("w-db", "wt/db", [LineEdit("db.py", 1, 10)]),
        ]
        rep = simulate_swarm_merge(patches)
        self.assertEqual(rep.merge_order, ("w-db", "w-api", "w-ui"))
        self.assertEqual(len(rep.parallel_waves), 3)

    def test_parallel_waves_batch_independent_workers(self) -> None:
        patches = [
            WorkerPatch("w1", "wt/1", [LineEdit("a.py", 1, 5)]),
            WorkerPatch("w2", "wt/2", [LineEdit("b.py", 1, 5)]),
        ]
        rep = simulate_swarm_merge(patches)
        self.assertEqual(len(rep.parallel_waves), 1)
        self.assertEqual(set(rep.parallel_waves[0]), {"w1", "w2"})

    def test_cyclic_dependency_raises(self) -> None:
        patches = [
            WorkerPatch("a", "wt/a", [LineEdit("a.py", 1, 2)], depends_on=("b",)),
            WorkerPatch("b", "wt/b", [LineEdit("b.py", 1, 2)], depends_on=("a",)),
        ]
        with self.assertRaises(WorktreeSimError):
            simulate_swarm_merge(patches)

    def test_invalid_range_or_duplicate_worker_raises(self) -> None:
        with self.assertRaises(WorktreeSimError):
            LineEdit("x.py", 10, 5)
        with self.assertRaises(WorktreeSimError):
            simulate_swarm_merge([
                WorkerPatch("dup", "wt/1", [LineEdit("a.py", 1, 2)]),
                WorkerPatch("dup", "wt/2", [LineEdit("b.py", 1, 2)]),
            ])

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["demo"])
        self.assertEqual(data["report"]["worker_count"], 3)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "swarm.json"
            p.write_text(
                json.dumps(
                    [
                        {"worker_id": "w1", "branch": "wt/1", "edits": [{"file_path": "a.py", "start_line": 1, "end_line": 4}]},
                        {"worker_id": "w2", "branch": "wt/2", "edits": [{"file_path": "b.py", "start_line": 1, "end_line": 4}]},
                    ]
                ),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(buf2.getvalue())["conflict_free"])


if __name__ == "__main__":
    unittest.main()
