# pressure_summary.py: percentages against the limits, rejection rates, nodes that can index
from pressure_summary import summarize_pressure


def node(ts, roles, rejections=(0, 0, 0), all_bytes=50, replica=30):
    return {"name": "n-" + roles[0], "ip": "10.0.0.1:9300", "roles": roles, "timestamp": ts,
            "indexing_pressure": {"memory": {
                "limit_in_bytes": 100,
                "current": {"combined_coordinating_and_primary_in_bytes": 20, "coordinating_in_bytes": 10,
                            "primary_in_bytes": 10, "replica_in_bytes": replica, "all_in_bytes": all_bytes},
                "total": dict(zip(("coordinating_rejections", "primary_rejections", "replica_rejections"), rejections))}},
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
