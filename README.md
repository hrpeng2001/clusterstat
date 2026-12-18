# clusterstat

New here? Read the handbook: [`docs/clusterstat_handbook.pdf`](docs/clusterstat_handbook.pdf).

Status checks for a small Linux cluster over plain SSH: no scheduler, no agent on the nodes,
no Python on the nodes. Built for the EPS seismic nodes at UT Austin; any cluster works with
a config file.

```
clusterstat                         # overview: every node + shared storage (~3 s)
clusterstat watch                   # the same as a live view, until Ctrl-C
clusterstat free --cores 16 --mem 64
clusterstat procs --user $USER
clusterstat agent-setup             # tell Claude Code / Codex how to use clusterstat
clusterstat disks
clusterstat nodes -n 'seismic[10-18]' --json
```

## Install

Needs Python >= 3.8 and passwordless SSH (keys) to the nodes.

1. Get a copy of the package folder, anywhere you like:

```bash
git clone https://github.com/hrpeng2001/clusterstat.git
```

or download the [ZIP](https://github.com/hrpeng2001/clusterstat/archive/refs/heads/main.zip)
and unzip it (the folder is then called `clusterstat-main`).

2. Activate the Python environment you want it in (conda env, venv, ...), go into the folder,
   and install:

```bash
cd clusterstat
pip install .
```

This copies the package into your environment, so the downloaded folder can be moved or
deleted afterwards. `pip install path/to/clusterstat` (without `cd`) does the same. Run
`pip install --user .` if you have no environment of your own. Check with `clusterstat --version`.

To update: get the new folder (`git pull`, or download again) and run `pip install .` again.

For development, install it editable instead, so changes to the code take effect without
reinstalling (keep the folder where it is):

```bash
pip install -e '.[test,pandas]'
```

`pipx install ...` keeps it in its own environment and still puts `clusterstat` on your `PATH`.
Dependencies: `rich` (tables) and `tomli` on Python < 3.11. `pip install clusterstat[pandas]`
adds pandas for `to_dataframe()`.

## Commands

| command | what it shows |
|---|---|
| `overview` (default) | node table, one-line cluster summary, shared storage |
| `watch` | the overview as a live terminal view (`--interval S`, `--sort idle`, Ctrl-C quits) |
| `nodes` | CPU model/cores, measured CPU %, idle cores, load, memory, swap, GPUs (count, model, memory, utilisation), uptime |
| `procs` | per node: processes, active (R/D) processes, busy cores, top users; per user: totals over nodes |
| `disks` | local filesystems on each node (`df -l`, e.g. `/`, `/dfs`) |
| `storage` | shared filesystems (`df` from the machine you run on) |
| `free` | nodes ranked by how many copies of a job fit now (`--cores`, `--mem` GB, `--gpus`) |
| `config show / path / init` | effective configuration / which file / write a template |
| `agent-setup` | teach the AI agents on your account to use clusterstat (see below) |

Options on every reporting command (not `watch`, `config`, `agent-setup`): `--json`, `--csv FILE`, `--no-color`, `--strict`, `--config FILE`.
Remote commands also take `-n/--nodes PATTERN`, `-x/--exclude PATTERN`, `--timeout S`, `--sample S`.
`clusterstat <command> -h` lists the rest (`procs --top/--sort/--system/--by`,
`free --reserve-cores/--reserve-mem/--all`, `storage --path`).

Node patterns: `seismic[1-5,9]`, `n[01-10]` (padding kept), comma or space separated lists.
Short names get the config `domain` appended (`seismic5` -> `seismic5.geo.utexas.edu`).

### Live view

`clusterstat watch` refreshes every 30 s (`--interval`, at least 10: each check logs in to every
node). It fits itself to the window: if the nodes do not all fit, it says how many are hidden.
Close it when you do not need it.

### AI agents

```bash
clusterstat agent-setup            # once per account; --print shows the text without writing
```

Then ask your agent in plain words, e.g. "where can I run a 16-core, 64 GB job?". It writes a
skill for Claude Code (`~/.claude/skills/clusterstat/SKILL.md`) and a marked section in Codex's
`~/.codex/AGENTS.md` (the rest of that file is kept), for whichever of the two you have. Run it
again after moving to another Python environment; `--remove` undoes it. Other agents: give them
[`AGENTS.md`](AGENTS.md).

### Status values

Every node, disk and path has a `status`:

| status | meaning |
|---|---|
| `ok` | answered |
| `unreachable` | DNS, no route, connection refused, ssh connect timeout (node down?) |
| `auth` | ssh key or host-key problem: fix your ssh setup. "Host key verification failed" on a node you never logged in to: `ssh` to it once, or set `accept_new_host_keys = true` in `[ssh]` |
| `timeout` | connected but did not finish in time (overloaded node, hung mount) |
| `error` | command ran but output was incomplete; see `error` |
| `missing` | storage path does not exist |

### Exit codes

`0` ran and at least one target answered; `1` nothing answered (or `--strict` and any node
or storage path failed); `2` bad arguments or config; `3` `free` found no node that fits.

## What the numbers mean

- **CPU used %**: from two reads of `/proc/stat`, 1 s apart (`--sample`). iowait counts as idle.
- **Idle cores** = cores x (1 - CPU used %).
- **Load/core**: 1-minute load average / cores. Load also counts processes waiting on I/O.
- **Memory used** is `free`'s "used" (page cache excluded); **Avail** is `MemAvailable`.
- **Busy cores** (procs): CPU time each user's processes used during the sample, in cores
  (1.0 = one core fully busy). Not `ps %CPU`, which is a lifetime average.
- **RSS GB** (procs): sum of resident memory. Shared pages count once per process, so this is
  an upper bound for programs with many processes sharing memory.
- **Service accounts** (UID <= 999, plus `procs.system_users`) are hidden in `procs` unless `--system`.
- **free**: free cores = min(idle cores, cores - load), minus `--reserve-cores`; free memory =
  available - `--reserve-mem`; a GPU is free if utilisation <= 10 % and memory used <= 10 %.
  `slots` = how many copies of the job fit. It is a snapshot: others may start jobs a minute later.

Sizes are binary: GB = GiB, TB = TiB.

## Configuration

```bash
clusterstat config init          # writes ~/.config/clusterstat/config.toml
```

Lookup order: `--config FILE`, `$CLUSTERSTAT_CONFIG`, `~/.config/clusterstat/config.toml`,
built-in defaults. Keys you leave out keep the built-in value. The template documents every key
(nodes, domain, storage paths, ssh user/timeouts, sample length, disk excludes, colour
thresholds, GPU-free limits, service accounts).

## Python / notebooks

```python
import clusterstat as cs

cfg = cs.load_config()
hosts = cs.resolve_hosts(cfg)                     # or cs.resolve_hosts(cfg, ["seismic[1-5]"])
nodes = cs.get_nodes(hosts, cfg)                  # list of dicts, one per node
df = cs.to_dataframe(nodes)                       # needs pandas
cs.suggest(nodes, cores=16, mem_gb=64)            # what `clusterstat free` prints
procs = cs.get_procs(hosts, cfg)
cs.user_summary(procs, users=["alice"])
cs.get_disks(hosts, cfg)
cs.get_storage(cfg["storage_paths"])
```

See `examples/cluster_check.ipynb`.

## How it works

For each node, one `ssh -o BatchMode=yes host bash -s` runs a short shell script (standard
tools: `nproc`, `lscpu`, `/proc`, `free`, `nvidia-smi`, `ps`, `df`, gawk) that prints
`KEY=value` lines and ends with `END=1`. All nodes are queried in parallel threads; parsing
happens locally. Nothing is installed or written on the nodes.

## Development

```bash
pip install -e '.[test,pandas]'
pytest -q                       # no ssh needed: remote output is canned
```

## Author

Hongrui Peng, UT Austin, Jackson School of Geosciences. MIT license.

## Acknowledgements

Developed by Hongrui Peng with help from Claude (Anthropic) and ChatGPT (OpenAI).
