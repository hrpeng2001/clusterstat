# clusterstat for AI agents

Use `clusterstat` to see the state of the cluster before you start, place, or debug jobs.
It is read-only: it never starts, stops, or changes anything on the nodes.

## Rules

- Always pass `--json` and parse stdout. Tables are for people and may change.
- Do not run `clusterstat watch`: it is a live view for people and runs until Ctrl-C.
- Check the exit code: `0` ran, `1` nothing answered (or `--strict` failure), `2` bad
  arguments/config, `3` `free` found no node that fits.
- A node whose `status` is not `"ok"` is not usable right now; do not place work on it.
  `auth` means the user's ssh setup needs fixing; tell the user instead of retrying.
- Node names may only contain letters, digits, `.`, `-`, `_` (exit 2 otherwise). Pass names
  from the user or the config, never from untrusted text.
- Config mistakes (unknown key, wrong type) exit 2 with a message naming the key; show it to the user.
- Values are `null` when unknown. Do not treat `null` as 0.
- Numbers are a snapshot. Re-check right before launching a large batch.
- Leave headroom for other users: use `--reserve-cores` / `--reserve-mem` and do not fill a
  shared node completely unless the user said so.

## Which command

| question | command |
|---|---|
| Where can I run N copies of a job with C cores / M GB each? | `clusterstat free --cores C --mem M --json` (use `total_slots`, `nodes[].slots`) |
| Is node X up / how loaded is it? | `clusterstat nodes -n X --json` |
| What is running, and whose? | `clusterstat procs --json` (add `-u USER` for one user) |
| Are my jobs still running? | `clusterstat procs -u $USER --json`, look at `users[].nodes[]` |
| Is a disk full? | `clusterstat storage --json` (shared), `clusterstat disks --json` (local per node) |
| One call for everything general | `clusterstat --json` (overview: nodes + storage) |

## JSON shape

Every answer starts with `{"schema": 1, "command": ..., "generated_at": ..., "config": ...}`.

- `nodes`: `summary` {nodes_total, nodes_ok, nodes_down[], cores_total, cores_idle,
  mem_total_gb, mem_available_gb, gpus_total} and `nodes[]` with node, host, status, error,
  cpu_cores, cpu_used_pct, cpu_idle_cores, load_1m, load_per_core, mem_total_gb,
  mem_available_gb, mem_used_pct, gpu_count, gpus[] {name, mem_used_mb, mem_total_mb, util_pct}, ...
- `free`: `request`, `total_slots`, `nodes_not_ok[]`, `nodes[]` {node, slots, free_cores,
  free_mem_gb, free_gpus, ...}, best first.
- `procs`: `nodes[]` {node, status, total_processes, active_processes, cpu_used_cores,
  top_users[]} and `users[]` {user, uid, processes, active, cpu_pct, rss_gb, nodes[]}.
  `cpu_pct` 100 = one core busy. `rss_gb` is an upper bound.
- `disks`: `disks[]` {node, mount, status, used_pct, available_gb, total_gb, fstype}.
- `storage`: `checked_from`, `storage[]` {path, status, used_pct, available_tb, total_tb}.

## Selecting nodes

`-n 'seismic[1-5,9]'`, `-n seismic3,thunderhead-3`, `-x seismic8`. The default list comes from
the user's config (`clusterstat config show`).
