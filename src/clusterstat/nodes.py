"""Per-node hardware and usage: CPU, load, memory, swap, GPUs.

The remote side only prints ``KEY=value`` lines with standard Linux tools; all
parsing happens here, so no Python is needed on the nodes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .ssh import OK, END_MARKER, SshResult, first, parse_kv, run_on_hosts, to_float

GIB = 1024.0 ** 3

REMOTE_SCRIPT = r"""
export LC_ALL=C
echo HOSTNAME=$(hostname -f 2>/dev/null || hostname)
echo CPU_CORES=$(nproc 2>/dev/null)
echo CPU_MODEL=$(lscpu 2>/dev/null | awk -F: '/^Model name/ {sub(/^[ \t]+/, "", $2); print $2; exit}')
echo LOADAVG=$(cat /proc/loadavg)
echo UPTIME=$(cut -d' ' -f1 /proc/uptime)
echo CPU1=$(head -1 /proc/stat)
sleep __SECONDS__
echo CPU2=$(head -1 /proc/stat)
free -b | awk '/^Mem:/ {print "MEM_TOTAL="$2; print "MEM_USED="$3; print "MEM_FREE="$4; print "MEM_AVAIL="$7}
               /^Swap:/ {print "SWAP_TOTAL="$2; print "SWAP_USED="$3}'
NV=$(command -v nvidia-smi 2>/dev/null || { [ -x /usr/bin/nvidia-smi ] && echo /usr/bin/nvidia-smi; })
if [ -n "$NV" ]; then
  echo GPU_TOOL=1
  timeout 10 "$NV" --query-gpu=index,name,memory.used,memory.total,utilization.gpu \
      --format=csv,noheader,nounits 2>/dev/null | sed 's/^/GPU=/'
fi
echo END=1
"""

# Column order for tables / CSV.
COLUMNS = [
    "node", "status", "error", "hostname",
    "cpu_model", "cpu_cores", "load_1m", "load_5m", "load_15m", "load_per_core",
    "cpu_used_pct", "cpu_idle_cores",
    "mem_total_gb", "mem_used_gb", "mem_available_gb", "mem_used_pct", "mem_available_pct",
    "swap_total_gb", "swap_used_gb",
    "gpu_count", "gpu_names", "gpu_mem_total_gb", "gpu_mem_used_gb", "gpu_mem_used_pct", "gpu_util_pct",
    "uptime_days", "host",
]


def remote_script(seconds: float = 1.0) -> str:
    return REMOTE_SCRIPT.replace("__SECONDS__", "%g" % max(0.05, float(seconds)))


def _pct(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or not b:
        return None
    return round(100.0 * a / b, 2)


def _gb(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x / GIB, 2)


def cpu_used_pct(line1: str, line2: str) -> Optional[float]:
    """Busy % between two ``/proc/stat`` "cpu" lines (iowait counts as idle)."""
    def parse(line: str):
        f = line.split()
        if len(f) < 5 or f[0] != "cpu":
            return None
        v = [int(x) for x in f[1:9]] + [0] * max(0, 8 - len(f[1:9]))
        user, nice, system, idle, iowait, irq, softirq, steal = v[:8]
        return idle + iowait, user + nice + system + idle + iowait + irq + softirq + steal
    try:
        a, b = parse(line1), parse(line2)
    except ValueError:
        return None
    if a is None or b is None:
        return None
    dt, di = b[1] - a[1], b[0] - a[0]
    if dt <= 0:
        return None
    return round(100.0 * (dt - di) / dt, 2)


def parse_gpu_line(line: str) -> Dict[str, Any]:
    """``"0, NVIDIA A100, 123, 40960, 5"`` -> dict (names may contain commas)."""
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 5:
        return {"index": None, "name": line.strip(), "mem_used_mb": None, "mem_total_mb": None, "util_pct": None}
    return {
        "index": to_float(parts[0]),
        "name": ", ".join(parts[1:-3]),
        "mem_used_mb": to_float(parts[-3]),
        "mem_total_mb": to_float(parts[-2]),
        "util_pct": to_float(parts[-1]),
    }


def empty_record(host: str, node: str, status: str, error: str) -> Dict[str, Any]:
    rec = {c: None for c in COLUMNS}
    rec.update(node=node, host=host, status=status, error=error, gpus=[])
    return rec


def parse_node_output(host: str, node: str, text: str) -> Dict[str, Any]:
    """Turn the remote script's output into one node record."""
    kv = parse_kv(text)
    rec = empty_record(host, node, OK, "")
    rec["hostname"] = first(kv, "HOSTNAME") or None
    rec["cpu_model"] = first(kv, "CPU_MODEL") or None
    cores = to_float(first(kv, "CPU_CORES"))
    rec["cpu_cores"] = int(cores) if cores else None

    la = first(kv, "LOADAVG").split()
    rec["load_1m"], rec["load_5m"], rec["load_15m"] = (to_float(x) for x in (la + ["", "", ""])[:3])
    if rec["load_1m"] is not None and cores:
        rec["load_per_core"] = round(rec["load_1m"] / cores, 3)

    used = cpu_used_pct(first(kv, "CPU1"), first(kv, "CPU2"))
    rec["cpu_used_pct"] = used
    if used is not None and cores:
        rec["cpu_idle_cores"] = round(cores * (100.0 - used) / 100.0, 1)

    mt, mu, ma = (to_float(first(kv, k)) for k in ("MEM_TOTAL", "MEM_USED", "MEM_AVAIL"))
    rec["mem_total_gb"], rec["mem_used_gb"], rec["mem_available_gb"] = _gb(mt), _gb(mu), _gb(ma)
    rec["mem_used_pct"], rec["mem_available_pct"] = _pct(mu, mt), _pct(ma, mt)
    rec["swap_total_gb"] = _gb(to_float(first(kv, "SWAP_TOTAL")))
    rec["swap_used_gb"] = _gb(to_float(first(kv, "SWAP_USED")))

    up = to_float(first(kv, "UPTIME"))
    rec["uptime_days"] = None if up is None else round(up / 86400.0, 1)

    gpus = [parse_gpu_line(g) for g in kv.get("GPU", [])]
    rec["gpus"] = gpus
    rec["gpu_count"] = len(gpus)
    if gpus:
        rec["gpu_names"] = "; ".join(g["name"] for g in gpus)
        used_mb = sum(g["mem_used_mb"] or 0 for g in gpus)
        total_mb = sum(g["mem_total_mb"] or 0 for g in gpus)
        rec["gpu_mem_used_gb"] = round(used_mb / 1024.0, 2)
        rec["gpu_mem_total_gb"] = round(total_mb / 1024.0, 2)
        rec["gpu_mem_used_pct"] = _pct(used_mb, total_mb)
        utils = [g["util_pct"] for g in gpus if g["util_pct"] is not None]
        rec["gpu_util_pct"] = round(sum(utils) / len(utils), 1) if utils else None
    elif first(kv, "GPU_TOOL"):
        rec["error"] = "nvidia-smi present but returned no GPUs"

    if rec["cpu_cores"] is None or rec["mem_total_gb"] is None:
        rec["status"] = "error"
        rec["error"] = "incomplete output (missing CPU or memory fields)"
    return rec


def record_from_result(r: SshResult, node: str) -> Dict[str, Any]:
    if not r.ok:
        return empty_record(r.host, node, r.status, r.error)
    return parse_node_output(r.host, node, r.stdout)


def get_nodes(hosts: Sequence[str], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Query every host; one record per host in the given order."""
    from .config import short_name
    seconds = float(cfg.get("sample", {}).get("seconds", 1.0))
    ssh_cfg = dict(cfg.get("ssh", {}))
    ssh_cfg["timeout"] = float(ssh_cfg.get("timeout", 25)) + seconds
    results = run_on_hosts(hosts, remote_script(seconds), ssh_cfg)
    domain = cfg.get("domain", "") or ""
    return [record_from_result(r, short_name(r.host, domain)) for r in results]


def summarize(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in records if r["status"] == OK]
    s = sum
    return {
        "nodes_total": len(records),
        "nodes_ok": len(ok),
        "nodes_down": [r["node"] for r in records if r["status"] != OK],
        "cores_total": s(r["cpu_cores"] or 0 for r in ok),
        "cores_idle": round(s(r["cpu_idle_cores"] or 0 for r in ok), 1),
        "mem_total_gb": round(s(r["mem_total_gb"] or 0 for r in ok), 1),
        "mem_available_gb": round(s(r["mem_available_gb"] or 0 for r in ok), 1),
        "gpus_total": s(r["gpu_count"] or 0 for r in ok),
    }


__all__ = ["get_nodes", "parse_node_output", "cpu_used_pct", "parse_gpu_line", "summarize",
           "remote_script", "COLUMNS", "END_MARKER"]
