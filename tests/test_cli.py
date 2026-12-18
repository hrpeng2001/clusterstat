"""CLI end to end with ssh replaced by canned output."""
from __future__ import annotations

import json

import pytest

from clusterstat import cli, ssh
from clusterstat.ssh import SshResult

from test_parsing import NODE_OUT, PROC_OUT


@pytest.fixture
def fake_ssh(monkeypatch, tmp_path):
    """seismic1 answers, seismic2 has no route; config points at a temp file."""
    cfg = tmp_path / "c.toml"
    cfg.write_text('nodes = ["seismic[1-2]"]\nstorage_paths = ["%s"]\n' % tmp_path)
    monkeypatch.setenv("CLUSTERSTAT_CONFIG", str(cfg))

    def fake_run(host, script, **kw):
        if host.startswith("seismic2"):
            return SshResult(host, ssh.UNREACHABLE, error="No route to host", returncode=255)
        if "/proc/loadavg" in script:
            out = NODE_OUT
        elif "CLK_TCK" in script:
            out = PROC_OUT
        else:
            out = "DISK=/dev/sda1\txfs\t1000000000000\t100000000000\t900000000000\t/\nEND=1\n"
        return SshResult(host, ssh.OK, stdout=out, returncode=0)

    monkeypatch.setattr(ssh, "ssh_run", fake_run)
    return tmp_path


def _json(capsys, argv):
    code = cli.main(argv + ["--json"])
    return code, json.loads(capsys.readouterr().out)


def test_nodes_json(fake_ssh, capsys):
    code, out = _json(capsys, ["nodes"])
    assert code == 0
    assert out["command"] == "nodes" and out["schema"] == 1
    assert [n["status"] for n in out["nodes"]] == ["ok", "unreachable"]
    assert out["summary"]["nodes_down"] == ["seismic2"]
    assert cli.main(["nodes", "--json", "--strict"]) == 1


def test_default_command_is_overview(fake_ssh, capsys):
    code, out = _json(capsys, [])
    assert code == 0 and out["command"] == "overview" and out["storage"][0]["status"] == "ok"


def test_procs_json_and_csv(fake_ssh, capsys, tmp_path):
    csv_path = tmp_path / "p.csv"
    code, out = _json(capsys, ["procs", "--csv", str(csv_path)])
    assert code == 0
    assert out["users"][0]["user"] == "alice"
    assert csv_path.exists() and (tmp_path / "p_users.csv").exists()


def test_free_exit_codes(fake_ssh, capsys):
    code, out = _json(capsys, ["free", "--cores", "4"])
    assert code == 0 and out["total_slots"] == 2           # 8 idle cores (cpu) vs 12 (load)
    code, out = _json(capsys, ["free", "--cores", "64"])
    assert code == 3 and out["nodes"] == []


def test_disks_table_runs(fake_ssh, capsys):
    assert cli.main(["disks", "--no-color"]) == 0
    assert "/" in capsys.readouterr().out


def test_all_down_exit_1(fake_ssh, capsys):
    assert cli.main(["nodes", "-n", "seismic2", "--json"]) == 1


def test_bad_pattern_exit_2(fake_ssh, capsys):
    assert cli.main(["nodes", "-n", "seismic[5-1]"]) == 2


def test_config_init_and_path(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CLUSTERSTAT_CONFIG", raising=False)
    dest = tmp_path / "x" / "config.toml"
    assert cli.main(["config", "init", "--config", str(dest)]) == 0
    assert dest.exists()
    assert cli.main(["config", "init", "--config", str(dest)]) == 2   # no overwrite
    assert cli.main(["config", "show", "--config", str(dest)]) == 0


def test_overview_strict_counts_storage(fake_ssh, capsys, tmp_path):
    cfg = tmp_path / "s.toml"
    cfg.write_text('nodes = ["seismic1"]\nstorage_paths = ["%s"]\n' % (tmp_path / "missing"))
    assert cli.main(["overview", "--config", str(cfg), "--json"]) == 0
    assert cli.main(["overview", "--config", str(cfg), "--json", "--strict"]) == 1


def test_bad_config_and_bad_node_exit_2(fake_ssh, capsys, tmp_path):
    cfg = tmp_path / "bad.toml"
    cfg.write_text('nodes = "seismic1"\n')
    assert cli.main(["nodes", "--config", str(cfg)]) == 2
    assert "must be a list" in capsys.readouterr().err
    assert cli.main(["nodes", "--nodes=-oProxyCommand=x"]) == 2


# ----------------------------------------------------------------------------- watch
def _rec(i, status="ok", idle=8.0):
    from clusterstat.nodes import empty_record
    r = empty_record("n%d" % i, "n%d" % i, status, "" if status == "ok" else "No route to host")
    if status == "ok":
        r.update(cpu_cores=16, cpu_used_pct=50.0, cpu_idle_cores=idle, load_per_core=0.5, mem_used_gb=1.0,
                 mem_total_gb=100.0, mem_available_gb=99.0, mem_used_pct=1.0, gpu_count=1,
                 gpu_names="NVIDIA A Very Long GPU Name Indeed", gpu_mem_used_gb=0.1, gpu_mem_total_gb=20.0,
                 gpu_util_pct=0.0)
    return r


@pytest.mark.parametrize("height, width", [(50, 120), (24, 80), (15, 80), (24, 100)])
def test_watch_frame_never_taller_than_terminal(height, width):
    import io
    from rich.console import Console
    from clusterstat.config import load_config
    from clusterstat.watch import build_frame
    con = Console(width=width, height=height, file=io.StringIO(), force_terminal=True)
    recs = [_rec(i, "unreachable" if i in (3, 9) else "ok") for i in range(24)]
    store = [{"path": "/home/some_long_path_%d" % i, "status": "ok", "used_pct": 95.0, "available_tb": 3.0}
             for i in range(3)]
    frame = build_frame(con, recs, store, load_config(), state="updated 12:00:00  |  next in 5 s")
    lines = ["".join(s.text for s in ln) for ln in con.render_lines(frame)]
    assert len(lines) <= height
    text = "\n".join(lines)
    assert "8/16" in text and " 1/100G" in text and "Status" in text      # only the GPU column is cut
    assert "Storage:" in text and "not ok:" in text
    shown = sum(1 for i in range(24) if "\n n%d " % i in text or "\nn%d " % i in text)
    assert ("+%d more" % (24 - shown) in text) if shown < 24 else ("more node" not in text)


def test_watch_sort_idle_puts_down_nodes_last():
    from clusterstat.watch import order_rows
    recs = [_rec(1, idle=2), _rec(2, "timeout"), _rec(3, idle=9)]
    assert [r["node"] for r in order_rows(recs, "idle")] == ["n3", "n1", "n2"]
    assert [r["node"] for r in order_rows(recs, "node")] == ["n1", "n2", "n3"]


def test_watch_runs_count_times():
    import io
    from rich.console import Console
    from clusterstat.config import load_config
    from clusterstat.watch import run_watch
    calls = []
    con = Console(width=90, height=30, file=io.StringIO(), force_terminal=True)
    recs = run_watch(con, load_config(), lambda: calls.append(1) or [_rec(1)], lambda: [],
                     interval=0.02, count=3, tick=0.01)
    assert len(calls) == 3 and recs[0]["node"] == "n1"


def test_watch_refuses_pipes_and_short_intervals(fake_ssh, capsys):
    assert cli.main(["watch"]) == 2
    assert "interactive terminal" in capsys.readouterr().err
    for bad in ("2", "nan"):
        assert cli.main(["watch", "--interval", bad]) == 2


# ----------------------------------------------------------------------------- agent-setup
@pytest.fixture
def agent_dirs(monkeypatch, tmp_path):
    monkeypatch.delenv("CLUSTERSTAT_CONFIG", raising=False)
    claude, codex = tmp_path / "claude", tmp_path / "codex"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    return claude, codex


def test_agent_setup_install_update_remove(agent_dirs, capsys):
    claude, codex = agent_dirs
    assert cli.main(["agent-setup"]) == 1                     # no agent on this account
    claude.mkdir(), codex.mkdir()
    mine = "# My rules\n\nAlways use tabs.\n"
    (codex / "AGENTS.md").write_text(mine)
    assert cli.main(["agent-setup", "--print"]) == 0
    assert not (claude / "skills").exists() and (codex / "AGENTS.md").read_text() == mine
    assert cli.main(["agent-setup"]) == 0
    skill = claude / "skills" / "clusterstat" / "SKILL.md"
    assert skill.read_text().startswith('---\nname: clusterstat\ndescription: "')
    first = (codex / "AGENTS.md").read_text()
    assert first.startswith(mine) and "free --cores C" in first and "seismic[1-23]" in first
    capsys.readouterr()
    assert cli.main(["agent-setup"]) == 0                     # again: no duplicate section
    assert capsys.readouterr().out.count("unchanged") == 2
    (codex / "AGENTS.md").write_text(first.replace("read-only", "OLD") + "After.\n")
    assert cli.main(["agent-setup"]) == 0
    assert (codex / "AGENTS.md").read_text() == first + "After.\n"
    (codex / "AGENTS.md").write_text(first)
    assert cli.main(["agent-setup", "--remove"]) == 0
    assert (codex / "AGENTS.md").read_text() == mine and not skill.parent.exists()


def test_agent_setup_remove_keeps_an_empty_codex_file(agent_dirs):
    _, codex = agent_dirs
    codex.mkdir()
    (codex / "AGENTS.md").write_text("")
    assert cli.main(["agent-setup"]) == 0 and cli.main(["agent-setup", "--remove"]) == 0
    assert (codex / "AGENTS.md").read_text() == ""


def test_agent_setup_leaves_foreign_or_damaged_files_alone(agent_dirs, capsys):
    from clusterstat import agent_setup as A
    claude, codex = agent_dirs
    skill = claude / "skills" / "clusterstat" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("my own skill\n")
    assert cli.main(["agent-setup", "--agent", "claude"]) == 2
    assert cli.main(["agent-setup", "--agent", "claude", "--remove"]) == 0
    assert skill.read_text() == "my own skill\n"
    codex.mkdir()
    broken = "rules\n" + A.BEGIN + "\nno end marker\nmore rules\n"
    (codex / "AGENTS.md").write_text(broken)
    for extra in ([], ["--remove"]):
        assert cli.main(["agent-setup", "--agent", "codex"] + extra) == 2
    assert (codex / "AGENTS.md").read_text() == broken


def test_agent_setup_keeps_symlink_and_custom_config(agent_dirs, tmp_path):
    claude, codex = agent_dirs
    codex.mkdir()
    real = tmp_path / "dotfiles.md"
    real.write_text("shared rules\n")
    (codex / "AGENTS.md").symlink_to(real)
    cfg = tmp_path / "my cfg.toml"
    cfg.write_text('nodes = ["abc[1-2]"]\ndomain = ""\n')
    assert cli.main(["agent-setup", "--agent", "codex", "--config", str(cfg)]) == 0
    text = real.read_text()
    assert (codex / "AGENTS.md").is_symlink() and text.startswith("shared rules\n")
    assert "--config '%s'" % cfg.resolve() in text and "abc[1-2]" in text
