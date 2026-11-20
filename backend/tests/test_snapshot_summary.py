# snapshot_summary.py: SLM policies, repositories, running and recent snapshots, failing parts (no Elasticsearch)
import pytest

import snapshot_summary as ss


def test_summarize():
    parts = {
        "slm_status": {"operation_mode": "RUNNING"},
        "policies": {"nightly": {
            "policy": {"name": "<nightly-{now/d}>", "schedule": "0 30 1 * * ?", "repository": "s3", "retention": {}},
            "last_success": {"snapshot_name": "nightly-1", "time": 1000},
            "last_failure": {"snapshot_name": "nightly-2", "time": 2000, "details": "boom"},
            "next_execution_millis": 3000, "stats": {"snapshots_taken": 5, "snapshots_failed": 1}}},
        "repositories": {"s3": {"type": "s3", "settings": {"bucket": "b", "base_path": "es", "secret": "x"}}},
        "running": {"snapshots": [{"snapshot": "s", "repository": "s3", "state": "STARTED",
                                   "shards_stats": {"done": 2, "failed": 0, "total": 4},
                                   "stats": {"start_time_in_millis": 10, "total": {"size_in_bytes": 200},
                                             "processed": {"size_in_bytes": 50}}}]},
        "recent": {"total": 7, "snapshots": [{"snapshot": "nightly-1", "repository": "s3", "state": "SUCCESS",
                                              "start_time_in_millis": 900, "end_time_in_millis": 1000,
                                              "duration_in_millis": 100, "shards": {"total": 3, "failed": 0},
                                              "metadata": {"policy": "nightly"}}]},
    }
    d = ss.summarize(parts)
    p = d["policies"][0]
    assert p["failing"] and p["last_failure_details"] == "boom" and p["next_run_at"] == 3000 and p["taken"] == 5
    assert p["retention"] is None
    assert d["repositories"] == [{"name": "s3", "type": "s3", "settings": {"bucket": "b", "base_path": "es"}}]
    assert d["running"][0]["percent"] == 25.0 and d["running"][0]["shards_total"] == 4
    assert d["recent"][0]["policy"] == "nightly" and d["recent_total"] == 7 and d["slm_mode"] == "RUNNING"
    assert d["errors"] == {}


def test_failing_parts():
    parts = {k: RuntimeError("security_exception") for k in ("slm_status", "policies", "repositories", "running")}
    d = ss.summarize({**parts, "recent": {"snapshots": []}})
    assert d["policies"] is None and d["recent"] == [] and d["recent_total"] == 0
    assert d["errors"]["policies"] == "security_exception"
    with pytest.raises(RuntimeError):
        ss.summarize({**parts, "recent": RuntimeError("down")})
    denied = RuntimeError("AuthorizationException(403, 'security_exception', 'action [cluster:admin/slm/get] is "
                          "unauthorized for API key id [x] of user [elastic], this action is granted by the cluster "
                          "privileges [read_slm,manage_slm,manage,all]')")
    assert ss.error_text(denied) == "missing privilege: read_slm"
