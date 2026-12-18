"""``clusterstat agent-setup``: tell AI agents on this account that clusterstat exists.

* Claude Code: a skill file, ``~/.claude/skills/clusterstat/SKILL.md`` (a file of our own).
* Codex: a marked section in ``~/.codex/AGENTS.md``; everything outside the markers is kept.

Both hold the full path of this installation, because an agent's shell often does not have
the right environment activated.
"""
from __future__ import annotations

import os
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import USER_CONFIG_FILE, ConfigError

AGENTS = ("claude", "codex")
BEGIN = "<!-- BEGIN clusterstat (managed by `clusterstat agent-setup`) -->"
END = "<!-- END clusterstat -->"

_SKILL_HEAD = """\
---
name: clusterstat
description: "Check the status of the %(where)s. Use when the user asks which nodes are up, busy or free, where a job can run, who is using CPU, memory or GPUs, whether their jobs are still running, or how full the disks are, and before starting heavy jobs on a node."
---

"""

_BODY = """\
## Cluster status: clusterstat

For the state of the %(where)s, run `clusterstat` instead of writing your own ssh loops.
It is read-only and checks all nodes at once in a few seconds.

Command (full path, works without activating an environment):

    %(cmd)s

| question | arguments |
|---|---|
| Where can a job with C cores and M GB run? | `free --cores C --mem M --json` (GPU job: add `--gpus G`) |
| Which nodes are up, how busy are they? | `nodes --json` (one node: add `-n NODE`) |
| Who is using the nodes? | `procs --json` |
| Are this user's jobs still running? | `procs -u "$USER" --json` |
| How full are the disks? | `storage --json` (shared), `disks --json` (local, per node) |

Default nodes: %(nodes)s. `config show` prints the current settings.

Rules:
- Always use `--json`. Do not run `watch`; it is a live view for people.
- Exit codes: 0 ok, 1 nothing answered, 2 wrong arguments or settings, 3 `free` found no room.
- Do not use a node whose `status` is not `ok`. `null` means unknown, not 0.
- The numbers are a snapshot: run `free` again right before starting jobs.
- The nodes are shared. Leave room for others (`--reserve-cores`, `--reserve-mem`).
- It needs ssh access to the nodes. If your sandbox blocks the network, ask the user for permission.
"""


def command_path() -> str:
    """Shell-quoted command that starts this installation from anywhere."""
    script = Path(sys.executable).with_name("clusterstat")
    if script.is_file():
        return shlex.quote(str(script))
    return "%s -m clusterstat" % shlex.quote(sys.executable)


def instructions(cfg: Dict[str, Any]) -> Dict[str, str]:
    cmd = command_path()
    src = cfg.get("_source", "built-in")
    if src not in ("built-in", str(USER_CONFIG_FILE)):  # found by --config or $CLUSTERSTAT_CONFIG only
        cmd += " <arguments> --config %s" % shlex.quote(str(Path(src).resolve()))
    else:
        cmd += " <arguments>"
    domain = cfg.get("domain") or ""
    values = {"cmd": cmd, "nodes": ", ".join("`%s`" % n for n in cfg.get("nodes", [])),
              "where": "Linux cluster" + (" at %s" % domain if domain else "")}
    values["where"] += " (%s)" % ", ".join(cfg.get("nodes", []))
    body = _BODY % values
    return {"claude": _SKILL_HEAD % values + BEGIN + "\n" + body + END + "\n",
            "codex": BEGIN + "\n" + body + END + "\n"}


def agent_home(agent: str) -> Path:
    var, default = {"claude": ("CLAUDE_CONFIG_DIR", "~/.claude"), "codex": ("CODEX_HOME", "~/.codex")}[agent]
    return Path(os.environ.get(var) or default).expanduser()


def target(agent: str) -> Path:
    home = agent_home(agent)
    return home / "skills" / "clusterstat" / "SKILL.md" if agent == "claude" else home / "AGENTS.md"


def _split(text: str, path: Path) -> Optional[Tuple[str, str]]:
    """Text before and after our section, or None if there is no section."""
    b, e = text.count(BEGIN), text.count(END)
    if b == 0 and e == 0:
        return None
    if b != 1 or e != 1 or text.index(END) < text.index(BEGIN):
        raise ConfigError("%s: the clusterstat markers are damaged; fix or delete that section by hand" % path)
    after = text[text.index(END) + len(END):]
    return text[:text.index(BEGIN)], after[1:] if after.startswith("\n") else after


def _write(path: Path, text: str) -> None:
    """Replace the file in one step, so a crash or full disk cannot leave half of it."""
    path = path.resolve()  # keep a symlinked AGENTS.md a symlink
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".clusterstat-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    except BaseException:
        os.unlink(tmp)
        raise


def install(agent: str, text: str) -> str:
    """Write or update the instructions. Returns ``created``, ``updated`` or ``unchanged``."""
    path = target(agent)
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if agent == "claude":
        if old is not None and BEGIN not in old:
            raise ConfigError("%s exists and was not written by clusterstat; move it away first" % path)
        new = text
    else:
        parts = _split(old or "", path)
        if parts is None:
            before = old or ""
            if before.strip():
                before = before.rstrip("\n") + "\n\n"
            new = before + text
        else:
            new = parts[0] + text + parts[1]
    if new == old:
        return "unchanged"
    _write(path, new)
    return "created" if old is None else "updated"


def remove(agent: str) -> str:
    """Undo :func:`install`. Returns ``removed`` or ``not installed``."""
    path = target(agent)
    if not path.exists():
        return "not installed"
    old = path.read_text(encoding="utf-8")
    if agent == "claude":
        if BEGIN not in old:
            return "not installed"
        path.unlink()
        try:
            path.parent.rmdir()  # only if empty
        except OSError:
            pass
        return "removed"
    parts = _split(old, path)
    if parts is None:
        return "not installed"
    before, after = parts
    rest = before.rstrip("\n") + "\n" + after if before.strip() else after
    _write(path, rest)  # never delete AGENTS.md: an empty one may be the user's own
    return "removed"


def choose(which: str) -> List[str]:
    """``auto`` = agents whose settings folder exists on this account."""
    if which == "all":
        return list(AGENTS)
    if which != "auto":
        return [which]
    return [a for a in AGENTS if agent_home(a).is_dir()]
