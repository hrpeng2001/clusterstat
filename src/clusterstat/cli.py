"""Command line: ``clusterstat {overview,watch,nodes,procs,disks,storage,free,config,agent-setup}``.

Exit codes (stable, for scripts and agents):
  0  ran; at least one node/path answered (or everything answered with --strict)
  1  nothing answered, or --strict and something did not
  2  bad arguments or configuration
  3  ``free``: no node fits the request
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .config import (ConfigError, USER_CONFIG_FILE, default_config_text, find_config_file,
                     load_config, resolve_hosts)
from .output import dumps, envelope, write_csv

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_NO_FIT = 0, 1, 2, 3


# ----------------------------------------------------------------------------- arguments
def _common(output: bool = True) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("common options")
    g.add_argument("--config", metavar="FILE", help="config file (default: $CLUSTERSTAT_CONFIG, "
                   "then ~/.config/clusterstat/config.toml, then built-in)")
    g.add_argument("--no-color", action="store_true", help="plain tables")
    if output:
        g.add_argument("--json", action="store_true", help="print JSON instead of tables")
        g.add_argument("--csv", metavar="FILE", help="also write the table to a CSV file")
        g.add_argument("--strict", action="store_true", help="exit 1 if any node or path failed")
    return p


def _remote() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("node selection")
    g.add_argument("-n", "--nodes", action="append", metavar="PATTERN",
                   help="nodes to query instead of the config list, e.g. 'seismic[1-5,9]' or "
                        "seismic3,thunderhead-3 (repeatable)")
    g.add_argument("-x", "--exclude", action="append", metavar="PATTERN", help="nodes to skip")
    g.add_argument("--timeout", type=float, metavar="S", help="per-node ssh timeout in seconds")
    g.add_argument("--sample", type=float, metavar="S", help="CPU sampling interval in seconds")
    return p


def build_parser() -> argparse.ArgumentParser:
    common, remote = _common(), _remote()
    ap = argparse.ArgumentParser(
        prog="clusterstat",
        description="SSH-based cluster status: nodes, processes, local disks, shared storage, "
                    "and where a job fits. Add --json to any command for machine-readable output.",
        epilog="Examples:\n"
               "  clusterstat                       # overview (nodes + storage)\n"
               "  clusterstat watch                 # the same, refreshed until Ctrl-C\n"
               "  clusterstat free --cores 16 --mem 64\n"
               "  clusterstat procs --user $USER\n"
               "  clusterstat nodes -n 'seismic[1-5]' --json\n",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-V", "--version", action="version", version="clusterstat " + __version__)
    sub = ap.add_subparsers(dest="command")

    sub.add_parser("overview", parents=[common, remote], help="nodes summary + shared storage (default)")
    p = sub.add_parser("watch", parents=[_common(output=False), remote],
                       help="live view of the overview in the terminal (Ctrl-C quits)")
    p.add_argument("--interval", type=float, default=30, metavar="S",
                   help="seconds between checks (default 30, at least 10)")
    p.add_argument("--sort", choices=["node", "idle"], default="node",
                   help="node: configured order (default); idle: most idle cores first")
    p.add_argument("--count", type=int, default=0, metavar="N", help="stop after N checks (default: run until Ctrl-C)")

    sub.add_parser("nodes", parents=[common, remote], help="CPU, load, memory, GPU per node")

    p = sub.add_parser("procs", parents=[common, remote], help="per-user processes, CPU and memory per node")
    p.add_argument("-u", "--user", action="append", metavar="USER",
                   help="only show these users (repeatable); totals still count everyone")
    p.add_argument("--top", type=int, default=5, help="users listed per node (default 5)")
    p.add_argument("--sort", choices=["cpu", "mem", "procs", "active"], default="cpu")
    p.add_argument("--system", action="store_true", help="include root and service accounts (UID <= procs.system_uid_max)")
    p.add_argument("--by", choices=["both", "node", "user"], default="both", help="which table(s) to show")

    sub.add_parser("disks", parents=[common, remote], help="local filesystems on each node (df -l)")

    p = sub.add_parser("storage", parents=[common], help="shared storage usage (df on this machine)")
    p.add_argument("-p", "--path", action="append", metavar="PATH", help="paths instead of the config list")
    p.add_argument("--timeout", type=float, default=20, metavar="S", help="per-path df timeout")

    p = sub.add_parser("free", parents=[common, remote],
                       help="nodes ranked by how many copies of a job fit right now")
    p.add_argument("-c", "--cores", type=float, default=1, help="cores per job (default 1)")
    p.add_argument("-m", "--mem", type=float, default=0, metavar="GB", help="memory per job in GB")
    p.add_argument("-g", "--gpus", type=int, default=0, help="GPUs per job")
    p.add_argument("--reserve-cores", type=float, default=0, help="cores to leave free on each node")
    p.add_argument("--reserve-mem", type=float, default=0, metavar="GB", help="memory to leave free on each node")
    p.add_argument("--all", action="store_true", help="also list reachable nodes with 0 slots")

    p = sub.add_parser("config", help="show or create the configuration file")
    p.add_argument("action", choices=["show", "path", "init"], nargs="?", default="show")
    p.add_argument("--config", metavar="FILE")
    p.add_argument("--force", action="store_true", help="init: overwrite an existing file")

    p = sub.add_parser("agent-setup", help="tell AI agents on your account (Claude Code, Codex) how to use clusterstat")
    p.add_argument("--agent", choices=["auto", "claude", "codex", "all"], default="auto",
                   help="auto: every agent whose settings folder exists (default)")
    p.add_argument("--print", dest="show", action="store_true", help="only show what would be written, and where")
    p.add_argument("--remove", action="store_true", help="take the instructions out again")
    p.add_argument("--config", metavar="FILE", help="settings file the agent should use")
    return ap


# ----------------------------------------------------------------------------- helpers
def _cfg(args) -> Dict[str, Any]:
    cfg = load_config(getattr(args, "config", None))
    if getattr(args, "timeout", None) is not None and "nodes" in vars(args):
        cfg["ssh"]["timeout"] = args.timeout
    if getattr(args, "sample", None) is not None:
        cfg["sample"]["seconds"] = args.sample
    return cfg


def _hosts(args, cfg) -> List[str]:
    return resolve_hosts(cfg, args.nodes, args.exclude)


def _exit_code(statuses: Sequence[str], strict: bool) -> int:
    if not statuses or all(s != "ok" for s in statuses):
        return EXIT_FAIL
    if strict and any(s != "ok" for s in statuses):
        return EXIT_FAIL
    return EXIT_OK


def _print(args, con, *renderables) -> None:
    for r in renderables:
        con.print(r)


def _console(args):
    from .render import console
    return console(no_color=args.no_color)


def _csv_note(args, con, *paths) -> None:
    if not args.json:
        for p in paths:
            con.print("[dim]wrote %s[/]" % p)


def _user_csv_path(path: str) -> str:
    p = Path(path)
    return str(p.with_name(p.stem + "_users" + (p.suffix or ".csv")))


# ----------------------------------------------------------------------------- commands
def cmd_nodes(args) -> int:
    from .nodes import COLUMNS, get_nodes, summarize
    cfg = _cfg(args)
    recs = get_nodes(_hosts(args, cfg), cfg)
    summ = summarize(recs)
    if args.csv:
        write_csv([{k: v for k, v in r.items() if k != "gpus"} for r in recs], args.csv, COLUMNS)
    if args.json:
        print(dumps(envelope("nodes", config=cfg["_source"], summary=summ, nodes=recs)))
    else:
        from .render import nodes_table, summary_line
        con = _console(args)
        _print(args, con, nodes_table(recs, cfg["thresholds"]), summary_line(summ))
        if args.csv:
            _csv_note(args, con, args.csv)
    return _exit_code([r["status"] for r in recs], args.strict)


def cmd_procs(args) -> int:
    from .procs import fmt_user, get_procs, node_summary, user_summary
    cfg = _cfg(args)
    recs = get_procs(_hosts(args, cfg), cfg)
    sys_cfg = cfg.get("procs", {})
    nodes = node_summary(recs, users=args.user, top=args.top, sort=args.sort, include_system=args.system,
                         sys_cfg=sys_cfg)
    users = user_summary(recs, users=args.user, sort=args.sort, include_system=args.system, sys_cfg=sys_cfg)
    if args.csv:
        write_csv([dict(r, top_users=", ".join(fmt_user(u) for u in r["top_users"])) for r in nodes], args.csv)
        write_csv([dict({k: v for k, v in u.items() if k != "nodes"},
                        cpu_cores=round(u["cpu_pct"] / 100.0, 2),
                        nodes=", ".join("%s %.1f" % (n["node"], n["cpu_pct"] / 100.0) for n in u["nodes"]))
                   for u in users], _user_csv_path(args.csv))
    if args.json:
        print(dumps(envelope("procs", config=cfg["_source"], sort=args.sort, users_filter=args.user,
                             notes={"cpu_pct": "100 = one core busy, measured over interval_s",
                                    "rss_gb": "sum of RSS; shared pages counted per process (upper bound)",
                                    "active": "processes in state R (running) or D (I/O wait)"},
                             nodes=nodes, users=users)))
    else:
        from .render import procs_node_table, procs_user_table
        con = _console(args)
        if args.by in ("both", "node"):
            con.print(procs_node_table(nodes, args.top))
        if args.by in ("both", "user"):
            con.print(procs_user_table(users))
        if args.csv:
            _csv_note(args, con, args.csv, _user_csv_path(args.csv))
    return _exit_code([r["status"] for r in recs], args.strict)


def cmd_disks(args) -> int:
    from .disks import COLUMNS, get_disks
    cfg = _cfg(args)
    recs = get_disks(_hosts(args, cfg), cfg)
    if args.csv:
        write_csv(recs, args.csv, COLUMNS)
    if args.json:
        print(dumps(envelope("disks", config=cfg["_source"], disks=recs)))
    else:
        from .render import disks_table
        con = _console(args)
        con.print(disks_table(recs, cfg["thresholds"]))
        if args.csv:
            _csv_note(args, con, args.csv)
    return _exit_code([r["status"] for r in recs], args.strict)


def cmd_storage(args) -> int:
    from .storage import COLUMNS, get_storage
    cfg = _cfg(args)
    recs = get_storage(args.path or cfg.get("storage_paths", []), timeout=args.timeout)
    if args.csv:
        write_csv(recs, args.csv, COLUMNS)
    if args.json:
        print(dumps(envelope("storage", config=cfg["_source"], checked_from=os.uname()[1], storage=recs)))
    else:
        from .render import storage_table
        con = _console(args)
        con.print(storage_table(recs, cfg["thresholds"]))
        if args.csv:
            _csv_note(args, con, args.csv)
    return _exit_code([r["status"] for r in recs], args.strict)


def cmd_overview(args) -> int:
    from .nodes import COLUMNS, get_nodes, summarize
    from .storage import get_storage
    cfg = _cfg(args)
    hosts = _hosts(args, cfg)
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_nodes = ex.submit(get_nodes, hosts, cfg)
        f_store = ex.submit(get_storage, cfg.get("storage_paths", []))
        recs, store = f_nodes.result(), f_store.result()
    summ = summarize(recs)
    if args.csv:
        write_csv([{k: v for k, v in r.items() if k != "gpus"} for r in recs], args.csv, COLUMNS)
    if args.json:
        print(dumps(envelope("overview", config=cfg["_source"], summary=summ, nodes=recs, storage=store)))
    else:
        from .render import nodes_table, storage_table, summary_line
        con = _console(args)
        _print(args, con, nodes_table(recs, cfg["thresholds"]), summary_line(summ), "",
               storage_table(store, cfg["thresholds"]))
        if args.csv:
            _csv_note(args, con, args.csv)
    code = _exit_code([r["status"] for r in recs], args.strict)
    if code == EXIT_OK and args.strict and any(r["status"] != "ok" for r in store):
        code = EXIT_FAIL  # --strict covers the storage paths too
    return code


def cmd_watch(args) -> int:
    from .nodes import get_nodes
    from .storage import get_storage
    from .watch import MIN_INTERVAL, run_watch
    if not args.interval >= MIN_INTERVAL:
        raise ConfigError("--interval must be at least %g seconds (each check logs in to every node)" % MIN_INTERVAL)
    if args.count < 0:
        raise ConfigError("--count must be >= 0")
    cfg = _cfg(args)
    hosts = _hosts(args, cfg)
    con = _console(args)
    if not con.is_terminal or con.is_dumb_terminal:
        raise ConfigError("watch needs an interactive terminal; use `clusterstat overview` (or --json) instead")
    recs = run_watch(con, cfg, lambda: get_nodes(hosts, cfg),
                     lambda: get_storage(cfg.get("storage_paths", [])),
                     interval=args.interval, count=args.count, sort=args.sort)
    return EXIT_OK if recs is None else _exit_code([r["status"] for r in recs], False)


def cmd_free(args) -> int:
    from .nodes import get_nodes
    from .placement import COLUMNS, suggest
    if args.cores <= 0 or args.mem < 0 or args.gpus < 0:
        raise ConfigError("--cores must be > 0; --mem and --gpus must be >= 0")
    cfg = _cfg(args)
    recs = get_nodes(_hosts(args, cfg), cfg)
    fcfg = cfg.get("free", {})
    rows = suggest(recs, cores=args.cores, mem_gb=args.mem, gpus=args.gpus,
                   reserve_cores=args.reserve_cores, reserve_mem_gb=args.reserve_mem,
                   gpu_util_max=fcfg.get("gpu_util_max", 10), gpu_mem_max_pct=fcfg.get("gpu_mem_max_pct", 10),
                   show_all=args.all)
    request = {"cores": args.cores, "mem_gb": args.mem, "gpus": args.gpus,
               "reserve_cores": args.reserve_cores, "reserve_mem_gb": args.reserve_mem}
    total_slots = sum(r["slots"] for r in rows)
    not_ok = [r["node"] for r in recs if r["status"] != "ok"]
    if args.csv:
        write_csv(rows, args.csv, COLUMNS)
    if args.json:
        print(dumps(envelope("free", config=cfg["_source"], request=request, total_slots=total_slots,
                             nodes_not_ok=not_ok, nodes=rows)))
    else:
        from .render import free_table
        con = _console(args)
        txt = "%g cores" % args.cores + (", %g GB" % args.mem if args.mem else "") + \
              (", %d GPU" % args.gpus if args.gpus else "")
        if rows:
            con.print(free_table(rows, txt))
        con.print("[bold]%d job slot(s)[/] of %s on %d node(s)." % (total_slots, txt,
                                                                    sum(1 for r in rows if r["slots"])))
        if not_ok:
            con.print("[dim]not checked (not ok): %s[/]" % ", ".join(not_ok))
        if args.csv:
            _csv_note(args, con, args.csv)
    if all(r["status"] != "ok" for r in recs):
        return EXIT_FAIL
    if total_slots == 0:
        return EXIT_NO_FIT
    return _exit_code([r["status"] for r in recs], args.strict)


def cmd_config(args) -> int:
    if args.action == "path":
        src = find_config_file(args.config)
        print(src if src else "built-in (no config file; `clusterstat config init` writes %s)" % USER_CONFIG_FILE)
        return EXIT_OK
    if args.action == "init":
        dest = Path(args.config).expanduser() if args.config else USER_CONFIG_FILE
        if dest.exists() and not args.force:
            print("%s already exists (use --force to overwrite)" % dest, file=sys.stderr)
            return EXIT_USAGE
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(default_config_text())
        print("wrote %s" % dest)
        return EXIT_OK
    cfg = load_config(args.config)
    print(dumps(cfg))
    return EXIT_OK


def cmd_agent_setup(args) -> int:
    from . import agent_setup as A
    cfg = load_config(args.config)
    agents = A.choose(args.agent)
    if not agents:
        print("No AI agent found (looked for %s). Choose one with --agent claude or --agent codex."
              % " and ".join(str(A.agent_home(a)) for a in A.AGENTS), file=sys.stderr)
        return EXIT_FAIL
    texts = A.instructions(cfg)
    for a in agents:
        if args.show:
            print("# %s: %s\n%s" % (a, A.target(a), texts[a]))
            continue
        try:
            what = A.remove(a) if args.remove else A.install(a, texts[a])
        except OSError as e:
            print("clusterstat: %s: %s" % (A.target(a), e), file=sys.stderr)
            return EXIT_FAIL
        print("%-7s %-13s %s" % (a, what, A.target(a)))
        if a == "codex" and not args.remove and (A.agent_home(a) / "AGENTS.override.md").exists():
            print("        note: AGENTS.override.md exists there, and Codex reads it instead of AGENTS.md")
    if not args.show and not args.remove:
        print("Start a new agent session, then ask for example: where can I run a 16-core, 64 GB job?")
    return EXIT_OK


COMMANDS = {"watch": cmd_watch, "agent-setup": cmd_agent_setup, "overview": cmd_overview, "nodes": cmd_nodes, "procs": cmd_procs, "disks": cmd_disks,
            "storage": cmd_storage, "free": cmd_free, "config": cmd_config}


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "-V", "--version")):
        argv = ["overview"] + argv
    args = ap.parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except ConfigError as e:
        print("clusterstat: %s" % e, file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
