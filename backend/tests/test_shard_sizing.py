from advisor import GB, node_shard_check, index_shard_checks


# Test node_shard_check
def test_node_shard_check_fail_at_850():
    """850 shards on node 'a' at limit 1000 (85%) should fail (NODE_SHARDS_WARN=80%)."""
    limit_per_node = 1000
    shards = {
        "per_node": {
            "a": {"STARTED": 850},
            "b": {"STARTED": 100, "INITIALIZING": 5}
        }
    }
    data_nodes = [{"name": "a"}, {"name": "b"}]
    errors = {}

    result = node_shard_check(data_nodes, shards, limit_per_node, errors)
    assert result["status"] == "fail"
    assert result["nodes"] == ["a"]
    assert len(result["items"]) == 1
    assert result["items"][0] == "a: 850 shards"


def test_node_shard_check_pass_at_800():
    """800 shards on node 'a' at limit 1000 (80%) should pass (not > 80%)."""
    limit_per_node = 1000
    shards = {
        "per_node": {
            "a": {"STARTED": 800},
            "b": {"STARTED": 100}
        }
    }
    data_nodes = [{"name": "a"}, {"name": "b"}]
    errors = {}

    result = node_shard_check(data_nodes, shards, limit_per_node, errors)
    assert result["status"] == "pass"
    assert result["nodes"] == []
    assert result["items"] == []


def test_node_shard_check_unknown_no_shards():
    """When shards is None, status should be 'unknown'."""
    data_nodes = [{"name": "a"}, {"name": "b"}]
    errors = {}

    result = node_shard_check(data_nodes, None, 1000, errors)
    assert result["status"] == "unknown"


# Test index_shard_checks
def test_index_shard_checks_small_primaries_fail():
    """Index with 3 primaries of 3 GB each (1 GB per primary) should fail small_primaries."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "small", "pri": 3, "pri_store": 3 * GB, "docs": 10, "created": 0}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    small_check = [c for c in result if c["id"] == "small_primaries"][0]

    assert small_check["status"] == "fail"
    assert len(small_check["items"]) == 1
    assert small_check["items"][0].startswith("small: 3 primaries")


def test_index_shard_checks_big_not_in_small():
    """Index with 2 primaries of 12 GB total (6 GB per primary) should not be flagged as small."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "big", "pri": 2, "pri_store": 12 * GB, "docs": 100, "created": 0}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    small_check = [c for c in result if c["id"] == "small_primaries"][0]

    assert small_check["status"] == "pass"
    assert len(small_check["items"]) == 0


def test_index_shard_checks_single_primary_not_small():
    """Index with 1 primary should not be flagged as small."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "one", "pri": 1, "pri_store": 1 * GB, "docs": 10, "created": 0}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    small_check = [c for c in result if c["id"] == "small_primaries"][0]

    assert small_check["status"] == "pass"
    assert len(small_check["items"]) == 0


def test_index_shard_checks_system_excluded():
    """System indices should be excluded from both checks."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": ".sys", "pri": 3, "pri_store": 1 * GB, "docs": 0, "created": 0, "system": True}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    small_check = [c for c in result if c["id"] == "small_primaries"][0]
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert small_check["status"] == "pass"
    assert len(small_check["items"]) == 0
    assert empty_check["status"] == "pass"
    assert len(empty_check["items"]) == 0


def test_index_shard_checks_closed_excluded():
    """Closed indices (pri_store=None, docs=None) should be excluded from both checks."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "closed", "pri": 3, "pri_store": None, "docs": None, "created": 0}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    small_check = [c for c in result if c["id"] == "small_primaries"][0]
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert small_check["status"] == "pass"
    assert len(small_check["items"]) == 0
    assert empty_check["status"] == "pass"
    assert len(empty_check["items"]) == 0


def test_index_shard_checks_old_empty_flagged():
    """Empty index created 30 days ago should be flagged (cutoff is 30 - 7 = 23 days)."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "old-empty", "pri": 1, "pri_store": 0, "docs": 0, "created": 0}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert empty_check["status"] == "fail"
    assert len(empty_check["items"]) == 1
    assert "old-empty" in empty_check["items"][0]


def test_index_shard_checks_new_empty_not_flagged():
    """Empty index created 29 days ago (1 day old) should not be flagged (cutoff is 23 days ago)."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "new-empty", "pri": 1, "pri_store": 0, "docs": 0, "created": now_ms - 86_400_000}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert empty_check["status"] == "pass"
    assert len(empty_check["items"]) == 0


def test_index_shard_checks_write_empty_not_flagged():
    """Empty write index should not be flagged even if old."""
    now_ms = 30 * 86_400_000
    indices = {
        "indices": [
            {"index": "write-empty", "pri": 1, "pri_store": 0, "docs": 0, "created": 0, "is_write": True}
        ]
    }
    errors = {}

    result = index_shard_checks(indices, errors, now_ms)
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert empty_check["status"] == "pass"
    assert len(empty_check["items"]) == 0


def test_index_shard_checks_none_unknown():
    """When indices is None, both checks should return 'unknown' status."""
    now_ms = 30 * 86_400_000
    errors = {}

    result = index_shard_checks(None, errors, now_ms)

    assert len(result) == 2
    small_check = [c for c in result if c["id"] == "small_primaries"][0]
    empty_check = [c for c in result if c["id"] == "empty_indices"][0]

    assert small_check["status"] == "unknown"
    assert empty_check["status"] == "unknown"
