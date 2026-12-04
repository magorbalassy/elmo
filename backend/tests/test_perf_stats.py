# perf_stats.py: rates, latencies, hit ratios, thread pools / breakers, history (no Elasticsearch needed)
import math
import time

from perf_stats import PerfHistory, primary_counters, primary_metrics, summarize_perf


def node(ts, idx=0, idx_ms=0, q=0, q_ms=0, qc=(0, 0), wr_rej=0, tripped=0, rx=0, read_kb=0):
    return {
        "name": "n1", "timestamp": ts,
        "indices": {
            "indexing": {"index_total": idx, "index_time_in_millis": idx_ms},
            "search": {"query_total": q, "query_time_in_millis": q_ms, "fetch_total": 0, "fetch_time_in_millis": 0,
                       "scroll_current": 2, "open_contexts": 3},
            "query_cache": {"hit_count": qc[0], "miss_count": qc[1], "evictions": 0},
            "merges": {"current": 1, "total_time_in_millis": 0, "total_throttled_time_in_millis": 0},
        },
        "thread_pool": {"write": {"active": 4, "queue": 7, "rejected": wr_rej}, "search": {"active": 1, "queue": 0, "rejected": 0}},
        "jvm": {"mem": {"heap_used_in_bytes": 50, "heap_max_in_bytes": 200}},
        "breakers": {"parent": {"estimated_size_in_bytes": 30, "limit_size_in_bytes": 100, "tripped": tripped},
                     "fielddata": {"estimated_size_in_bytes": 0, "limit_size_in_bytes": -1, "tripped": 0}},
        "fs": {"io_stats": {"total": {"read_operations": 0, "write_operations": 0, "read_kilobytes": read_kb, "write_kilobytes": 0}}},
        "transport": {"rx_size_in_bytes": rx, "tx_size_in_bytes": 0},
        "http": {"current_open": 9},
    }


def samples():
    s1 = summarize_perf({"nodes": {"a": node(10_000)}}, None)
    s2 = summarize_perf({"nodes": {"a": node(20_000, idx=1000, idx_ms=500, q=50, q_ms=1000, qc=(30, 10),
                                             wr_rej=20, tripped=1, rx=10 * 1024 * 1024, read_kb=20 * 1024)}},
                        s1["counters"])
    return s1, s2


def test_current_values_without_previous_sample():
    m = samples()[0]["nodes"]["a"]["metrics"]
    assert (m["heap_percent"], m["http_open"], m["scroll_current"], m["open_contexts"], m["merges_current"]) == (25.0, 9, 2, 3, 1)
    assert (m["tp.write.active"], m["tp.write.queue"], m["br.parent.percent"]) == (4, 7, 30.0)
    assert m["br.fielddata.percent"] is None  # no limit (-1)
    assert m["index_rate"] is None and m["query_latency_ms"] is None


def test_rates_latencies_ratios():
    m = samples()[1]["nodes"]["a"]["metrics"]
    assert m["index_rate"] == 100.0 and m["index_latency_ms"] == 0.5
    assert m["query_rate"] == 5.0 and m["query_latency_ms"] == 20.0
    assert m["fetch_latency_ms"] is None           # no fetches in the interval
    assert m["query_cache_hit_ratio"] == 75.0
    assert m["tp.write.rejected_rate"] == 2.0 and m["tp.search.rejected_rate"] == 0.0
    assert m["br.parent.tripped_rate"] == 0.1
    assert m["transport_rx_mb_s"] == 1.0 and m["disk_read_mb_s"] == 2.0


def test_counter_reset_gives_no_rate():
    _, s2 = samples()
    s3 = summarize_perf({"nodes": {"a": node(30_000, idx=5)}}, s2["counters"])
    assert s3["nodes"]["a"]["metrics"]["index_rate"] is None


def test_history_series_and_since():
    s1, s2 = samples()
    h = PerfHistory()
    now = time.time()
    h.add(now - 20, s1["nodes"])
    h.add(now - 10, s2["nodes"])
    r = h.series(["index_rate", "tp.write.queue", "unknown"])
    assert r["timestamps"] == [now - 20, now - 10] and r["nodes"] == {"a": "n1"}
    assert r["series"]["index_rate"] == {"a": [None, 100.0]}
    assert r["series"]["tp.write.queue"] == {"a": [7, 7]}
    assert r["series"]["unknown"] == {}
    assert h.series(["index_rate"], since=now - 15)["series"]["index_rate"] == {"a": [100.0]}
    other = h.series(["index_rate"], node="b")  # node drawer: one node only
    assert other["nodes"] == {} and other["series"]["index_rate"] == {}
    assert h.series(["index_rate"], node="a")["series"]["index_rate"] == {"a": [None, 100.0]}


def test_history_new_metrics_and_pruning():
    s1, s2 = samples()
    h = PerfHistory(max_age=60)
    now = time.time()
    h.add(now - 120, s1["nodes"])                  # older than max_age: pruned
    extra = {"a": {"name": "n1", "metrics": {**s2["nodes"]["a"]["metrics"], "tp.new_pool.queue": 3}}}
    h.add(now, extra)
    assert len(h) == 1
    assert h.series(["tp.new_pool.queue"])["series"]["tp.new_pool.queue"] == {"a": [3]}
    assert not math.isnan(h._samples[0][1]["a"][h._index["tp.new_pool.queue"]])


def test_primary_index_rate():
    def stats(total):
        return {"_all": {"primaries": {"indexing": {"index_total": total}}}}
    first = primary_counters(stats(1000), 100.0)
    assert primary_metrics(first, None) == {"primary_index_rate": None}  # first sample
    second = primary_counters(stats(1500), 110.0)
    assert primary_metrics(second, first) == {"primary_index_rate": 50.0}
    deleted = primary_counters(stats(200), 120.0)  # an index was deleted: counter went down
    assert primary_metrics(deleted, second) == {"primary_index_rate": None}
    assert primary_metrics(primary_counters({}, 130.0), deleted) == {"primary_index_rate": None}
