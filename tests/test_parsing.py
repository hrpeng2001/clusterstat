"""Parsers and pure logic, fed with canned remote output (no ssh)."""
from __future__ import annotations

import pytest

from clusterstat import config as C
from clusterstat import disks, nodes, placement, procs, storage
from clusterstat.ssh import AUTH, ERROR, OK, UNREACHABLE, classify, parse_kv

NODE_OUT = """\
HOSTNAME=seismic5.geo.utexas.edu
CPU_CORES=16
CPU_MODEL=Intel(R) Xeon(R) "Gold" 6130, rev 2
LOADAVG=4.00 3.50 3.00 2/900 12345
UPTIME=518400.5
CPU1=cpu  1000 0 1000 8000 0 0 0 0 0 0
CPU2=cpu  1250 0 1250 8500 0 0 0 0 0 0
MEM_TOTAL=137438953472
MEM_USED=34359738368
MEM_FREE=68719476736
MEM_AVAIL=103079215104
SWAP_TOTAL=0
SWAP_USED=0
GPU_TOOL=1
GPU=0, Quadro P1000, 512, 4096, 7
GPU=1, NVIDIA A100-SXM4-40GB, [N/A], 40960, 0
END=1
"""


def test_node_record_and_quotes_in_names():
    r = nodes.parse_node_output("seismic5.geo.utexas.edu", "seismic5", NODE_OUT)
    assert r["status"] == OK
    assert r["cpu_model"] == 'Intel(R) Xeon(R) "Gold" 6130, rev 2'  # broke the old JSON path
    assert r["cpu_cores"] == 16
    assert r["load_1m"] == 4.0 and r["load_per_core"] == 0.25
    assert r["cpu_used_pct"] == 50.0          # busy 500 of 1000 ticks
    assert r["cpu_idle_cores"] == 8.0
    assert r["mem_total_gb"] == 128.0 and r["mem_used_pct"] == 25.0 and r["mem_available_gb"] == 96.0
    assert r["uptime_days"] == 6.0
    assert r["gpu_count"] == 2 and r["gpus"][1]["mem_used_mb"] is None
    assert r["gpu_names"] == "Quadro P1000; NVIDIA A100-SXM4-40GB"


def test_node_incomplete_output_is_error_not_dead():
    r = nodes.parse_node_output("h", "h", "HOSTNAME=h\nEND=1\n")
    assert r["status"] == "error" and "incomplete" in r["error"]


def test_cpu_used_pct_iowait_is_idle():
    assert nodes.cpu_used_pct("cpu 0 0 0 100 100 0 0 0", "cpu 100 0 0 150 150 0 0 0") == 50.0
    assert nodes.cpu_used_pct("cpu 1 1 1 1", "cpu 1 1 1 1") is None
    assert nodes.cpu_used_pct("", "") is None


def test_gpu_line_with_comma_in_name():
    g = nodes.parse_gpu_line("0, Tesla V100, PCIe, 10, 100, 50")
    assert g["name"] == "Tesla V100, PCIe" and g["mem_used_mb"] == 10 and g["util_pct"] == 50


@pytest.mark.parametrize("rc,out,err,status", [
    (255, "", "ssh: connect to host x port 22: No route to host", UNREACHABLE),
    (255, "", "ssh: Could not resolve hostname x: Name or service not known", UNREACHABLE),
    (255, "", "hp@x: Permission denied (publickey,gssapi-keyex).", AUTH),
    (0, "A=1\nEND=1\n", "", OK),
    (1, "A=1\n", "bash: line 3: boom", ERROR),
    (0, "A=1\n", "", ERROR),       # finished without the END marker
])
def test_classify(rc, out, err, status):
    assert classify(rc, out, err)[0] == status


def test_classify_short_unreachable_message():
    assert classify(255, "", "ssh: connect to host x port 22: No route to host")[1] == "No route to host"


def test_parse_kv_ignores_noise():
    kv = parse_kv("Welcome banner = hi\nA=1\nA=2\nlowercase=3\nB=x=y\n")
    assert kv == {"A": ["1", "2"], "B": ["x=y"]}


# ----------------------------------------------------------------------------- config
def test_expand_patterns():
    assert C.expand_nodes(["seismic[1-3,7]", "thunderhead-3"]) == [
        "seismic1", "seismic2", "seismic3", "seismic7", "thunderhead-3"]
    assert C.expand_nodes(["n[08-10]"]) == ["n08", "n09", "n10"]
    assert C.expand_nodes(["a[1-2],b c,a1"]) == ["a1", "a2", "b", "c"]
    with pytest.raises(C.ConfigError):
        C.expand_nodes(["bad[3-1]"])
    with pytest.raises(C.ConfigError):
        C.expand_nodes(["bad[1-2"])


def test_resolve_hosts_domain_and_exclude():
    cfg = {"domain": "geo.utexas.edu", "nodes": ["seismic[1-3]", "other.example.org"]}
    hosts = C.resolve_hosts(cfg, exclude=["seismic2"])
    assert hosts == ["seismic1.geo.utexas.edu", "seismic3.geo.utexas.edu", "other.example.org"]
    assert C.short_name(hosts[0], "geo.utexas.edu") == "seismic1"


def test_user_config_overrides_defaults(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text('nodes = ["n[1-2]"]\ndomain = ""\n[ssh]\ntimeout = 9\n')
    cfg = C.load_config(str(f))
    assert cfg["nodes"] == ["n[1-2]"] and cfg["ssh"]["timeout"] == 9
    assert cfg["ssh"]["connect_timeout"] == 5          # untouched default kept
    assert cfg["_source"] == str(f)
    monkeypatch.setenv(C.ENV_VAR, str(f))
    assert C.load_config()["_source"] == str(f)


@pytest.mark.parametrize("text, msg", [
    ('nodes = "seismic[1-3]"\n', "'nodes' must be a list"),
    ('[thresold]\ncpu_warn = 5\n', "did you mean 'thresholds'"),
    ('[ssh]\ntimout = 5\n', "did you mean 'ssh.timeout'"),
    ('[ssh]\ntimeout = "10"\n', "'ssh.timeout' must be a number"),
    ('[ssh]\naccept_new_host_keys = 1\n', "must be true/false"),
    ('storage_paths = [1, 2]\n', "list of strings"),
])
def test_config_errors_name_the_key(tmp_path, text, msg):
    f = tmp_path / "c.toml"
    f.write_text(text)
    with pytest.raises(C.ConfigError, match=msg.replace("[", r"\[").replace("'", ".")):
        C.load_config(str(f))


def test_default_config_file_validates_against_itself(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(C.default_config_text())
    assert C.load_config(str(f))["ssh"]["accept_new_host_keys"] is False


@pytest.mark.parametrize("name", ["-oProxyCommand=x", "a b;c", ".hidden", "x$(id)", "seis`id`"])
def test_bad_host_names_rejected(name):
    with pytest.raises(C.ConfigError):
        C.resolve_hosts({"domain": "", "nodes": []}, [name])


def test_bad_ssh_user_rejected():
    with pytest.raises(C.ConfigError, match="ssh.user"):
        C.resolve_hosts({"domain": "", "nodes": ["a1"], "ssh": {"user": "-oX=y"}})


def test_ssh_argv_ends_options_before_host():
    from clusterstat.ssh import ssh_argv
    argv = ssh_argv("seismic1.x", user="bob")
    assert argv[-3:] == ["--", "bob@seismic1.x", "bash -s"]
    assert "StrictHostKeyChecking=accept-new" not in argv
    assert "StrictHostKeyChecking=accept-new" in ssh_argv("h", accept_new_host_keys=True)


# ----------------------------------------------------------------------------- procs
PROC_OUT = """\
CLK_TCK=100
PAGESIZE=4096
NCPU=8
T1=1000.0
S1=1,S,500,2000
S1=200,R,1000,262144
S1=201,S,50,1000
T2=1001.0
S2=1,S,501,2000
S2=200,R,1200,262144
S2=201,S,50,1000
S2=300,R,999999,10
U=1,0,root
U=200,1001,alice
U=201,1002,bob
U=300,1001,alice
END=1
"""


def test_proc_cpu_from_tick_differences():
    p = procs.parse_proc_output(PROC_OUT)
    a = p["users"]["alice"]
    # pid 200: 200 ticks in 1 s = 200 %; pid 300 is new and capped at 8 cores x 1 s = 800 %
    assert a["cpu_pct"] == 1000.0
    assert a["processes"] == 2 and a["active"] == 2
    assert a["rss_gb"] == 1.0                      # 262144 pages x 4 KiB
    assert p["users"]["root"]["cpu_pct"] == 1.0
    assert p["total_processes"] == 4 and p["active_processes"] == 2
    assert p["users"]["alice"]["uid"] == 1001


def test_proc_summaries_hide_system_and_filter_users():
    rec = {"node": "n1", "host": "n1", "status": OK, "error": "", "interval_s": 1.0,
           **procs.parse_proc_output(PROC_OUT)}
    rows = procs.node_summary([rec], top=5)
    assert [u["user"] for u in rows[0]["top_users"]] == ["alice", "bob"]      # root hidden (uid 0)
    rows = procs.node_summary([rec], include_system=True)
    assert "root" in [u["user"] for u in rows[0]["top_users"]]
    users = procs.user_summary([rec], users=["bob"])
    assert [u["user"] for u in users] == ["bob"]
    hidden = procs.node_summary([rec], sys_cfg={"system_users": ["bob"]})
    assert [u["user"] for u in hidden[0]["top_users"]] == ["alice"]


# ----------------------------------------------------------------------------- disks / storage
def test_disk_parse_and_excludes():
    out = ("DISK=/dev/mapper/r-root\txfs\t1000000000000\t100000000000\t900000000000\t/\n"
           "DISK=/dev/sda2\txfs\t1000000000\t500000000\t500000000\t/boot\n"
           "DISK=efivarfs\tefivarfs\t300\t50\t250\t/sys/firmware/efi/efivars\n"
           "DISK=/dev/sdb1\txfs\t2000000000000\t0\t2000000000000\t/data dir\nEND=1\n")
    rows = disks.parse_disk_output(out, ["efivarfs"], ["/boot"])
    assert [r["mount"] for r in rows] == ["/", "/data dir"]
    assert rows[0]["used_pct"] == 10.0


def test_storage_df_parse_and_missing_path(tmp_path):
    text = ("Filesystem 1B-blocks Used Avail Mounted on\n"
            "nas:/vol 1099511627776 549755813888 549755813888 /home/s1\n")
    r = storage.parse_df("/home/s1", text)
    assert r["status"] == OK and r["used_pct"] == 50.0 and r["total_tb"] == 1.0
    assert storage.query_path(str(tmp_path / "nope"))["status"] == storage.MISSING
    assert storage.query_path(str(tmp_path))["status"] == OK


# ----------------------------------------------------------------------------- suggest
def _node(name, cores, used_pct, load, avail_gb, gpus=()):
    return {"node": name, "host": name, "status": OK, "cpu_cores": cores, "cpu_used_pct": used_pct,
            "load_1m": load, "mem_available_gb": avail_gb, "mem_total_gb": avail_gb, "gpus": list(gpus),
            "gpu_names": None}


def test_suggest_slots_and_ranking():
    recs = [_node("a", 64, 50.0, 30.0, 100.0),     # 32 idle by cpu%, 34 by load -> 32
            _node("b", 16, 0.0, 0.0, 500.0),
            _node("c", 128, 0.0, 120.0, 1000.0),   # load says busy -> 8 free
            {"node": "d", "status": UNREACHABLE}]
    rows = placement.suggest(recs, cores=8, mem_gb=40)
    assert [(r["node"], r["slots"]) for r in rows] == [("a", 2), ("b", 2), ("c", 1)]  # ties: more free cores first
    assert placement.suggest(recs, cores=8, mem_gb=40, reserve_cores=1)[-1]["slots"] == 1
    assert [r["node"] for r in placement.suggest(recs, cores=40)] == []
    assert len(placement.suggest(recs, cores=40, show_all=True)) == 3


def test_suggest_gpus():
    idle = {"util_pct": 0, "mem_used_mb": 100, "mem_total_mb": 16000}
    busy = {"util_pct": 90, "mem_used_mb": 9000, "mem_total_mb": 16000}
    recs = [_node("g", 32, 0, 0, 200, [idle, busy, idle])]
    assert placement.suggest(recs, cores=1, gpus=1)[0]["slots"] == 2
    assert placement.suggest(recs, cores=1, gpus=3) == []
