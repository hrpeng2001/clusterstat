"""Shared storage (NFS etc.) usage, checked with ``df`` on the machine you run on.

No shell is involved: the path goes straight to ``df`` as an argument. ``df`` on a
hung NFS mount can block, so every path gets its own timeout and the paths are
checked in parallel.
"""
from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List, Sequence

from .ssh import ERROR, OK, TIMEOUT, map_hosts, to_float

GIB = 1024.0 ** 3
TIB = 1024.0 ** 4
MISSING = "missing"

COLUMNS = ["path", "status", "error", "used_pct", "used_tb", "available_tb", "total_tb",
           "mountpoint", "filesystem"]


def _empty(path: str, status: str, error: str) -> Dict[str, Any]:
    return {"path": path, "status": status, "error": error, "used_pct": None, "used_tb": None,
            "available_tb": None, "total_tb": None, "mountpoint": None, "filesystem": None}


def parse_df(path: str, text: str) -> Dict[str, Any]:
    """Parse ``df -B1 --output=source,size,used,avail,target`` for one path."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return _empty(path, ERROR, "unexpected df output")
    p = lines[1].split()
    if len(p) < 5:
        return _empty(path, ERROR, "unexpected df output")
    size, used, avail = to_float(p[1]), to_float(p[2]), to_float(p[3])
    denom = (used or 0) + (avail or 0)
    return {
        "path": path, "status": OK, "error": "",
        "used_pct": round(100.0 * (used or 0) / denom, 1) if denom else None,
        "used_tb": round((used or 0) / TIB, 2),
        "available_tb": round((avail or 0) / TIB, 2),
        "total_tb": round((size or 0) / TIB, 2),
        "mountpoint": " ".join(p[4:]),
        "filesystem": p[0],
    }


def query_path(path: str, timeout: float = 20) -> Dict[str, Any]:
    full = os.path.expanduser(path)
    try:
        p = subprocess.run(["df", "-B1", "--output=source,size,used,avail,target", "--", full],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=timeout,
                           env=dict(os.environ, LC_ALL="C"))
    except subprocess.TimeoutExpired:
        return _empty(path, TIMEOUT, "df did not answer within %gs (hung mount?)" % timeout)
    except OSError as e:
        return _empty(path, ERROR, str(e))
    if p.returncode != 0:
        err = p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "df exited %d" % p.returncode
        status = MISSING if "No such file" in err else ERROR
        return _empty(path, status, err)
    return parse_df(path, p.stdout)


def get_storage(paths: Sequence[str], timeout: float = 20) -> List[Dict[str, Any]]:
    return map_hosts(lambda p: query_path(p, timeout), list(paths), max_threads=16)
