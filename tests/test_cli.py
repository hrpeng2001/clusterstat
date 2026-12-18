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
