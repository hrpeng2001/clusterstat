"""``clusterstat watch``: the overview as a live terminal view.

Queries run in background threads, so the screen keeps updating (clock, resize, Ctrl-C)
while nodes are being checked. Every refresh is one ssh login per node, hence the
minimum interval.
"""
from __future__ import annotations

import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from .render import nodes_table, storage_line, summary_line

MIN_INTERVAL = 10.0
DEFAULT_INTERVAL = 30.0
TABLE_EXTRA_LINES = 4  # top rule, header, header rule, bottom rule of the node table


def order_rows(recs: Sequence[Dict[str, Any]], sort: str) -> List[Dict[str, Any]]:
    """``node``: as configured. ``idle``: most idle cores first, nodes that are down last."""
    if sort == "idle":
        return sorted(recs, key=lambda r: (r["status"] != "ok", -(r.get("cpu_idle_cores") or 0)))
    return list(recs)


def fit_rows(recs: Sequence[Dict[str, Any]], room: int) -> Tuple[List[Dict[str, Any]], int]:
    """Rows that fit in ``room`` lines and how many were left out.

    Nodes that are down go first (the summary names them anyway), then the end of the list.
    """
    room = max(1, room)
    rows = list(recs)
    if len(rows) > room:
        rows = [r for r in rows if r["status"] == "ok"] or rows
    rows = rows[:room]
    return rows, len(recs) - len(rows)


def one_line_table(con: Console, rows: Sequence[Dict[str, Any]], th: Dict[str, float]):
    """Node table with one line per node; on a narrow terminal only the GPU column shrinks."""
    table = nodes_table(rows, th, one_line=True)
    wide = con.options.update(width=1000)
    excess = table.__rich_measure__(con, wide).maximum - con.size.width
    if excess <= 0:
        return table
    gpu = table.columns[-1]
    widest = max([Text.from_markup(str(c)).cell_len for c in gpu.cells] + [3])
    return nodes_table(rows, th, one_line=True, gpu_width=max(3, widest - excess))


def build_frame(con: Console, recs: Optional[Sequence[Dict[str, Any]]],
                store: Optional[Sequence[Dict[str, Any]]], cfg: Dict[str, Any], *,
                state: str, sort: str = "node"):
    """One screen: title, summary, node table, storage, all cut to the terminal height."""
    from .nodes import summarize
    title = Text.from_markup("[bold]clusterstat watch[/]  [dim]%s  |  Ctrl-C quits[/]" % state)
    if recs is None:
        return Group(title, "", "Checking the nodes ...")
    top = [title, Text.from_markup(summary_line(summarize(recs)))]
    bottom = [Text.from_markup(storage_line(store, cfg["thresholds"]))] if store else []
    used = sum(len(con.render_lines(x, pad=False)) for x in top + bottom)
    room = con.size.height - used - TABLE_EXTRA_LINES
    ordered = order_rows(recs, sort)
    rows, hidden = fit_rows(ordered, room)
    if hidden:
        rows, hidden = fit_rows(ordered, room - 1)
        bottom.insert(0, Text("+%d more node(s): enlarge the window, or pick nodes with -n" % hidden,
                              style="yellow"))
    return Group(*(top + [one_line_table(con, rows, cfg["thresholds"])] + bottom))


def run_watch(con: Console, cfg: Dict[str, Any], fetch_nodes: Callable[[], List[Dict[str, Any]]],
              fetch_storage: Callable[[], List[Dict[str, Any]]], *, interval: float = DEFAULT_INTERVAL,
              count: int = 0, sort: str = "node", tick: float = 0.5) -> Optional[List[Dict[str, Any]]]:
    """Refresh until Ctrl-C, or ``count`` times if > 0. Returns the last node records."""
    recs: Optional[List[Dict[str, Any]]] = None
    store: Optional[List[Dict[str, Any]]] = None
    f_nodes: Optional[Future] = None
    f_store: Optional[Future] = None
    updated, done, next_at = "", 0, time.monotonic()
    ex = ThreadPoolExecutor(max_workers=2)
    try:
        with Live(console=con, screen=True, auto_refresh=False) as live:
            while True:
                now = time.monotonic()
                if f_nodes is None and now >= next_at:
                    next_at = now + interval
                    f_nodes = ex.submit(fetch_nodes)
                    if f_store is None:  # a hung mount never holds back the node table
                        f_store = ex.submit(fetch_storage)
                if f_nodes is not None and f_nodes.done():
                    recs, f_nodes = f_nodes.result(), None
                    updated, done = time.strftime("%H:%M:%S"), done + 1
                if f_store is not None and f_store.done():
                    store, f_store = f_store.result(), None
                if f_nodes is not None:
                    state = ("updated %s  |  checking ..." % updated) if updated else "checking ..."
                else:
                    state = "updated %s  |  next in %d s" % (updated, max(0, round(next_at - now)))
                live.update(build_frame(con, recs, store, cfg, state=state, sort=sort), refresh=True)
                if count and done >= count and f_store is None:
                    return recs
                time.sleep(tick)
    except KeyboardInterrupt:
        return recs
    finally:
        ex.shutdown(wait=False)
