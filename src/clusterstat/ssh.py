"""Run a shell script on many hosts over ``ssh`` and classify failures.

Each remote script ends with ``echo END=1``. A run counts as ``ok`` only if that
line arrived, so a script killed half-way is reported, not silently half-parsed.
"""
from __future__ import annotations

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

# Status values used in every record.
OK = "ok"
UNREACHABLE = "unreachable"  # DNS, no route, refused, ssh connect timeout
AUTH = "auth"                # key / host-key problems: fix your ssh setup
TIMEOUT = "timeout"          # connected, but the command did not finish in time
ERROR = "error"              # command ran but failed or printed something unexpected

END_MARKER = "END=1"

_AUTH_HINTS = ("permission denied", "host key verification failed", "too many authentication failures",
               "no supported authentication")

T = TypeVar("T")


class SshResult(object):
    __slots__ = ("host", "status", "stdout", "stderr", "returncode", "elapsed", "error")

    def __init__(self, host: str, status: str, stdout: str = "", stderr: str = "",
                 returncode: Optional[int] = None, elapsed: float = 0.0, error: str = ""):
        self.host = host
        self.status = status
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.elapsed = elapsed
        self.error = error

    @property
    def ok(self) -> bool:
        return self.status == OK

    def __repr__(self) -> str:  # pragma: no cover
        return "SshResult(%r, %r, error=%r)" % (self.host, self.status, self.error)


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def classify(returncode: Optional[int], stdout: str, stderr: str) -> Tuple[str, str]:
    """(status, short error message) from an ssh run that finished."""
    if returncode == 255:
        low = stderr.lower()
        if any(h in low for h in _AUTH_HINTS):
            return AUTH, _last_line(stderr)
        msg = _last_line(stderr) or "ssh failed (exit 255)"
        if msg.startswith("ssh:") and ": " in msg[4:]:
            msg = msg.rsplit(": ", 1)[1]  # "ssh: connect to host X port 22: No route to host" -> reason
        return UNREACHABLE, msg
    if END_MARKER in stdout:
        return OK, ""
    msg = _last_line(stderr) or "remote script exited %s without END marker" % returncode
    return ERROR, msg


def ssh_argv(host: str, *, user: Optional[str] = None, connect_timeout: float = 5,
             accept_new_host_keys: bool = False) -> List[str]:
    """ssh command line. ``--`` ends the options, so ``host`` is never read as one."""
    target = "%s@%s" % (user, host) if user else host
    argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=%d" % max(1, int(connect_timeout)),
            "-o", "LogLevel=ERROR"]
    if accept_new_host_keys:  # trust a node's key the first time; a *changed* key still fails
        argv += ["-o", "StrictHostKeyChecking=accept-new"]
    return argv + ["--", target, "bash -s"]


def ssh_run(host: str, script: str, *, user: Optional[str] = None, connect_timeout: float = 5,
            timeout: float = 25, accept_new_host_keys: bool = False) -> SshResult:
    """Send ``script`` to ``bash -s`` on ``host``. Never raises."""
    t0 = time.time()
    argv = ssh_argv(host, user=user, connect_timeout=connect_timeout,
                    accept_new_host_keys=accept_new_host_keys)
    try:
        p = subprocess.run(argv, input=script,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return SshResult(host, TIMEOUT, elapsed=time.time() - t0,
                         error="no answer within %gs" % timeout)
    except OSError as e:  # ssh binary missing, etc.
        return SshResult(host, ERROR, elapsed=time.time() - t0, error=str(e))
    status, err = classify(p.returncode, p.stdout, p.stderr)
    return SshResult(host, status, p.stdout, p.stderr, p.returncode, time.time() - t0, err)


def map_hosts(fn: Callable[[str], T], hosts: Sequence[str], max_threads: int = 32) -> List[T]:
    """``[fn(h) for h in hosts]`` run in threads; order of ``hosts`` is kept."""
    hosts = list(hosts)
    if not hosts:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(max_threads, len(hosts)))) as ex:
        return list(ex.map(fn, hosts))


def run_on_hosts(hosts: Sequence[str], script: str, ssh_cfg: Optional[Dict[str, Any]] = None) -> List[SshResult]:
    """Run one script on every host with settings from the ``[ssh]`` config section."""
    c = dict(ssh_cfg or {})
    user = c.get("user") or None
    return map_hosts(lambda h: ssh_run(h, script, user=user,
                                       connect_timeout=c.get("connect_timeout", 5),
                                       timeout=c.get("timeout", 25),
                                       accept_new_host_keys=bool(c.get("accept_new_host_keys", False))),
                     hosts, int(c.get("max_threads", 32)))


# ----------------------------------------------------------------------------- parsing
def parse_kv(text: str) -> Dict[str, List[str]]:
    """``KEY=value`` lines -> ``{KEY: [value, ...]}``. Other lines are ignored."""
    out: Dict[str, List[str]] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key or not key.replace("_", "").isalnum() or not key.isupper():
            continue
        out.setdefault(key, []).append(value.strip())
    return out


def first(kv: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = kv.get(key)
    return vals[0] if vals else default


def to_float(text: Any) -> Optional[float]:
    """Number or None (for '', 'N/A', '[N/A]', garbage)."""
    try:
        return float(str(text).strip().strip("[]%"))
    except (TypeError, ValueError):
        return None
