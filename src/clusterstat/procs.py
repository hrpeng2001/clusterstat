"""Who is using each node: per-user process counts, CPU and memory.

CPU is measured, not taken from ``ps %CPU`` (which is a lifetime average): the
remote side reads ``/proc/<pid>/stat`` twice, ``sample.seconds`` apart, and we sum
the CPU ticks each user's processes used in between. 100 % = one core busy.

Known limits of a short sample: CPU used by a process that starts *and* exits inside
the interval is not seen, and a process that starts after the owner list is taken is
shown as user "?" (hidden with the system accounts unless ``--system``).

Memory is the sum of resident set sizes (RSS). Shared pages are counted once per
process, so a user's total can exceed what they really hold; treat it as an upper bound.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .ssh import OK, SshResult, first, parse_kv, run_on_hosts, to_float

GIB = 1024.0 ** 3
ACTIVE_STATES = ("R", "D")

REMOTE_SCRIPT = r"""
export LC_ALL=C
echo CLK_TCK=$(getconf CLK_TCK)
echo PAGESIZE=$(getconf PAGESIZE)
echo NCPU=$(nproc)
snap() {
  # pid,state,utime+stime,rss_pages ; strip "pid (comm) " first since comm may contain spaces
  # BEGINFILE/ERRNO (gawk): skip processes that exit during the scan instead of aborting
  awk -v tag="$1" 'BEGINFILE { if (ERRNO) nextfile }
      {pid=$1; sub(/^.*\) /, ""); print tag "=" pid "," $1 "," ($12+$13) "," $22}' \
      /proc/[0-9]*/stat 2>/dev/null
}
echo T1=$(date +%s.%N)
snap S1
sleep __SECONDS__
echo T2=$(date +%s.%N)
snap S2
ps -eo pid=,uid=,user:32= 2>/dev/null | awk '{print "U=" $1 "," $2 "," $3}'
echo END=1
"""


def remote_script(seconds: float = 1.0) -> str:
    return REMOTE_SCRIPT.replace("__SECONDS__", "%g" % max(0.05, float(seconds)))


def _snap(lines: Sequence[str]) -> Dict[str, tuple]:
    out = {}
    for ln in lines:
        p = ln.split(",")
        if len(p) != 4:
            continue
        try:
            out[p[0]] = (p[1], float(p[2]), float(p[3]))
        except ValueError:
            continue
    return out


def parse_proc_output(text: str) -> Dict[str, Any]:
    """Per-user usage on one node from the remote script output.

    Returns ``{"users": {user: {...}}, "total_processes", "active_processes",
    "cpu_used_cores", "interval_s"}``.
    """
    kv = parse_kv(text)
    clk = to_float(first(kv, "CLK_TCK")) or 100.0
    page = to_float(first(kv, "PAGESIZE")) or 4096.0
    ncpu = to_float(first(kv, "NCPU")) or 1.0
    t1, t2 = to_float(first(kv, "T1")), to_float(first(kv, "T2"))
    interval = (t2 - t1) if (t1 is not None and t2 is not None and t2 > t1) else None
    s1, s2 = _snap(kv.get("S1", [])), _snap(kv.get("S2", []))
    owner, uids = {}, {}
    for ln in kv.get("U", []):
        p = [x.strip() for x in ln.split(",")]
        if len(p) == 3:
            owner[p[0]] = p[2]
            uids[p[2]] = to_float(p[1])

    users: Dict[str, Dict[str, Any]] = {}
    total = active = 0
    cpu_sum = 0.0
    for pid, (state, ticks2, rss) in s2.items():
        user = owner.get(pid, "?")
        u = users.setdefault(user, {"processes": 0, "active": 0, "cpu_pct": 0.0, "rss_gb": 0.0})
        u["processes"] += 1
        total += 1
        if state[:1] in ACTIVE_STATES:
            u["active"] += 1
            active += 1
        if interval:
            prev = s1.get(pid)
            if prev:
                dticks = ticks2 - prev[1]
            else:  # started during the interval: all its ticks are recent, but never more than
                dticks = min(ticks2, clk * interval * ncpu)  # all cores for the whole interval
            pct = max(0.0, 100.0 * dticks / clk / interval)
            u["cpu_pct"] += pct
            cpu_sum += pct
        u["rss_gb"] += rss * page / GIB
    for name, u in users.items():
        uid = uids.get(name)
        u["uid"] = int(uid) if uid is not None else None
        u["cpu_pct"] = round(u["cpu_pct"], 1)
        u["rss_gb"] = round(u["rss_gb"], 2)
    return {
        "users": users,
        "total_processes": total,
        "active_processes": active,
        "cpu_used_cores": round(cpu_sum / 100.0, 2) if interval else None,
        "interval_s": round(interval, 3) if interval else None,
    }


def _sort_key(sort: str):
    keys = {
        "cpu": lambda kv: (-kv[1]["cpu_pct"], -kv[1]["rss_gb"], kv[0]),
        "mem": lambda kv: (-kv[1]["rss_gb"], -kv[1]["cpu_pct"], kv[0]),
        "procs": lambda kv: (-kv[1]["processes"], kv[0]),
        "active": lambda kv: (-kv[1]["active"], -kv[1]["cpu_pct"], kv[0]),
    }
    if sort not in keys:
        raise ValueError("sort must be one of %s" % sorted(keys))
    return keys[sort]


def node_record(r: SshResult, node: str) -> Dict[str, Any]:
    rec = {"node": node, "host": r.host, "status": r.status, "error": r.error,
           "total_processes": None, "active_processes": None, "cpu_used_cores": None,
           "interval_s": None, "users": {}}
    if r.ok:
        parsed = parse_proc_output(r.stdout)
        rec.update(parsed)
        if not parsed["total_processes"]:
            rec["status"], rec["error"] = "error", "no processes parsed"
    return rec


def get_procs(hosts: Sequence[str], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One record per host with a ``users`` dict (all users; filter at display time)."""
    from .config import short_name
    seconds = float(cfg.get("sample", {}).get("seconds", 1.0))
    ssh_cfg = dict(cfg.get("ssh", {}))
    ssh_cfg["timeout"] = float(ssh_cfg.get("timeout", 25)) + seconds
    results = run_on_hosts(hosts, remote_script(seconds), ssh_cfg)
    domain = cfg.get("domain", "") or ""
    return [node_record(r, short_name(r.host, domain)) for r in results]


DEFAULT_SYSTEM = {"system_uid_max": 999, "system_users": ["splunkfwd"]}


def is_system_user(user: str, d: Dict[str, Any], sys_cfg: Optional[Dict[str, Any]] = None) -> bool:
    """Service accounts: UID <= system_uid_max, a name in system_users, or unknown owner."""
    c = dict(DEFAULT_SYSTEM, **(sys_cfg or {}))
    if user == "?" or user in c["system_users"]:
        return True
    uid = d.get("uid")
    return uid is not None and uid <= c["system_uid_max"]


def _keep(user: str, d: Dict[str, Any], users: Optional[Sequence[str]], include_system: bool,
          sys_cfg: Optional[Dict[str, Any]]) -> bool:
    if users:
        return user in users
    return include_system or not is_system_user(user, d, sys_cfg)


def node_summary(records: Sequence[Dict[str, Any]], users: Optional[Sequence[str]] = None,
                 top: int = 5, sort: str = "cpu", include_system: bool = False,
                 sys_cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """One row per node with its top users (by ``sort``)."""
    rows = []
    key = _sort_key(sort)
    for r in records:
        picked = [(u, d) for u, d in r["users"].items() if _keep(u, d, users, include_system, sys_cfg)]
        picked.sort(key=key)
        rows.append({
            "node": r["node"], "status": r["status"], "error": r["error"],
            "total_processes": r["total_processes"], "active_processes": r["active_processes"],
            "cpu_used_cores": r["cpu_used_cores"],
            "top_users": [dict(user=u, **d) for u, d in picked[:top]],
        })
    return rows


def user_summary(records: Sequence[Dict[str, Any]], users: Optional[Sequence[str]] = None,
                 sort: str = "cpu", include_system: bool = False,
                 sys_cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """One row per user, summed over nodes, with a per-node breakdown."""
    agg: Dict[str, Dict[str, Any]] = {}
    for r in records:
        if r["status"] != OK:
            continue
        for u, d in r["users"].items():
            if not _keep(u, d, users, include_system, sys_cfg):
                continue
            a = agg.setdefault(u, {"uid": d.get("uid"), "processes": 0, "active": 0, "cpu_pct": 0.0, "rss_gb": 0.0, "nodes": []})
            for k in ("processes", "active", "cpu_pct", "rss_gb"):
                a[k] += d[k]
            a["nodes"].append(dict(node=r["node"], **d))
    rows = sorted(agg.items(), key=_sort_key(sort))
    out = []
    for u, a in rows:
        a["cpu_pct"] = round(a["cpu_pct"], 1)
        a["rss_gb"] = round(a["rss_gb"], 2)
        a["nodes"].sort(key=lambda d: (-d["cpu_pct"], -d["processes"]))
        out.append(dict(user=u, **a))
    return out


def fmt_user(d: Dict[str, Any]) -> str:
    """``alice 3.2c 12.1G (40/2)`` -> cores busy, RSS, processes/active."""
    return "%s %.1fc %.1fG (%d/%d)" % (d.get("user", d.get("node")), d["cpu_pct"] / 100.0, d["rss_gb"],
                                      d["processes"], d["active"])
