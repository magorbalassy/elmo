# node_summary.py: tiers, role letters, percentages, rates, totals (no Elasticsearch needed)
import pytest

from node_summary import _ip, memory, node_group, parse_node_info, role_letters, summarize


@pytest.mark.parametrize("roles,group", [
    (["data_content", "data_hot", "ingest"], "hot"),   # hot wins over content
    (["data_warm", "data_cold"], "warm"),              # hottest tier wins
    (["data_frozen"], "frozen"),
    (["data_content", "ingest"], "content"),
    (["data", "master"], "content"),                   # generic data -> content
    (["master", "voting_only"], "master"),
    (["ml", "remote_cluster_client"], "ml"),
    (["ingest"], "coordinating"),
    ([], "coordinating"),
])
def test_node_group(roles, group):
    assert node_group(roles) == group


def test_role_letters():
    assert role_letters(["master", "data_hot", "data_content", "ingest"]) == "hims"
    assert role_letters([]) == "-"


@pytest.mark.parametrize("value,ip", [
    ("10.1.2.3:9300", "10.1.2.3"),
    ("[fe80::1]:9300", "fe80::1"),
    ("fe80::1", "fe80::1"),
    (["10.0.0.1:9300"], "10.0.0.1"),
    (None, None),
])
def test_ip(value, ip):
    assert _ip(value) == ip


STATS = {"cluster_name": "c", "nodes": {
    "b": {"name": "node-b", "ip": "10.0.0.2:9300", "roles": ["data_hot"],
          "os": {"cpu": {"percent": 5, "load_average": {"1m": 1, "5m": 2, "15m": 3}},
                 "mem": {"total_in_bytes": 100, "used_in_bytes": 50}, "swap": {"total_in_bytes": 10, "used_in_bytes": 1}},
          "jvm": {"mem": {"heap_used_in_bytes": 30, "heap_max_in_bytes": 100}},
          "fs": {"total": {"total_in_bytes": 200, "available_in_bytes": 50}}},
    "a": {"name": "Node-a", "ip": "10.0.0.1:9300", "roles": ["master"],
          "os": {"cpu": {"percent": 1}, "mem": {}, "swap": {"total_in_bytes": 0}}, "jvm": {"mem": {}}, "fs": {}},
}}
INFO = {"a": {"compressed_oops": True}, "b": {"compressed_oops": False, "version": "9.1.0", "cpu_cores": 8}}


def test_summarize_basics():
    s = summarize(STATS, "a", INFO)
    a, b = s["nodes"]
    assert [n["name"] for n in s["nodes"]] == ["Node-a", "node-b"]  # sorted, case-insensitive
    assert a["master"] and not b["master"]
    assert (b["heap_percent"], b["disk_percent"], b["mem_percent"], b["disk_used"]) == (30.0, 75.0, 50.0, 150)
    assert a["heap_percent"] is None and a["disk_percent"] is None and a["load"] is None  # missing stats, no crash
    assert s["flags"] == {"swap_on": ["node-b"], "compressed_oops_off": ["node-b"], "compressed_oops_unknown": []}
    assert b["version"] == "9.1.0" and b["cpu_cores"] == 8 and a["version"] is None


def test_totals():
    t = summarize(STATS, "a", INFO)["totals"]
    assert t["heap_used"] == 30 and t["cpu_percent"] == 3.0 and t["disk_percent"] == 75.0
    assert t["index_rate"] is None  # first sample


def test_parse_node_info():
    info = parse_node_info({"nodes": {
        "x": {"version": "9.1.0", "os": {"allocated_processors": 4, "available_processors": 16},
              "jvm": {"using_compressed_ordinary_object_pointers": "true"}},
        "y": {"version": "9.1.0", "os": {"available_processors": 2}, "jvm": {}},
    }})
    assert info["x"]["cpu_cores"] == 4 and info["y"]["cpu_cores"] == 2  # allocated preferred
    assert info["x"]["compressed_oops"] is True and info["y"]["compressed_oops"] is None


def node(ts, idx, q, wr, gc_n, gc_ms, rej=(0, 0, 0)):
    return {"name": "n", "roles": ["data_hot"], "timestamp": ts,
            "jvm": {"uptime_in_millis": 1000,
                    "gc": {"collectors": {"old": {"collection_count": gc_n, "collection_time_in_millis": gc_ms}}}},
            "indices": {"indexing": {"index_total": idx}, "search": {"query_total": q}},
            "thread_pool": {"write": {"queue": 3, "rejected": wr}, "search": {"queue": 0, "rejected": 0}},
            "indexing_pressure": {"memory": {
                "current": {"all_in_bytes": 25}, "limit_in_bytes": 100,
                "total": dict(zip(("coordinating_rejections", "primary_rejections", "replica_rejections"), rej))}}}


def two_samples():
    s1 = summarize({"nodes": {"n1": node(10_000, 1000, 500, 2, 1, 100)}}, None, {})
    return summarize({"nodes": {"n1": node(20_000, 6000, 1500, 12, 2, 600, rej=(1, 2, 2))}}, None, {}, s1["counters"])


def test_rates():
    s2 = two_samples()
    r = s2["nodes"][0]
    assert r["index_rate"] == 500.0       # per second, ES timestamps
    assert r["search_rate"] == 100.0
    assert r["write_rejected_rate"] == 1.0
    assert r["pressure_rejected_rate"] == 0.5  # sum of the 3 rejection counters
    assert (r["gc_old_rate"], r["gc_old_time_rate"]) == (0.1, 50.0)
    assert (r["write_queue"], r["pressure_percent"]) == (3, 25.0)
    assert (s2["totals"]["index_rate"], s2["totals"]["search_rate"]) == (500.0, 100.0)


def test_no_rate_after_restart_new_node_or_same_timestamp():
    s2 = two_samples()
    restarted = summarize({"nodes": {"n1": node(30_000, 10, 5, 0, 0, 0)}}, None, {}, s2["counters"])
    assert restarted["nodes"][0]["index_rate"] is None and restarted["nodes"][0]["gc_old_rate"] is None
    new = summarize({"nodes": {"n2": node(30_000, 10, 5, 0, 0, 0)}}, None, {}, s2["counters"])
    assert new["nodes"][0]["index_rate"] is None
    same_ts = summarize({"nodes": {"n1": node(20_000, 7000, 1500, 12, 2, 600)}}, None, {}, s2["counters"])
    assert same_ts["nodes"][0]["index_rate"] is None


def test_memory_container_limit_or_host():
    host = {"mem": {"total_in_bytes": 64, "used_in_bytes": 60}}
    assert memory(host) == {"mem_used": 60, "mem_total": 64, "mem_source": "host"}
    limited = {**host, "cgroup": {"memory": {"limit_in_bytes": "16", "usage_in_bytes": "8"}}}
    assert memory(limited) == {"mem_used": 8, "mem_total": 16, "mem_source": "container"}
    unlimited = {**host, "cgroup": {"memory": {"limit_in_bytes": "max", "usage_in_bytes": "8"}}}
    assert memory(unlimited)["mem_source"] == "host"
    huge = {**host, "cgroup": {"memory": {"limit_in_bytes": "9223372036854771712", "usage_in_bytes": "8"}}}
    assert memory(huge)["mem_source"] == "host"
