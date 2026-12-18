# Changelog

## 0.3.0 (2026-12-18)

### New
- `clusterstat watch`: the overview as a live terminal view (`--interval`, `--sort idle`,
  `--count`). Fits the window, refreshes in the background, Ctrl-C quits at once.
- `clusterstat agent-setup`: writes a Claude Code skill and/or a marked section in Codex's
  `AGENTS.md`, so agents use clusterstat without being told about it. `--print` shows the text,
  `--remove` undoes it; existing content is never changed.

### Changed
- Needs `rich` 10.16 or newer (was 10).

## 0.2.1 (2026-12-17)

### Fixed
- Other users could not `pip install` from the shared folder (setuptools wrote build files
  into it: "Permission denied"). The build now uses hatchling, which writes nothing there.
  The version number lives only in `clusterstat/__init__.py`.
- Config files are checked: an unknown key (`[thresold]`) or a wrong type
  (`nodes = "seismic1"` instead of a list) now stops with a message naming the key and,
  for typos, the likely intended key. Before, typos were ignored and a string `nodes` gave
  "unbalanced brackets".
- Node names and `ssh.user` must be plain host names (letters, digits, `.`, `-`, `_`), and
  `ssh` gets `--` before the host, so a name can never be read as an ssh option.
- `overview --strict` now exits 1 when a storage path fails, not only when a node does.
- Tables written to a pipe or file are 120 columns wide (was 80, which wrapped the node table);
  `$COLUMNS` still wins.

### Docs
- README and handbook: install from your own downloaded copy (`pip install .` in the folder),
  not from a shared folder. Personal paths and user names removed from the docs and notebook.

### New
- `[ssh] accept_new_host_keys` (default `false`): accept a node's host key on first contact
  instead of reporting `auth: Host key verification failed`.
- `procs` documents its limits: very short-lived processes are not seen.

## 0.2.0 (2026-12-08)

First release as an installable package (`pip install`), replacing the three scripts in
`cluster_status_check/`.

### New
- `clusterstat` command with subcommands `overview` (default), `nodes`, `procs`, `disks`,
  `storage`, `free`, `config`; `--json` on every command, `--csv FILE`, stable exit codes.
- One TOML config file (`clusterstat config init`) for nodes, storage paths, ssh settings,
  colour thresholds; `-n 'seismic[1-5,9]'` / `-x` to pick nodes on the command line.
- `free`: nodes ranked by how many copies of a job (cores / memory / GPUs) fit right now.
- `procs`: measured per-user CPU (busy cores over a 1 s sample) and memory (RSS) per node,
  service accounts hidden by UID; replaces process counts only.
- `disks`: local filesystems on every node (`df -l`), e.g. `/` and `/dfs`.
- `AGENTS.md`: how AI agents should call the tool.
- Handbook for new users: `docs/clusterstat_handbook.pdf` (LaTeX source in `docs/handbook/`).
- Tables use a light, borderless style so the node table fits a ~90-column terminal
  (one line per node); only the GPU cell wraps in narrower windows.

### Fixed (compared with the scripts)
- Node data no longer goes through Python code generated on the remote side: CPU or GPU names
  with quotes, a missing or Python 2 `python` on the node, or an empty field made a healthy
  node show as "dead". The remote side now prints `KEY=value` lines; parsing is local.
- Failures are classified: `unreachable`, `auth`, `timeout`, `error` (instead of "dead").
  Unknown values are `null`, not `0`.
- Long user names were truncated by `ps -eo user=`; now `user:32=`.
- Storage: no `bash -lc` login shell and no `repr()` "quoting"; `df` gets the path as an
  argument, with a per-path timeout so a hung NFS mount cannot block the run.
- All nodes are queried at once (was 8 at a time); a full overview takes ~3 s.
- Node list was duplicated in two scripts; storage paths used `~/../../`.
- CPU usage is sampled over 1 s (was 0.4 s); `--sample` changes it.
