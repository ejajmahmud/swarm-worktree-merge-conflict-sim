"""Concurrent git worktree merge conflict simulator and topological merge planner."""
from .core import (
    LineEdit,
    MergeConflict,
    MergeSimConfig,
    SwarmMergeReport,
    WorkerPatch,
    WorktreeSimError,
    simulate_swarm_merge,
)

__version__ = "0.1.0"
__all__ = [
    "LineEdit",
    "MergeConflict",
    "MergeSimConfig",
    "SwarmMergeReport",
    "WorkerPatch",
    "WorktreeSimError",
    "simulate_swarm_merge",
]
