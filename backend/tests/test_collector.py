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
         "unassigned.reason": "NODE_LEFT"},
        {"index": "b", "shard": "0", "prirep": "r", "state": "RELOCATING", "docs": "5", "store": "900", "node": "n1"},
    ])
    assert s["states"] == {"STARTED": 1, "UNASSIGNED": 1, "RELOCATING": 1}
    assert s["per_node"] == {"n1": {"STARTED": 1, "RELOCATING": 1}}
    assert len(s["not_started"]) == 2
    n1 = collector.node_shards(s, "n1")
    assert [x["index"] for x in n1["shards"]] == ["b", "a"]  # largest first
    assert (n1["total"], n1["primaries"], n1["docs"], n1["store"]) == (2, 1, 15, 1000)
    assert collector.node_shards(s, "nope")["shards"] == []


def test_hot_threads_on_demand_shared_and_throttled():
    async def run():
        fake, col = make({})
        a, b = await asyncio.gather(col.hot_threads("id1", 3), col.hot_threads("id1", 3))
        assert a is b and fake.calls == 1 and a.data.startswith("hot threads of id1")
        assert (await col.hot_threads("id1", 3)) is a           # within FORCE_MIN_AGE: same capture
        await col.hot_threads("id2", 3)
        assert fake.calls == 2                                   # other node: new capture
        col._hot_threads[("id1", 3)].monotonic -= collector.FORCE_MIN_AGE
        assert (await col.hot_threads("id1", 3)) is not a and fake.calls == 3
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
