"""Configuration: built-in defaults, user TOML file, and node-name expansion."""
from __future__ import annotations

import copy
import difflib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:  # Python >= 3.11
    import tomllib as _toml  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on Python version
    import tomli as _toml  # type: ignore[no-redef]

DEFAULT_CONFIG_FILE = Path(__file__).with_name("default_config.toml")
USER_CONFIG_FILE = Path("~/.config/clusterstat/config.toml").expanduser()
ENV_VAR = "CLUSTERSTAT_CONFIG"


class ConfigError(ValueError):
    """Bad configuration file or node pattern."""


def default_config_text() -> str:
    return DEFAULT_CONFIG_FILE.read_text()


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def find_config_file(path: Optional[str] = None) -> Optional[Path]:
    """Return the config file that will be used, or None for built-in defaults."""
    if path:
        p = Path(path).expanduser()
        if not p.is_file():
            raise ConfigError("config file not found: %s" % p)
        return p
    env = os.environ.get(ENV_VAR)
    if env:
        p = Path(env).expanduser()
        if not p.is_file():
            raise ConfigError("$%s points to a missing file: %s" % (ENV_VAR, p))
        return p
    if USER_CONFIG_FILE.is_file():
        return USER_CONFIG_FILE
    return None


def _type_name(v: Any) -> str:
    if isinstance(v, bool):
        return "true/false"
    if isinstance(v, (int, float)):
        return "a number"
    if isinstance(v, str):
        return "a string"
    if isinstance(v, list):
        return "a list"
    if isinstance(v, dict):
        return "a [section]"
    return type(v).__name__


def _same_kind(default: Any, value: Any) -> bool:
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def validate_config(user: Dict[str, Any], defaults: Dict[str, Any], where: str = "") -> None:
    """Every key in ``user`` must exist in ``defaults`` with the same kind of value.

    Catches typos (``[thresold]``) and wrong types (``nodes = "seismic1"`` instead of a list)
    with a message that names the key, instead of a confusing error later.
    """
    for key, value in user.items():
        name = where + key
        if key not in defaults:
            close = difflib.get_close_matches(key, list(defaults), n=1)
            hint = " (did you mean %r?)" % (where + close[0]) if close else ""
            raise ConfigError("unknown config key %r%s" % (name, hint))
        d = defaults[key]
        if not _same_kind(d, value):
            raise ConfigError("config key %r must be %s, got %s: %r"
                              % (name, _type_name(d), _type_name(value), value))
        if isinstance(d, dict):
            validate_config(value, d, name + ".")
        elif isinstance(d, list):
            bad = [x for x in value if not isinstance(x, str)]
            if bad:
                raise ConfigError("config key %r must be a list of strings, got %r" % (name, bad[0]))


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Built-in defaults overlaid with the user's file (see :func:`find_config_file`).

    The returned dict has an extra key ``_source`` naming the file used.
    """
    cfg = _toml.loads(default_config_text())
    src = find_config_file(path)
    if src is not None:
        try:
            user = _toml.loads(src.read_text())
        except Exception as e:  # tomli raises TOMLDecodeError
            raise ConfigError("cannot parse %s: %s" % (src, e))
        try:
            validate_config(user, cfg)
        except ConfigError as e:
            raise ConfigError("%s: %s" % (src, e))
        cfg = _merge(cfg, user)
    cfg["_source"] = str(src) if src else "built-in"
    return cfg


# ----------------------------------------------------------------------------- node names
_BRACKET = re.compile(r"^(?P<pre>[^\[\]]*)\[(?P<body>[^\[\]]+)\](?P<post>[^\[\]]*)$")


def _split_top_level(text: str) -> List[str]:
    """Split on commas and whitespace that are not inside [...]."""
    out, cur, depth = [], [], 0
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if depth == 0 and (ch == "," or ch.isspace()):
            if cur:
                out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if depth != 0:
        raise ConfigError("unbalanced brackets in node pattern: %r" % text)
    if cur:
        out.append("".join(cur))
    return out


def expand_pattern(pattern: str) -> List[str]:
    """``"seismic[1-3,7]"`` -> ``["seismic1", "seismic2", "seismic3", "seismic7"]``.

    Zero padding is kept: ``"n[01-03]"`` -> ``n01 n02 n03``. Names without brackets
    are returned unchanged (``"thunderhead-3"``).
    """
    pattern = pattern.strip()
    if "[" not in pattern and "]" not in pattern:
        return [pattern] if pattern else []
    m = _BRACKET.match(pattern)
    if not m:
        raise ConfigError("bad node pattern (one [..] group allowed): %r" % pattern)
    names = []
    for part in m.group("body").split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            if not (lo.isdigit() and hi.isdigit()) or int(lo) > int(hi):
                raise ConfigError("bad range %r in %r" % (part, pattern))
            width = len(lo) if lo.startswith("0") else 0
            for i in range(int(lo), int(hi) + 1):
                names.append("%s%s%s" % (m.group("pre"), str(i).zfill(width), m.group("post")))
        elif part:
            names.append(m.group("pre") + part + m.group("post"))
    return names


# Host names (and ~/.ssh/config aliases): letters, digits, dot, dash, underscore, and not
# starting with "-", so a name can never be read by ssh as an option ("-oProxyCommand=...").
_HOST_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")


def check_host_name(name: str) -> str:
    if not _HOST_NAME.match(name):
        raise ConfigError("bad node name %r (allowed: letters, digits, '.', '-', '_'; "
                          "must not start with '-' or '.')" % name)
    return name


def expand_nodes(patterns: Sequence[str]) -> List[str]:
    """Expand a list of patterns (each may itself be comma separated); duplicates dropped."""
    if isinstance(patterns, str):
        patterns = [patterns]
    seen, out = set(), []
    for p in patterns:
        for item in _split_top_level(p):
            for name in expand_pattern(item):
                check_host_name(name)
                if name not in seen:
                    seen.add(name)
                    out.append(name)
    return out


def qualify(name: str, domain: str) -> str:
    """Append ``domain`` to a short name (no dot). Full names are left as they are."""
    if domain and "." not in name:
        return "%s.%s" % (name, domain)
    return name


def short_name(host: str, domain: str) -> str:
    """Strip ``.domain`` for display."""
    suffix = "." + domain if domain else None
    if suffix and host.endswith(suffix):
        return host[: -len(suffix)]
    return host


def resolve_hosts(cfg: Dict[str, Any], nodes: Optional[Sequence[str]] = None,
                  exclude: Optional[Sequence[str]] = None) -> List[str]:
    """Full host names to query: ``nodes`` (patterns) or the config's list, minus ``exclude``."""
    domain = cfg.get("domain", "") or ""
    names = expand_nodes(nodes if nodes else cfg.get("nodes", []))
    hosts = [check_host_name(qualify(n, domain)) for n in names]
    user = (cfg.get("ssh", {}) or {}).get("user") or ""
    if user and not _HOST_NAME.match(user):
        raise ConfigError("bad ssh.user %r" % user)
    if exclude:
        drop = {qualify(n, domain) for n in expand_nodes(exclude)}
        hosts = [h for h in hosts if h not in drop]
    if not hosts:
        raise ConfigError("no nodes to query")
    return hosts
