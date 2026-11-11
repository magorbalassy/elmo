# ingest_stats.py: sums over nodes, rates / latency from two samples, busiest nodes, processors (no Elasticsearch)
import ingest_stats as ing


def pipe(count, ms, failed=0, current=0, b_in=0, b_out=0):
    return {"count": count, "time_in_millis": ms, "failed": failed, "current": current,
            "ingested_as_first_pipeline_in_bytes": b_in, "produced_as_first_pipeline_in_bytes": b_out}


def stats(ts, a, b):
    return {"nodes": {
        "n1": {"name": "node-1", "timestamp": ts, "ingest": {"total": pipe(*a), "pipelines": {"logs": pipe(*a), "idle": pipe(0, 0)}}},
        "n2": {"name": "node-2", "timestamp": ts, "ingest": {"total": pipe(*b), "pipelines": {"logs": pipe(*b), "idle": pipe(0, 0)}}},
    }}


def test_summarize_and_rates():
    first = ing.summarize_ingest(stats(1000, (100, 200, 1), (50, 100)), None)
    logs = first["pipelines"][0]
    assert logs["name"] == "logs" and logs["count"] == 150 and logs["nodes"] == 2 and logs["docs_rate"] is None
    assert logs["lifetime_latency_ms"] == 2.0 and first["pipelines"][1]["nodes"] == 0

    # 10 seconds later: node-1 +100 docs in 300 ms (+2 failed), node-2 +10 docs in 10 ms, 5 in flight
    second = ing.summarize_ingest(stats(11000, (200, 500, 3, 5, 1000), (60, 110)), first["counters"])
    logs = second["pipelines"][0]
    assert logs["docs_rate"] == 11.0 and logs["failed_rate"] == 0.2 and logs["current"] == 5
    assert logs["latency_ms"] == round(310 / 110, 2) and logs["bytes_in_rate"] == 100.0
    assert second["total"]["docs_rate"] == 11.0 and second["node_count"] == 2

    busiest = ing.pipeline_nodes(second, "logs")
    assert busiest["nodes_total"] == 2 and busiest["nodes"][0]["name"] == "node-1"
    assert busiest["nodes"][0]["docs_rate"] == 10.0 and busiest["nodes"][0]["latency_ms"] == 3.0
    assert ing.pipeline_nodes(second, "idle")["nodes_total"] == 0

    # node restarted (counters reset): no negative rate for it
    third = ing.summarize_ingest(stats(21000, (5, 5), (70, 120)), second["counters"])
    assert third["pipelines"][0]["docs_rate"] == 1.0

    h = ing.history_entries(second["pipelines"])
    assert h["logs"]["metrics"] == {"docs_rate": 11.0, "latency_ms": logs["latency_ms"], "failed_rate": 0.2}


def test_processors_and_filter():
    def node(n):
        return {"name": n, "ingest": {"pipelines": {"a.b@x": {"processors": [
            {"set:tag1": {"type": "set", "stats": {"count": 10, "time_in_millis": 30, "current": 0, "failed": 0}}},
            {"grok": {"type": "grok", "stats": {"count": 10, "time_in_millis": 70, "current": 1, "failed": 2}}},
        ]}}}}
    rows = ing.summarize_processors({"nodes": {"1": node("x"), "2": node("y")}}, "a.b@x")
    assert [r["name"] for r in rows] == ["set:tag1", "grok"] and rows[0]["type"] == "set"
    assert rows[1]["count"] == 20 and rows[1]["failed"] == 4 and rows[1]["avg_ms"] == 7.0 and rows[1]["time_percent"] == 70.0
    assert ing.pipeline_filter("a.b@x")[1] == "nodes.*.ingest.pipelines.a\\.b@x.processors"
