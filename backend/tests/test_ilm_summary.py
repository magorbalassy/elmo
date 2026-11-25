# ilm_summary.py: problems (ERROR, long in one step, waiting steps), ordering, policies, failed parts
import ilm_summary as ilm

NOW = 1_800_000_000_000
HOUR = 3600_000


def test_summarize():
    explain = {"indices": {
        "ok": {"index": "ok", "policy": "logs", "phase": "warm", "step": "check-allocation", "step_time_millis": NOW - HOUR},
        "slow": {"index": "slow", "policy": "logs", "phase": "warm", "action": "allocate", "step": "check-allocation",
                 "step_time_millis": NOW - 30 * HOUR, "lifecycle_date_millis": NOW - 40 * HOUR,
                 "step_info": {"message": "Waiting for all shard copies to be active"}},
        "rollover": {"index": "rollover", "policy": "logs", "phase": "hot", "step": "check-rollover-ready",
                     "step_time_millis": NOW - 90 * HOUR},
        "done": {"index": "done", "policy": "logs", "phase": "hot", "step": "complete", "step_time_millis": NOW - 90 * HOUR},
        "err": {"index": "err", "policy": "gone", "phase": "hot", "step": "ERROR", "failed_step": "rollover",
                "step_time_millis": NOW - HOUR, "failed_step_retry_count": 3, "is_auto_retryable_error": True,
                "step_info": {"type": "illegal_argument_exception", "reason": "no rollover alias"}},
    }}
    policies = {"logs": {"modified_date": "2026-01-01", "policy": {"phases": {
        "delete": {"min_age": "30d", "actions": {"delete": {}}},
        "hot": {"min_age": "0ms", "actions": {"rollover": {"max_age": "1d"}}}}}},
        "unused": {"policy": {"phases": {}}}}
    d = ilm.summarize(explain, policies, {"operation_mode": "RUNNING"}, NOW)
    assert [i["index"] for i in d["indices"]] == ["err", "slow", "done", "rollover", "ok"]
    assert [i["problem"] for i in d["indices"]][:2] == ["error", "stuck"] and d["indices"][2]["problem"] is None
    err, slow = d["indices"][0], d["indices"][1]
    assert err["reason"] == "no rollover alias" and err["retry_count"] == 3 and err["error_type"] == "illegal_argument_exception"
    assert slow["in_step_ms"] == 30 * HOUR and slow["age_ms"] == 40 * HOUR and slow["reason"].startswith("Waiting")
    assert d["managed"] == 5 and d["errors_count"] == 1 and d["stuck_count"] == 1 and d["operation_mode"] == "RUNNING"
    assert d["phases"] == {"hot": 3, "warm": 2}
    by = {p["name"]: p for p in d["policies"]}
    assert [ph["name"] for ph in by["logs"]["phases"]] == ["hot", "delete"]
    assert by["logs"]["indices"] == 4 and by["logs"]["problems"] == 1
    assert by["gone"]["missing"] and by["gone"]["indices"] == 1 and by["unused"]["indices"] == 0


def test_failed_parts():
    d = ilm.summarize({"indices": {}}, RuntimeError("forbidden"), RuntimeError(""), NOW)
    assert d["operation_mode"] is None and d["errors"] == {"policies": "forbidden", "status": "RuntimeError"}
    assert d["policies"] == [] and d["managed"] == 0
