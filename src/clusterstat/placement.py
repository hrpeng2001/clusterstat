"""Where can a job run? Rank nodes by how many copies of a job they can take now.

Free cores are counted conservatively: the smaller of
  * cores x (1 - measured CPU busy fraction), and
  * cores - 1-minute load average (load also counts processes waiting on I/O),
minus ``reserve_cores``. Free memory is ``MemAvailable`` minus ``reserve_mem_gb``.
This is a snapshot: other people may start jobs a minute later.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from .ssh import OK

COLUMNS = ["node", "slots", "free_cores", "free_mem_gb", "free_gpus", "cpu_cores", "cpu_used_pct",
           "load_1m", "mem_total_gb", "gpu_names"]


def free_gpus(rec: Dict[str, Any], util_max: float = 10, mem_max_pct: float = 10) -> int:
    n = 0
    for g in rec.get("gpus") or []:
        util = g.get("util_pct")
        used, total = g.get("mem_used_mb"), g.get("mem_total_mb")
        mem_pct = 100.0 * used / total if (used is not None and total) else None
        if util is not None and util <= util_max and mem_pct is not None and mem_pct <= mem_max_pct:
            n += 1
    return n


def free_cores(rec: Dict[str, Any], reserve_cores: float = 0) -> Optional[float]:
    cores = rec.get("cpu_cores")
    if not cores:
        return None
    cands = []
    if rec.get("cpu_used_pct") is not None:
        cands.append(cores * (100.0 - rec["cpu_used_pct"]) / 100.0)
    if rec.get("load_1m") is not None:
        cands.append(cores - rec["load_1m"])
    if not cands:
        return None
    return round(max(0.0, min(cands) - reserve_cores), 1)


def suggest(records: Sequence[Dict[str, Any]], cores: float = 1, mem_gb: float = 0, gpus: int = 0,
            reserve_cores: float = 0, reserve_mem_gb: float = 0, gpu_util_max: float = 10,
            gpu_mem_max_pct: float = 10, show_all: bool = False) -> List[Dict[str, Any]]:
    """Nodes that fit at least one job (all reachable nodes if ``show_all``), best first.

    ``slots`` = how many such jobs fit at once on that node.
    """
    if cores <= 0:
        raise ValueError("cores must be > 0")
    rows = []
    for r in records:
        if r.get("status") != OK:
            continue
        fc = free_cores(r, reserve_cores)
        fm = None if r.get("mem_available_gb") is None else round(max(0.0, r["mem_available_gb"] - reserve_mem_gb), 1)
        fg = free_gpus(r, gpu_util_max, gpu_mem_max_pct)
        if fc is None or fm is None:
            continue
        limits = [math.floor(fc / cores + 1e-9)]
        if mem_gb > 0:
            limits.append(math.floor(fm / mem_gb + 1e-9))
        if gpus > 0:
            limits.append(fg // gpus)
        slots = max(0, min(limits))
        if slots < 1 and not show_all:
            continue
        rows.append({
            "node": r["node"], "slots": slots, "free_cores": fc, "free_mem_gb": fm, "free_gpus": fg,
            "cpu_cores": r.get("cpu_cores"), "cpu_used_pct": r.get("cpu_used_pct"),
            "load_1m": r.get("load_1m"), "mem_total_gb": r.get("mem_total_gb"),
            "gpu_names": r.get("gpu_names"), "host": r.get("host"),
        })
    rows.sort(key=lambda d: (-d["slots"], -d["free_cores"], -d["free_mem_gb"], d["node"]))
    return rows
