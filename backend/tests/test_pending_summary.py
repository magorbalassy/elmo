import pending_summary as ps


def test_task_kind():
    """Extract the kind from a task source."""
    assert ps.task_kind("create-index [foo], cause [api]") == "create-index"
    assert ps.task_kind("shard-started StartedShardEntry{...}") == "shard-started"
    assert ps.task_kind("cluster_reroute(reroute after starting shards)") == "cluster_reroute"
    assert ps.task_kind("") == "(unknown)"
    assert ps.task_kind(None) == "(unknown)"


def test_summarize_pending_with_tasks():
    """Summarize pending tasks with counts, priorities, and kinds."""
    raw = {
        "tasks": [
            {"insert_order": 1, "priority": "high", "source": "create-index", "executing": False, "time_in_queue_millis": 100},
            {"insert_order": 2, "priority": "URGENT", "source": "shard-started X", "executing": True, "time_in_queue_millis": 200},
            {"insert_order": 3, "priority": "normal", "source": "create-index Y", "executing": False, "time_in_queue_millis": 50},
        ]
    }
    result = ps.summarize_pending(raw)

    assert result["total"] == 3
    assert result["executing"] == 1
    assert result["oldest_ms"] == 200
    assert result["limit"] == ps.MAX_TASKS

    # Check tasks are sorted by time_in_queue_ms descending
    assert result["tasks"][0]["time_in_queue_ms"] == 200
    assert result["tasks"][1]["time_in_queue_ms"] == 100
    assert result["tasks"][2]["time_in_queue_ms"] == 50

    # Check priorities (all 6 keys in order, uppercased)
    priorities = result["priorities"]
    assert list(priorities.keys()) == list(ps.PRIORITIES)
    assert priorities["URGENT"] == 1
    assert priorities["HIGH"] == 1
    assert priorities["NORMAL"] == 1
    assert priorities["IMMEDIATE"] == 0
    assert priorities["LOW"] == 0
    assert priorities["LANGUID"] == 0

    # Check kinds sorted by count desc, then by kind name
    kinds = result["kinds"]
    assert len(kinds) == 2
    assert kinds[0]["kind"] == "create-index"
    assert kinds[0]["count"] == 2
    assert kinds[0]["oldest_ms"] == 100
    assert kinds[1]["kind"] == "shard-started"
    assert kinds[1]["count"] == 1
    assert kinds[1]["oldest_ms"] == 200


def test_summarize_pending_empty():
    """Summarize empty pending tasks."""
    result = ps.summarize_pending({})

    assert result["total"] == 0
    assert result["executing"] == 0
    assert result["oldest_ms"] is None
    assert result["tasks"] == []
    assert all(count == 0 for count in result["priorities"].values())
    assert result["kinds"] == []


def test_summarize_pending_source_truncation():
    """Sources longer than MAX_SOURCE are truncated."""
    long_source = "x" * (ps.MAX_SOURCE + 100)
    raw = {
        "tasks": [
            {"insert_order": 1, "priority": "high", "source": long_source, "executing": False, "time_in_queue_millis": 100},
        ]
    }
    result = ps.summarize_pending(raw)

    source = result["tasks"][0]["source"]
    assert len(source) == ps.MAX_SOURCE + 3  # +3 for "..."
    assert source.endswith("...")
    assert source == "x" * ps.MAX_SOURCE + "..."


def test_summarize_pending_max_tasks_limit(monkeypatch):
    """When tasks exceed MAX_TASKS, only the longest waiting are included."""
    monkeypatch.setattr(ps, "MAX_TASKS", 2)

    raw = {
        "tasks": [
            {"insert_order": 1, "priority": "high", "source": "task-1", "executing": False, "time_in_queue_millis": 50},
            {"insert_order": 2, "priority": "high", "source": "task-2", "executing": False, "time_in_queue_millis": 100},
            {"insert_order": 3, "priority": "high", "source": "task-3", "executing": False, "time_in_queue_millis": 30},
        ]
    }
    result = ps.summarize_pending(raw)

    assert result["total"] == 3  # Total count is full count
    assert len(result["tasks"]) == 2  # But tasks list is limited
    assert result["limit"] == 2
    assert result["tasks"][0]["source"] == "task-2"  # Longest wait first
    assert result["tasks"][1]["source"] == "task-1"
