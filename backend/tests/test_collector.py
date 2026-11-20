# collector.py: shared samples, cache by interval, errors, shards / tasks summaries (fake cluster, no Elasticsearch)
import asyncio

import collector


class FakeCluster:
    cluster_name = "fake"
    url = "http://fake"

    def __init__(self):
        self.calls = 0
        self.fail = False

    async def get_hot_threads(self, node_id, threads=3, interval="500ms", timeout=None):
        self.calls += 1
        await asyncio.sleep(0.05)
        return f"hot threads of {node_id} ({threads}) #{self.calls}"

    async def health(self, timeout=None):
        self.calls += 1
        await asyncio.sleep(0.05)
        if self.fail:
            raise ConnectionError("down")
        return {"status": "green", "n": self.calls}


def make(intervals):
    fake = FakeCluster()
    return fake, collector.ClusterCollector(fake, lambda: intervals)


def age(col, data_type, seconds):
    col._samples[data_type].monotonic -= seconds


def test_concurrent_requests_share_one_fetch():
    async def run():
        fake, col = make({"health": 30})
        results = await asyncio.gather(*(col.get("health") for _ in range(5)))
        assert fake.calls == 1 and all(r is results[0] for r in results)
        assert await col.get("health") is results[0]  # fresh: from cache
        assert fake.calls == 1
    asyncio.run(run())


def test_refresh_and_interval():
    async def run():
        fake, col = make({"health": 30})
        await col.get("health")
        await col.get("health", force=True)
        assert fake.calls == 1                     # forced within 5s: still cached
        age(col, "health", 6)
        assert (await col.get("health", force=True)).data["n"] == 2
        age(col, "health", 28)
        await col.get("health")
        assert fake.calls == 3                     # older than 90% of the interval
    asyncio.run(run())


def test_errors_are_cached_and_interval_is_read_per_request():
    async def run():
        intervals = {"health": 30}
        fake, col = make(intervals)
        fake.fail = True
        err = await col.get("health")
        assert err.error == "down" and err.data is None
        await col.get("health")
        assert fake.calls == 1                     # error cached within the interval
        intervals["health"] = 1
        age(col, "health", 1)
        await col.get("health")
        assert fake.calls == 2
    asyncio.run(run())


def test_interval_zero_means_manual_only():
    async def run():
        fake, col = make({"health": 0})
        await col.get("health")
        age(col, "health", 10_000)
        await col.get("health")
        assert fake.calls == 1
        await col.get("health", force=True)
        assert fake.calls == 2
    asyncio.run(run())


def test_cancelled_request_does_not_cancel_shared_fetch():
    async def run():
        fake, col = make({"health": 30})
        t1 = asyncio.create_task(col.get("health"))
        t2 = asyncio.create_task(col.get("health"))
        await asyncio.sleep(0.01)
        t1.cancel()
        r2 = await t2
        assert r2.error is None and r2.data["status"] == "green"
    asyncio.run(run())


def test_summarize_shards():
    s = collector.summarize_shards([
        {"index": "a", "shard": "0", "prirep": "p", "state": "STARTED", "docs": "10", "store": "100", "node": "n1"},
        {"index": "a", "shard": "0", "prirep": "r", "state": "UNASSIGNED", "docs": None, "store": None, "node": None,
         "unassigned.reason": "NODE_LEFT", "unassigned.for": "5000ms", "unassigned.details": "x" * 3000},
        {"index": "c", "shard": "1", "prirep": "p", "state": "UNASSIGNED", "node": None,
         "unassigned.reason": "ALLOCATION_FAILED", "unassigned.for": "10"},
        {"index": "b", "shard": "0", "prirep": "r", "state": "RELOCATING", "docs": "5", "store": "900",
         "node": "n1 -> 10.0.0.2 Xyz123 n2"},
    ], [{"index": "b", "shard": "0", "time": "2000", "type": "peer", "stage": "index", "source_node": "n1",
         "target_node": "n2", "files_percent": "50.0%", "bytes_percent": "25.5%", "bytes_total": "400",
         "bytes_recovered": "100", "translog_ops_percent": "-1.0%"}])
    assert s["states"] == {"STARTED": 1, "UNASSIGNED": 2, "RELOCATING": 1}
    assert s["per_node"] == {"n1": {"STARTED": 1, "RELOCATING": 1}}
    assert s["unassigned_primaries"] == 1 and s["primaries"] == 2
    assert s["unassigned_reasons"] == {"NODE_LEFT": 1, "ALLOCATION_FAILED": 1}
    # unassigned primary first, then replica, then relocating
    assert [(p["index"], p["state"]) for p in s["problems"]] == [("c", "UNASSIGNED"), ("a", "UNASSIGNED"), ("b", "RELOCATING")]
    assert s["problems_total"] == 3
    a_r = s["problems"][1]
    assert a_r["unassigned_for"] == 5000 and len(a_r["unassigned_details"]) == collector.MAX_DESCRIPTION
    reloc = s["problems"][2]
    assert (reloc["node"], reloc["relocating_to"]) == ("n1", "n2")
    rec = s["recoveries"][0]
    assert (rec["bytes_percent"], rec["bytes_per_sec"], rec["time_ms"]) == (25.5, 50, 2000)

    n1 = collector.node_shards(s, "n1")
    assert [x["index"] for x in n1["shards"]] == ["b", "a"]  # largest first
    assert (n1["total"], n1["primaries"], n1["docs"], n1["store"]) == (2, 1, 15, 1000)
    assert collector.node_shards(s, "nope")["shards"] == []

    lst = collector.shard_list(s, 2)
    assert lst["matching"] == 4 and [x["store"] for x in lst["shards"]] == [900, 100]
    assert collector.shard_list(s, 10, state="UNASSIGNED")["matching"] == 2
    assert collector.shard_list(s, 10, node="n2")["matching"] == 1    # relocation target
    assert collector.shard_list(s, 10, search="C")["shards"][0]["index"] == "c"
    assert lst["nodes"] == ["n1"]


def test_summarize_explain_groups_nodes():
    no_tier = {"decider": "data_tier", "decision": "NO", "explanation": "wrong tier"}
    yes = {"decider": "max_retry", "decision": "YES", "explanation": "ok"}
    raw = {"index": "a", "shard": 0, "primary": False, "current_state": "unassigned", "can_allocate": "no",
           "node_allocation_decisions": [
               {"node_name": "w1", "node_decision": "no", "deciders": [no_tier, yes]},
               {"node_name": "h1", "node_decision": "no", "deciders": [
                   {"decider": "same_shard", "decision": "NO", "explanation": "copy here"}]},
               {"node_name": "w2", "node_decision": "no", "deciders": [no_tier]},
               {"node_name": "w3", "node_decision": "no", "deciders": [{**no_tier, "explanation": "other"}]},
           ]}
    e = collector.summarize_explain(raw)
    assert [g["nodes"] for g in e["node_groups"]] == [["w1", "w2", "w3"], ["h1"]]
    # YES deciders left out, distinct explanations with their nodes
    assert e["node_groups"][0]["reasons"] == [{"decider": "data_tier", "decision": "NO", "explanations": [
        {"text": "wrong tier", "nodes": ["w1", "w2"]}, {"text": "other", "nodes": ["w3"]}]}]
    assert e["can_allocate"] == "no" and e["raw"] is raw


def test_auto_interval_by_shard_count():
    from poll_store import auto_interval
    assert [auto_interval(n) for n in (None, 0, 1999, 2000, 10000, 10001)] == [30, 30, 30, 60, 60, 120]

    async def run():
        fake, col = make({"health": 30, "shards": None})
        assert col.interval("shards") == 30 and col.is_auto("shards")   # unknown count: shortest
        await col.get("health")
        assert col.shard_count == 0                                       # fake health has no shard counts
        col.shard_count = 5000
        assert col.interval("shards") == 60 and col.interval("health") == 30
    asyncio.run(run())


def test_background_polling_and_read():
    async def run():
        polled = {"health": True}
        fake = FakeCluster()
        col = collector.ClusterCollector(fake, lambda: {"health": 30, "tasks": 30}, lambda t: polled.get(t, False))
        col._fetchers = {"health": col._fetchers["health"], "tasks": col._fetchers["health"]}
        col.start()
        await asyncio.sleep(0.15)
        assert fake.calls == 1 and col._samples["health"].duration is not None   # polled at once, tasks off
        assert (await col.read("health")) is col._samples["health"] and fake.calls == 1  # cache only
        assert 2 <= col.next_in("health") <= 31 and col.next_in("tasks") == collector.OFF_READ_INTERVAL
        off = await col.read("tasks")
        assert off.error and off.data is None and fake.calls == 1                 # off and nothing cached
        await col.read("tasks", force=True)
        assert fake.calls == 2 and (await col.read("tasks")).data                 # manual refresh, then cached
        col._samples["health"].started -= 30
        await asyncio.sleep(collector.POLL_TICK + 0.1)
        assert fake.calls == 3                                                     # due again
        polled["health"] = False
        col._samples["health"].started -= 30
        await asyncio.sleep(collector.POLL_TICK + 0.1)
        assert fake.calls == 3                                                     # turned off: not polled
        status = col.status()
        assert status["health"]["polled"] is False and status["tasks"]["collected_at"]
        col.stop()
    asyncio.run(run())


def test_backoff_after_failures():
    async def run():
        fake, col = make({"health": 10})
        col._fetchers = {"health": col._fetchers["health"]}
        fake.fail = True
        await col.get("health")
        assert col.wait("health") == 20 and col.status()["health"]["failures"] == 1
        for _ in range(5):
            await col._collect("health")
        assert col._failures["health"] == 6 and col.wait("health") == collector.BACKOFF_MAX   # capped
        assert col.status()["health"]["retry_in"] > 0
        fake.fail = False
        await col._collect("health")
        assert col.wait("health") == 10 and col.status()["health"]["retry_in"] is None      # reset on success
        col._intervals = lambda: {"health": 600}
        fake.fail = True
        await col._collect("health")
        assert col.wait("health") == 600                                                      # never shorter
    asyncio.run(run())


def test_on_demand_shared_and_throttled():
    async def run():
        fake, col = make({})
        a, b = await asyncio.gather(col.hot_threads("id1", 3), col.hot_threads("id1", 3))
        assert a is b and fake.calls == 1 and a.data.startswith("hot threads of id1")
        assert (await col.hot_threads("id1", 3)) is a           # within FORCE_MIN_AGE: same capture
        col._on_demand_samples[("hot", "id1", 3)].monotonic -= collector.FORCE_MIN_AGE
        c = await col.hot_threads("id1", 3)
        assert c is not a and fake.calls == 2
        await col.hot_threads("id2", 3)
        assert fake.calls == 3 and list(col._on_demand_samples) == [("hot", "id2", 3)]  # only the last one kept
    asyncio.run(run())


def task(action, ms, parent=None, description=""):
    t = {"action": action, "running_time_in_nanos": ms * 1_000_000, "start_time_in_millis": 1,
         "cancellable": True, "description": description}
    if parent:
        t["parent_task_id"] = parent
    return t


TASKS = {"nodes": {
    "id1": {"name": "node-1", "tasks": {
        "id1:1": task("indices:data/write/bulk", 500, description="requests[100]"),
        "id1:2": task("indices:data/write/bulk[s]", 400, parent="id1:1"),
        "id1:3": task("cluster:monitor/tasks/lists", 1),
        "id1:4": task("indices:data/read/search", 50, parent="gone:9"),   # parent finished: top-level
    }},
    "id2": {"name": "node-2", "tasks": {
        "id2:1": task("indices:data/write/bulk[s][p]", 300, parent="id1:2"),  # grandchild on another node
        "id2:2": task("indices:data/write/bulk", 900, description="x" * 5000),
    }},
}}


def test_summarize_tasks_groups_children_under_their_root():
    s = collector.summarize_tasks(TASKS)
    assert s["total"] == 6 and s["top_level"] == 4
    assert [t["id"] for t in s["tasks"]] == ["id2:2", "id1:1", "id1:4", "id1:3"]  # longest first
    bulk = s["tasks"][1]
    assert bulk["child_count"] == 2 and [c["id"] for c in bulk["children"]] == ["id1:2", "id2:1"]
    assert bulk["children"][1]["node_name"] == "node-2"
    assert s["actions"] == {"indices:data/write/bulk": 2, "indices:data/read/search": 1, "cluster:monitor/tasks/lists": 1}
    assert s["per_node"] == {"node-1": 3, "node-2": 1}
    assert len(s["tasks"][0]["description"]) == collector.MAX_DESCRIPTION + 3  # cut, "..."


def test_task_list_filters_and_limit():
    s = collector.summarize_tasks(TASKS)
    r = collector.task_list(s, 1, include=["indices:data/write/bulk"])
    assert r["matching"] == 2 and [t["id"] for t in r["tasks"]] == ["id2:2"] and r["limit"] == 1
    r = collector.task_list(s, 100, node="node-1")
    assert r["matching"] == 3 and r["top_level"] == 4  # counts always over all top-level tasks
    r = collector.task_list(s, 100, exclude=["indices:data/write/bulk", "cluster:monitor/tasks/lists"])
    assert [t["id"] for t in r["tasks"]] == ["id1:4"]
    r = collector.task_list(s, 100, include=["indices:data/write/bulk"], exclude=["indices:data/write/bulk"])
    assert r["matching"] == 0


def test_persistent_tasks_can_be_hidden():
    tasks = {"nodes": {"n": {"name": "node-1", "tasks": {
        "n:1": task("xpack/ml/job[c]", 9_000_000), "n:2": task("indices:data/read/search", 5)}}}}
    s = collector.summarize_tasks(tasks)
    assert collector.task_list(s, 100)["persistent"] == 1
    r = collector.task_list(s, 100, hide_persistent=True)
    assert [t["action"] for t in r["tasks"]] == ["indices:data/read/search"]


def test_split_hot_threads():
    text = ("::: {node-a}{idA}{e}{host}{10.0.0.1}{10.0.0.1:9300}{cdhm}{9.1.0}\n"
            "   Hot threads at 2026-01-01T00:00:00Z, interval=500ms, busiestThreads=3, ignoreIdleThreads=true:\n\n"
            "::: {node-b}{idB}{e}{host}{10.0.0.2}{10.0.0.2:9300}{cdhm}{9.1.0}\n"
            "   Hot threads at 2026-01-01T00:00:00Z, interval=500ms, busiestThreads=3, ignoreIdleThreads=true:\n\n"
            "   95.1% [cpu=95.1%, other=0.0%] (475ms out of 500ms) cpu usage by thread 'write'\n")
    a, b = collector.split_hot_threads(text)
    assert (a["name"], a["id"], a["busy"]) == ("node-a", "idA", False)
    assert (b["name"], b["id"], b["busy"]) == ("node-b", "idB", True)
    assert b["text"].startswith("::: {node-b}") and "write" in b["text"]
    assert collector.split_hot_threads("") == []
