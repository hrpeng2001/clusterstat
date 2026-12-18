"""Terminal tables (rich). Everything here is display only."""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional, Sequence

from rich import box
from rich.console import Console
from rich.table import Table

from .procs import fmt_user

STATUS_STYLE = {"ok": "green", "unreachable": "red", "timeout": "red", "auth": "magenta",
                "error": "yellow", "missing": "yellow"}


PIPE_WIDTH = 120


def console(no_color: bool = False) -> Console:
    """Terminal width on a terminal; 120 columns when piped (rich would use 80) unless $COLUMNS is set."""
    width = None if (sys.stdout.isatty() or os.environ.get("COLUMNS")) else PIPE_WIDTH
    return Console(no_color=no_color, highlight=False, width=width)


def _table(title: Optional[str]) -> Table:
    """Light style (no vertical borders) so tables fit ~80-column terminals."""
    return Table(title=title, box=box.SIMPLE_HEAD, pad_edge=False, collapse_padding=True,
                 header_style="bold")


def _status(s: str) -> str:
    return "[%s]%s[/]" % (STATUS_STYLE.get(s, "white"), s)


def _lvl(pct: Optional[float], warn: float, crit: float) -> str:
    if pct is None:
        return "white"
    return "red" if pct >= crit else "yellow" if pct >= warn else "green"


def _f(x: Optional[float], fmt: str = "%.1f", none: str = "-") -> str:
    return none if x is None else fmt % x


def _err(r: Dict[str, Any]) -> str:
    return "[dim]%s[/]" % (r.get("error") or "")


def nodes_table(rows: Sequence[Dict[str, Any]], th: Dict[str, float], one_line: bool = False,
                gpu_width: Optional[int] = None) -> Table:
    # Compact so one node fits on one line of a ~90-column terminal; full detail is in --json.
    # one_line (watch): no title, and GPU cells are cut to gpu_width instead of wrapped.
    t = _table(None if one_line else "Nodes")
    num = {"justify": "right", "no_wrap": True}
    for c, kw in [("Node", {"style": "cyan", "no_wrap": True}), ("Status", {"no_wrap": True}),
                  ("CPU%", num), ("Idle", num), ("Load", num), ("Mem used", num), ("Avail", num),
                  ("GPU", {"no_wrap": one_line, "overflow": "ellipsis",
                           "max_width": gpu_width})]:  # the only column that wraps when the terminal is narrow
        t.add_column(c, **kw)
    for r in rows:
        if r["status"] != "ok":
            t.add_row(r["node"], _status(r["status"]), "", "", "", "", "", _err(r))
            continue
        cpu = r["cpu_used_pct"]
        mem = r["mem_used_pct"]
        cc = _lvl(cpu, th["cpu_warn"], th["cpu_crit"])
        mc = _lvl(mem, th["mem_warn"], th["mem_crit"])
        gpu = gpu_short(r) or "[dim]-[/]"
        if r.get("error"):
            gpu += "  " + _err(r)
        t.add_row(
            r["node"], _status("ok"),
            "[%s]%s[/]" % (cc, _f(cpu, "%.0f")),
            "%s/%d" % (_f(r["cpu_idle_cores"], "%.0f"), r["cpu_cores"] or 0),
            _f(r["load_per_core"], "%.2f"),
            "[%s]%s/%sG[/]" % (mc, _f(r["mem_used_gb"], "%.0f"), _f(r["mem_total_gb"], "%.0f")),
            "%sG" % _f(r["mem_available_gb"], "%.0f"),
            gpu,
        )
    return t


_GPU_DROP = ("NVIDIA ", "Quadro ", "GeForce ", "Tesla ", " Generation")


def gpu_short(r: Dict[str, Any]) -> str:
    """``1x RTX A4500 0.3/20G 0%`` (first GPU model, total memory, mean utilisation)."""
    if not r.get("gpu_count"):
        return ""
    name = (r.get("gpu_names") or "").split(";")[0].strip()
    for s in _GPU_DROP:
        name = name.replace(s, "")
    return "%dx %s %s/%sG %s%%" % (r["gpu_count"], name, _f(r["gpu_mem_used_gb"]),
                                   _f(r["gpu_mem_total_gb"], "%.0f"), _f(r["gpu_util_pct"], "%.0f"))


def summary_line(s: Dict[str, Any]) -> str:
    down = s["nodes_down"]
    txt = ("[bold]%d/%d nodes up[/]  |  %s idle of %d cores  |  %s of %s GB memory available  |  %d GPUs"
           % (s["nodes_ok"], s["nodes_total"], _f(s["cores_idle"], "%.0f"), s["cores_total"],
              _f(s["mem_available_gb"], "%.0f"), _f(s["mem_total_gb"], "%.0f"), s["gpus_total"]))
    if down:
        txt += "\n[red]not ok:[/] " + ", ".join(down)
    return txt


def procs_node_table(rows: Sequence[Dict[str, Any]], top: int) -> Table:
    t = _table("Processes by node  (user cores-busy RSS (processes/active))")
    t.add_column("Node", style="cyan", no_wrap=True)
    t.add_column("Status")
    t.add_column("Procs", justify="right")
    t.add_column("Active", justify="right")
    t.add_column("Busy cores", justify="right")
    t.add_column("Top %d users" % top)
    for r in rows:
        if r["status"] != "ok":
            t.add_row(r["node"], _status(r["status"]), "", "", "", _err(r))
            continue
        t.add_row(r["node"], _status("ok"), str(r["total_processes"]), str(r["active_processes"]),
                  _f(r["cpu_used_cores"]), ",  ".join(fmt_user(u) for u in r["top_users"]))
    return t


def procs_user_table(rows: Sequence[Dict[str, Any]], max_nodes: int = 6) -> Table:
    t = _table("Processes by user (summed over nodes)")
    t.add_column("User", style="cyan", no_wrap=True)
    t.add_column("Procs", justify="right")
    t.add_column("Active", justify="right")
    t.add_column("Busy cores", justify="right")
    t.add_column("RSS GB", justify="right")
    t.add_column("Nodes (busy cores)")
    for r in rows:
        nodes = ["%s %.1f" % (n["node"], n["cpu_pct"] / 100.0) for n in r["nodes"][:max_nodes]]
        if len(r["nodes"]) > max_nodes:
            nodes.append("+%d more" % (len(r["nodes"]) - max_nodes))
        t.add_row(r["user"], str(r["processes"]), str(r["active"]), _f(r["cpu_pct"] / 100.0),
                  _f(r["rss_gb"]), ", ".join(nodes))
    return t


def disks_table(rows: Sequence[Dict[str, Any]], th: Dict[str, float]) -> Table:
    t = _table("Local disks")
    for c, kw in [("Node", {"style": "cyan", "no_wrap": True}), ("Mount", {}), ("Use%", {"justify": "right"}),
                  ("Used", {"justify": "right"}), ("Avail", {"justify": "right"}),
                  ("Total", {"justify": "right"}), ("Type", {})]:
        t.add_column(c, **kw)
    prev = None
    for r in rows:
        node = r["node"] if r["node"] != prev else ""
        prev = r["node"]
        if r["status"] != "ok":
            t.add_row(node, _status(r["status"]), "", "", "", "", _err(r))
            continue
        c = _lvl(r["used_pct"], th["disk_warn"], th["disk_crit"])
        t.add_row(node, r["mount"], "[%s]%s%%[/]" % (c, _f(r["used_pct"])), _gb(r["used_gb"]),
                  _gb(r["available_gb"]), _gb(r["total_gb"]), r["fstype"])
    return t


def _gb(x: Optional[float]) -> str:
    if x is None:
        return "-"
    return "%.2f TB" % (x / 1024.0) if x >= 1024 else "%.0f GB" % x


def storage_table(rows: Sequence[Dict[str, Any]], th: Dict[str, float]) -> Table:
    t = _table("Shared storage")
    for c, kw in [("Path", {"style": "cyan"}), ("Status", {}), ("Use%", {"justify": "right"}),
                  ("Used", {"justify": "right"}), ("Avail", {"justify": "right"}),
                  ("Total", {"justify": "right"}), ("Mount", {})]:
        t.add_column(c, **kw)
    for r in rows:
        if r["status"] != "ok":
            t.add_row(r["path"], _status(r["status"]), "", "", "", "", _err(r))
            continue
        c = _lvl(r["used_pct"], th["disk_warn"], th["disk_crit"])
        t.add_row(r["path"], _status("ok"), "[%s]%s%%[/]" % (c, _f(r["used_pct"])),
                  "%s TB" % _f(r["used_tb"], "%.2f"), "%s TB" % _f(r["available_tb"], "%.2f"),
                  "%s TB" % _f(r["total_tb"], "%.2f"), r["mountpoint"] or "")
    return t


def storage_line(rows: Sequence[Dict[str, Any]], th: Dict[str, float]) -> str:
    """``Storage:  /home/s1 83.5% (35.4 TB left)  |  ...``"""
    parts = []
    for r in rows:
        if r["status"] != "ok":
            parts.append("%s %s" % (r["path"], _status(r["status"])))
            continue
        c = _lvl(r["used_pct"], th["disk_warn"], th["disk_crit"])
        parts.append("%s [%s]%s%%[/] (%s TB left)" % (r["path"], c, _f(r["used_pct"]), _f(r["available_tb"])))
    return "[bold]Storage:[/]  " + "  |  ".join(parts)


def free_table(rows: Sequence[Dict[str, Any]], request: str) -> Table:
    t = _table("Nodes that fit %s" % request)
    for c, kw in [("Node", {"style": "cyan", "no_wrap": True}), ("Slots", {"justify": "right"}),
                  ("Free cores", {"justify": "right"}), ("Free mem", {"justify": "right"}),
                  ("Free GPUs", {"justify": "right"}), ("CPU used", {"justify": "right"}),
                  ("Load", {"justify": "right"})]:
        t.add_column(c, **kw)
    for r in rows:
        t.add_row(r["node"], "[bold]%d[/]" % r["slots"], "%s/%d" % (_f(r["free_cores"]), r["cpu_cores"] or 0),
                  "%s GB" % _f(r["free_mem_gb"], "%.0f"), str(r["free_gpus"]),
                  "%s%%" % _f(r["cpu_used_pct"]), _f(r["load_1m"], "%.1f"))
    return t
