# pressure_summary.py: percentages against the limits, rejection rates, nodes that can index
from pressure_summary import summarize_pressure


def node(ts, roles, rejections=(0, 0, 0), all_bytes=50, replica=30, total_bytes=1000):
    return {"name": "n-" + roles[0], "ip": "10.0.0.1:9300", "roles": roles, "timestamp": ts,
            "indexing_pressure": {"memory": {
                "limit_in_bytes": 100,
                "current": {"combined_coordinating_and_primary_in_bytes": 20, "coordinating_in_bytes": 10,
                            "primary_in_bytes": 10, "replica_in_bytes": replica, "all_in_bytes": all_bytes},
                "total": {"all_in_bytes": total_bytes,
                          **dict(zip(("coordinating_rejections", "primary_rejections", "replica_rejections"), rejections))}}},
            "jvm": {"mem": {"heap_used_in_bytes": 25, "heap_max_in_bytes": 100}}}


def test_percentages_and_can_index():
    s = summarize_pressure({"nodes": {"a": node(1000, ["data_hot"]), "b": node(1000, ["ingest"]),
                                      "c": node(1000, ["data_frozen"]), "d": node(1000, ["data_warm"]),
                                      "e": node(1000, ["data_cold"]), "f": node(1000, ["data_content"])}}, None)
    by = {n["id"]: n for n in s["nodes"]}
    a = by["a"]
    assert (a["percent"], a["coordinating_primary_percent"], a["replica_percent"]) == (50.0, 20.0, 20.0)
    assert a["heap_percent"] == 25.0 and a["role_letters"] == "h" and a["group"] == "hot"
    assert a["can_index"] and by["f"]["can_index"]
    assert not any(by[x]["can_index"] for x in ("b", "c", "d", "e"))
    assert a["rejections_rate"] is None


def test_rejection_rates():
    s1 = summarize_pressure({"nodes": {"a": node(10_000, ["data"])}}, None)
    s2 = summarize_pressure({"nodes": {"a": node(20_000, ["data"], rejections=(10, 0, 20))}}, s1["counters"])
    a = s2["nodes"][0]
    assert (a["coordinating_rejections_rate"], a["primary_rejections_rate"], a["replica_rejections_rate"]) == (1.0, 0.0, 2.0)
    assert a["rejections_rate"] == 3.0 and a["rejections_total"] == 30


def test_recently_active():
    idle = dict(all_bytes=0, replica=0)
    s1 = summarize_pressure({"nodes": {"w": node(0, ["data_warm"], **idle), "b": node(0, ["ingest"], **idle)}}, None)
    assert not any(n["recently_active"] for n in s1["nodes"])          # first sample, nothing in flight
    # coordinating node processed bulks since the previous sample: active; warm node idle
    s2 = summarize_pressure({"nodes": {"w": node(10_000, ["data_warm"], **idle),
                                       "b": node(10_000, ["ingest"], total_bytes=5000, **idle)}}, s1["counters"])
    by = {n["id"]: n for n in s2["nodes"]}
    assert by["b"]["recently_active"] and by["b"]["last_active"] == 10_000 and not by["w"]["recently_active"]
    # idle again: still shown within the window, hidden after it
    s3 = summarize_pressure({"nodes": {"b": node(250_000, ["ingest"], total_bytes=5000, **idle)}}, s2["counters"])
    assert s3["nodes"][0]["recently_active"] and s3["nodes"][0]["last_active"] == 10_000
    s4 = summarize_pressure({"nodes": {"b": node(400_000, ["ingest"], total_bytes=5000, **idle)}}, s3["counters"])
    assert not s4["nodes"][0]["recently_active"]
    # memory in use now counts as activity
    s5 = summarize_pressure({"nodes": {"w": node(0, ["data_warm"], all_bytes=10)}}, None)
    assert s5["nodes"][0]["recently_active"]


def test_split_and_tiers():
    s = summarize_pressure({"nodes": {"a": node(1000, ["data_hot"]), "b": node(1000, ["data_hot"], all_bytes=90, replica=80),
                                      "c": node(1000, ["ingest"], all_bytes=0, replica=0),
                                      "w": node(1000, ["data_warm"], all_bytes=0, replica=0)}}, None)
    by = {n["id"]: n for n in s["nodes"]}
    assert by["a"]["shares"] == {"coordinating": 20.0, "primary": 20.0, "replica": 60.0} and by["a"]["bottleneck"] == "replica"
    # c: coordinating 10, primary 10 of the fake data, replica 0 -> tie, first stage wins
    assert by["c"]["bottleneck"] == "coordinating"
    hot = s["tiers"][0]
    assert hot["group"] == "hot" and hot["nodes"] == 2 and hot["max_percent"] == 90.0 and hot["max_node"] == "n-data_hot"
    assert hot["avg_percent"] == 70.0 and hot["replica"] == 110 and hot["bottleneck"] == "replica"
    assert [t["group"] for t in s["tiers"]] == ["hot"]           # idle warm / coordinating nodes: not indexing
    assert [t["group"] for t in s["tiers_all"]] == ["hot", "warm", "coordinating"]
    from pressure_summary import history_entries, split
    assert split(0, 0, 0) == {"shares": None, "bottleneck": None}
    assert set(history_entries(s["nodes"])["a"]["metrics"]) == {"percent", "rejections_rate", "coordinating", "primary", "replica"}
