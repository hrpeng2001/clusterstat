"""Local disks on each node (``df -l``): /, /tmp, /dfs, scratch disks, ..."""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .ssh import OK, SshResult, parse_kv, run_on_hosts, to_float

GIB = 1024.0 ** 3

REMOTE_SCRIPT = r"""
export LC_ALL=C
timeout 15 df -B1 -l --output=source,fstype,size,used,avail,target 2>/dev/null | awk 'NR>1 {
  t=$6; for (i=7; i<=NF; i++) t=t " " $i;
  print "DISK=" $1 "\t" $2 "\t" $3 "\t" $4 "\t" $5 "\t" t }'
echo END=1
"""

COLUMNS = ["node", "mount", "status", "error", "used_pct", "used_gb", "available_gb", "total_gb",
           "fstype", "source", "host"]


def parse_disk_output(text: str, exclude_types: Sequence[str] = (),
                      exclude_prefixes: Sequence[str] = ()) -> List[Dict[str, Any]]:
    out = []
    for line in parse_kv(text).get("DISK", []):
        p = line.split("\t")
        if len(p) != 6:
            continue
        source, fstype, size, used, avail, mount = p
        if fstype in exclude_types:
            continue
        if any(mount == x or mount.startswith(x.rstrip("/") + "/") for x in exclude_prefixes):
            continue
        size_b, used_b, avail_b = to_float(size), to_float(used), to_float(avail)
        if not size_b:
            continue
        # Same definition as df's Use%: used / (used + avail), rounded up by df; we keep 1 decimal.
        denom = (used_b or 0) + (avail_b or 0)
        out.append({
            "mount": mount, "source": source, "fstype": fstype,
            "total_gb": round(size_b / GIB, 1),
            "used_gb": round((used_b or 0) / GIB, 1),
            "available_gb": round((avail_b or 0) / GIB, 1),
            "used_pct": round(100.0 * (used_b or 0) / denom, 1) if denom else None,
        })
    return out


def records_from_result(r: SshResult, node: str, cfg_disks: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not r.ok:
        return [{"node": node, "host": r.host, "mount": None, "status": r.status, "error": r.error,
                 "used_pct": None, "used_gb": None, "available_gb": None, "total_gb": None,
                 "fstype": None, "source": None}]
    rows = parse_disk_output(r.stdout, cfg_disks.get("exclude_types", ()),
                             cfg_disks.get("exclude_mount_prefixes", ()))
    if not rows:
        return [{"node": node, "host": r.host, "mount": None, "status": "error",
                 "error": "df -l returned no local filesystems", "used_pct": None, "used_gb": None,
                 "available_gb": None, "total_gb": None, "fstype": None, "source": None}]
    return [dict(node=node, host=r.host, status=OK, error="", **d) for d in rows]


def get_disks(hosts: Sequence[str], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One record per (node, local filesystem); unreachable nodes give one record with no mount."""
    from .config import short_name
    results = run_on_hosts(hosts, REMOTE_SCRIPT, cfg.get("ssh", {}))
    domain = cfg.get("domain", "") or ""
    rows: List[Dict[str, Any]] = []
    for r in results:
        rows.extend(records_from_result(r, short_name(r.host, domain), cfg.get("disks", {})))
    return rows
