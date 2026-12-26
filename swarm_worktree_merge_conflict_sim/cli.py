"""CLI entrypoint for swarm-worktree-merge-conflict-sim."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import LineEdit, MergeSimConfig, WorkerPatch, WorktreeSimError, simulate_swarm_merge


def _demo_patches() -> List[WorkerPatch]:
    return [
        WorkerPatch(
            "worker-docs",
            "wt/docs",
            [LineEdit("README.md", 1, 20)],
        ),
        WorkerPatch(
            "worker-auth",
            "wt/auth",
            [LineEdit("src/server.py", 40, 58), LineEdit("src/auth.py", 1, 35)],
        ),
        WorkerPatch(
            "worker-metrics",
            "wt/metrics",
            [LineEdit("src/server.py", 60, 72), LineEdit("src/server.py", 150, 165)],
            depends_on=("worker-auth",),
        ),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="swarm-worktree-merge-conflict-sim",
        description="Simulate concurrent git worktree edits to predict line conflicts and safe merge order.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in 3-worker swarm merge simulation")
    parser.add_argument("--input", type=str, help="Path to JSON file with list of worker patches or {'patches': [...]}")
    args = parser.parse_args(argv)

    cfg = MergeSimConfig()

    if args.demo:
        rep = simulate_swarm_merge(_demo_patches(), config=cfg)
        print(json.dumps({"demo": True, "report": rep.to_dict()}, indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <path.json> or --demo")

    try:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        rows = raw["patches"] if isinstance(raw, dict) and "patches" in raw else raw
        if not isinstance(rows, list):
            raise WorktreeSimError("Input JSON must be a list or {'patches': [...]}.")
        patches = [WorkerPatch.from_dict(r) for r in rows]
        rep = simulate_swarm_merge(patches, config=cfg)
    except (OSError, json.JSONDecodeError, KeyError, WorktreeSimError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(rep.to_dict(), indent=2))
    return 0 if rep.conflict_free else 1


if __name__ == "__main__":
    raise SystemExit(main())
