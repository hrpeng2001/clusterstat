"""clusterstat: SSH-based status checks for small Linux clusters.

Library use (notebooks, scripts)::

    import clusterstat as cs
    cfg = cs.load_config()
    hosts = cs.resolve_hosts(cfg)                 # or cs.resolve_hosts(cfg, ["seismic[1-5]"])
    nodes = cs.get_nodes(hosts, cfg)              # list of dicts
    cs.to_dataframe(nodes)                        # needs pandas
    cs.suggest(nodes, cores=16, mem_gb=64)        # where a job fits
"""
from __future__ import annotations

__version__ = "0.2.1"

from .config import ConfigError, expand_nodes, load_config, resolve_hosts  # noqa: E402
from .disks import get_disks  # noqa: E402
from .nodes import get_nodes, summarize  # noqa: E402
from .output import to_dataframe, write_csv  # noqa: E402
from .procs import get_procs, node_summary, user_summary  # noqa: E402
from .storage import get_storage  # noqa: E402
from .placement import suggest  # noqa: E402

__all__ = ["__version__", "ConfigError", "expand_nodes", "load_config", "resolve_hosts", "get_nodes",
           "summarize", "get_procs", "node_summary", "user_summary", "get_disks", "get_storage",
           "suggest", "to_dataframe", "write_csv"]
