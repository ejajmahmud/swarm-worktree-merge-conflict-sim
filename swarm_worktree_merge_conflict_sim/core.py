"""Core line-interval collision analysis and topological merge ordering for swarms."""
import heapq
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


class WorktreeSimError(ValueError):
    """Raised when worker patches, line ranges, or dependency graphs are invalid."""


@dataclass(frozen=True)
class LineEdit:
    """Single contiguous line-range modification performed by a swarm worker."""

    file_path: str
    start_line: int
    end_line: int
    op: str = "modify"
    symbol: str = ""

    def __post_init__(self) -> None:
        if not self.file_path:
            raise WorktreeSimError("LineEdit.file_path cannot be empty.")
        if self.start_line < 1 or self.end_line < self.start_line:
            raise WorktreeSimError(
                f"Invalid line range [{self.start_line}, {self.end_line}] for '{self.file_path}'."
            )

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LineEdit":
        return cls(
            file_path=str(data["file_path"]),
            start_line=int(data["start_line"]),
            end_line=int(data["end_line"]),
            op=str(data.get("op", "modify")),
            symbol=str(data.get("symbol", "")),
        )


@dataclass(frozen=True)
class WorkerPatch:
    """Collection of edits produced inside an isolated git worktree."""

    worker_id: str
    branch: str
    edits: Sequence[LineEdit]
    depends_on: Tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.worker_id or not self.branch:
            raise WorktreeSimError("worker_id and branch must be non-empty.")

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkerPatch":
        edits = [LineEdit.from_dict(e) for e in data.get("edits", [])]
        deps = tuple(str(d) for d in data.get("depends_on", ()))
        return cls(
            worker_id=str(data["worker_id"]),
            branch=str(data.get("branch", f"wt/{data['worker_id']}")),
            edits=edits,
            depends_on=deps,
        )


@dataclass(frozen=True)
class MergeConflict:
    """Predicted merge collision between two worker patches."""

    file_path: str
    worker_a: str
    worker_b: str
    conflict_type: str
    gap_lines: int
    range_a: Tuple[int, int]
    range_b: Tuple[int, int]
    severity: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "file_path": self.file_path,
            "worker_a": self.worker_a,
            "worker_b": self.worker_b,
            "conflict_type": self.conflict_type,
            "gap_lines": self.gap_lines,
            "range_a": list(self.range_a),
            "range_b": list(self.range_b),
            "severity": self.severity,
        }


@dataclass(frozen=True)
class MergeSimConfig:
    """Simulation configuration for 3-way merge context margin."""

    adjacency_margin: int = 3
    treat_delete_modify_as_hard: bool = True


@dataclass(frozen=True)
class SwarmMergeReport:
    """Predicted conflict matrix and safe topological merge schedule."""

    worker_count: int
    conflict_free: bool
    conflicts: Tuple[MergeConflict, ...]
    clean_shared_files: Tuple[str, ...]
    clean_files: Tuple[str, ...]
    merge_order: Tuple[str, ...]
    parallel_waves: Tuple[Tuple[str, ...], ...]
    rebase_recommendations: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "worker_count": self.worker_count,
            "conflict_free": self.conflict_free,
            "conflict_count": len(self.conflicts),
            "conflicts": [c.to_dict() for c in self.conflicts],
            "clean_shared_files": list(self.clean_shared_files),
            "clean_files": list(self.clean_files),
            "merge_order": list(self.merge_order),
            "parallel_waves": [list(w) for w in self.parallel_waves],
            "rebase_recommendations": list(self.rebase_recommendations),
        }


def _classify_pair(ea: LineEdit, eb: LineEdit, cfg: MergeSimConfig) -> Optional[Tuple[str, int, str]]:
    if max(ea.start_line, eb.start_line) <= min(ea.end_line, eb.end_line):
        return "OVERLAPPING_LINES", 0, "high"
    if ea.end_line < eb.start_line:
        gap = eb.start_line - ea.end_line - 1
    else:
        gap = ea.start_line - eb.end_line - 1
    if gap <= cfg.adjacency_margin:
        sev = "high" if (cfg.treat_delete_modify_as_hard and ("delete" in (ea.op, eb.op))) else "medium"
        return "ADJACENT_HUNK_COLLISION", gap, sev
    return None


def _compute_merge_order(
    patches: Sequence[WorkerPatch],
    conflict_degree: Dict[str, int],
    edit_counts: Dict[str, int],
) -> Tuple[Tuple[str, ...], Tuple[Tuple[str, ...], ...]]:
    ids = [p.worker_id for p in patches]
    id_set = set(ids)
    indegree: Dict[str, int] = {wid: 0 for wid in ids}
    adj: Dict[str, List[str]] = defaultdict(list)

    for p in patches:
        for dep in p.depends_on:
            if dep not in id_set:
                raise WorktreeSimError(f"Worker '{p.worker_id}' depends_on unknown worker '{dep}'.")
            if dep == p.worker_id:
                raise WorktreeSimError(f"Worker '{p.worker_id}' cannot depend on itself.")
            adj[dep].append(p.worker_id)
            indegree[p.worker_id] += 1

    # Priority: fewest conflicts first, then fewer edits (quick clean lands first), then worker_id
    heap: List[Tuple[int, int, str]] = [
        (conflict_degree[wid], edit_counts[wid], wid) for wid in ids if indegree[wid] == 0
    ]
    heapq.heapify(heap)

    order: List[str] = []
    while heap:
        _, _, cur = heapq.heappop(heap)
        order.append(cur)
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, (conflict_degree[nxt], edit_counts[nxt], nxt))

    if len(order) != len(ids):
        raise WorktreeSimError("Cyclic depends_on graph detected across swarm workers.")

    # Build parallel waves where workers in same wave have no dependencies and no conflicts with each other
    waves: List[Tuple[str, ...]] = []
    remaining = list(order)
    done: Set[str] = set()
    deps_map = {p.worker_id: set(p.depends_on) for p in patches}
    files_map = {p.worker_id: {e.file_path for e in p.edits} for p in patches}

    while remaining:
        wave: List[str] = []
        wave_files: Set[str] = set()
        for wid in remaining:
            if deps_map[wid].issubset(done) and files_map[wid].isdisjoint(wave_files):
                wave.append(wid)
                wave_files.update(files_map[wid])
        if not wave:
            # Fallback to single-worker progress if files overlap within same dependency tier
            for wid in remaining:
                if deps_map[wid].issubset(done):
                    wave.append(wid)
                    break
        waves.append(tuple(wave))
        done.update(wave)
        remaining = [w for w in remaining if w not in done]

    return tuple(order), tuple(waves)


def simulate_swarm_merge(
    patches: Sequence[WorkerPatch],
    config: Optional[MergeSimConfig] = None,
) -> SwarmMergeReport:
    """Predict worktree merge conflicts and compute a safe topological merge order."""
    if not patches:
        raise WorktreeSimError("Worker patches list cannot be empty.")

    cfg = config or MergeSimConfig()
    seen_ids: Set[str] = set()
    for p in patches:
        if p.worker_id in seen_ids:
            raise WorktreeSimError(f"Duplicate worker_id '{p.worker_id}'.")
        seen_ids.add(p.worker_id)

    file_workers: Dict[str, Set[str]] = defaultdict(set)
    file_edits: Dict[str, List[Tuple[str, LineEdit]]] = defaultdict(list)
    edit_counts: Dict[str, int] = {}

    for p in patches:
        edit_counts[p.worker_id] = len(p.edits)
        for ed in p.edits:
            file_workers[ed.file_path].add(p.worker_id)
            file_edits[ed.file_path].append((p.worker_id, ed))

    conflicts: List[MergeConflict] = []
    conflicted_files: Set[str] = set()
    conflict_degree: Dict[str, int] = {p.worker_id: 0 for p in patches}

    for fpath, entries in sorted(file_edits.items()):
        n = len(entries)
        for i in range(n):
            wa, ea = entries[i]
            for j in range(i + 1, n):
                wb, eb = entries[j]
                if wa == wb:
                    continue
                res = _classify_pair(ea, eb, cfg)
                if res is not None:
                    ctype, gap, sev = res
                    conflicted_files.add(fpath)
                    conflict_degree[wa] += 1
                    conflict_degree[wb] += 1
                    conflicts.append(
                        MergeConflict(
                            file_path=fpath,
                            worker_a=wa,
                            worker_b=wb,
                            conflict_type=ctype,
                            gap_lines=gap,
                            range_a=(ea.start_line, ea.end_line),
                            range_b=(eb.start_line, eb.end_line),
                            severity=sev,
                        )
                    )

    clean_shared = tuple(
        sorted(f for f, ws in file_workers.items() if len(ws) >= 2 and f not in conflicted_files)
    )
    clean_all = tuple(sorted(f for f in file_workers if f not in conflicted_files))
    merge_order, waves = _compute_merge_order(patches, conflict_degree, edit_counts)
    order_pos = {wid: idx for idx, wid in enumerate(merge_order)}

    rebasers: List[str] = []
    for c in conflicts:
        first, second = (c.worker_a, c.worker_b) if order_pos[c.worker_a] < order_pos[c.worker_b] else (c.worker_b, c.worker_a)
        rebasers.append(
            f"Merge '{first}' first; rebase '{second}' on '{c.file_path}' ({c.conflict_type}, gap={c.gap_lines})."
        )

    return SwarmMergeReport(
        worker_count=len(patches),
        conflict_free=not conflicts,
        conflicts=tuple(conflicts),
        clean_shared_files=clean_shared,
        clean_files=clean_all,
        merge_order=merge_order,
        parallel_waves=waves,
        rebase_recommendations=tuple(dict.fromkeys(rebasers)),
    )
