import jobs_summary
import advisor


def test_summarize_transforms_with_failures():
    """One failed and one started->failed; failed ones come first."""
    raw = {
        "transforms": [
            {
                "id": "started_one",
                "state": "started",
                "node": {"name": "n2"},
                "checkpointing": {"operations_behind": 0},
            },
            {
                "id": "t",
                "state": "failed",
                "reason": "boom",
                "node": {"name": "n1"},
                "checkpointing": {
                    "last": {"checkpoint": 5},
                    "operations_behind": 10,
                },
            },
        ]
    }
    result = jobs_summary.summarize_transforms(raw)
    assert len(result) == 2
    # Failed comes first
    assert result[0]["id"] == "t"
    assert result[0]["state"] == "failed"
    assert result[0]["failed"] is True
    assert result[0]["reason"] == "boom"
    assert result[0]["node"] == "n1"
    assert result[0]["checkpoint"] == 5
    assert result[0]["operations_behind"] == 10
    # Started one second
    assert result[1]["id"] == "started_one"
    assert result[1]["state"] == "started"
    assert result[1]["failed"] is False


def test_summarize_ml_with_jobs_and_datafeeds():
    """Job 'a' opened with lag, job 'b' failed with no datafeed; failed comes first."""
    now_ms = 1000000
    jobs_raw = {
        "jobs": [
            {
                "job_id": "a",
                "state": "opened",
                "node": {"name": "na"},
                "data_counts": {"latest_record_timestamp": now_ms - 1000},
                "model_size_stats": {},
            },
            {
                "job_id": "b",
                "state": "failed",
                "assignment_explanation": "crash",
                "node": {"name": "nb"},
                "data_counts": {},
                "model_size_stats": {},
            },
        ]
    }
    feeds_raw = {
        "datafeeds": [
            {
                "datafeed_id": "df-a",
                "state": "started",
                "timing_stats": {"job_id": "a"},
            }
        ]
    }
    result = jobs_summary.summarize_ml(jobs_raw, feeds_raw, now_ms)
    assert len(result) == 2
    # Failed comes first
    assert result[0]["id"] == "b"
    assert result[0]["failed"] is True
    assert result[0]["reason"] == "crash"
    assert result[0]["datafeed"] is None
    # Job 'a' second
    assert result[1]["id"] == "a"
    assert result[1]["state"] == "opened"
    assert result[1]["failed"] is False
    assert result[1]["lag_ms"] == 1000
    assert result[1]["datafeed"] == "df-a"
    assert result[1]["datafeed_state"] == "started"


def test_summarize_ccr_with_stats_and_info():
    """Index 'f1' active with shards, 'f2' failed, 'f3' paused (info only)."""
    stats = {
        "follow_stats": {
            "indices": [
                {
                    "index": "f1",
                    "shards": [
                        {
                            "remote_cluster": "dc1",
                            "leader_index": "l1",
                            "leader_global_checkpoint": 10,
                            "follower_global_checkpoint": 5,
                            "read_exceptions": [{}],
                        },
                        {
                            "remote_cluster": "dc1",
                            "leader_index": "l1",
                            "leader_global_checkpoint": 20,
                            "follower_global_checkpoint": 5,
                            "read_exceptions": [],
                        },
                    ],
                },
                {
                    "index": "f2",
                    "shards": [
                        {
                            "remote_cluster": "dc1",
                            "leader_index": "l2",
                            "leader_global_checkpoint": 10,
                            "follower_global_checkpoint": 5,
                            "fatal_exception": {"reason": "gone"},
                            "read_exceptions": [],
                        }
                    ],
                },
            ]
        }
    }
    info = {
        "follower_indices": [
            {
                "follower_index": "f3",
                "status": "paused",
                "remote_cluster": "dc1",
                "leader_index": "l3",
            }
        ]
    }
    result = jobs_summary.summarize_ccr(stats, info)
    assert len(result) == 3

    # Failed (f2) comes first
    assert result[0]["id"] == "f2"
    assert result[0]["failed"] is True
    assert result[0]["reason"] == "gone"

    # Active (f1) second
    f1 = [r for r in result if r["id"] == "f1"][0]
    assert f1["state"] == "active"
    assert f1["failed"] is False
    assert f1["operations_behind"] == 20  # (10-5) + (20-5) = 20
    assert f1["read_errors"] == 1
    assert f1["remote_cluster"] == "dc1"
    assert f1["leader_index"] == "l1"

    # Paused (f3) last
    f3 = [r for r in result if r["id"] == "f3"][0]
    assert f3["state"] == "paused"
    assert f3["failed"] is False
    assert f3["operations_behind"] is None
    assert f3["read_errors"] == 0


def test_summarize_with_license_errors():
    """CCR unavailable due to license; other parts ok; ccr None, unlicensed has 'ccr', errors empty."""
    parts = {
        "transforms": {"transforms": []},
        "ml_jobs": {"jobs": []},
        "ml_datafeeds": {"datafeeds": []},
        "ccr_stats": Exception("current license is non-compliant for [ccr]"),
        "ccr_info": Exception("current license is non-compliant for [ccr]"),
    }
    result = jobs_summary.summarize(parts)
    assert result["ccr"] is None
    assert "ccr" in result["unlicensed"]
    assert result["errors"] == {}
    assert result["transforms"] == []
    assert result["ml"] == []


def test_summarize_with_permission_errors():
    """ML jobs unavailable due to permission; error captured."""
    parts = {
        "transforms": {"transforms": []},
        "ml_jobs": Exception(
            "action [cluster:monitor/xpack/ml/job/stats/get] is unauthorized for API key "
            "id [x] of user [u], this action is granted by the cluster privileges "
            "[monitor_ml,monitor,manage_ml,manage,all]"
        ),
        "ml_datafeeds": {"datafeeds": []},
        "ccr_stats": {"follow_stats": {"indices": []}},
        "ccr_info": {"follower_indices": []},
    }
    result = jobs_summary.summarize(parts)
    assert result["ml"] is None
    assert "ml_jobs" in result["errors"]
    assert "missing privilege: monitor_ml" in result["errors"]["ml_jobs"]
    assert result["unlicensed"] == []


def test_summarize_all_parts_exception_raises():
    """All parts as exceptions raises RuntimeError."""
    parts = {
        "transforms": Exception("transforms error"),
        "ml_jobs": Exception("ml error"),
        "ml_datafeeds": Exception("feed error"),
        "ccr_stats": Exception("ccr error"),
        "ccr_info": Exception("info error"),
    }
    try:
        jobs_summary.summarize(parts)
        assert False, "Should have raised RuntimeError"
    except RuntimeError as e:
        assert "transforms error" in str(e)


def test_job_checks_jobs_none():
    """jobs None -> 3 checks all status 'unknown'."""
    checks = advisor.job_checks(None, {})
    assert len(checks) == 3
    for check in checks:
        assert check["status"] == "unknown"


def test_job_checks_with_failed_transforms():
    """With failed transform, check status 'fail'."""
    jobs = {
        "transforms": [{"id": "t", "failed": True, "reason": "x"}],
        "ml": [],
        "ccr": None,
        "errors": {"ccr_stats": "missing privilege: monitor"},
        "unlicensed": [],
    }
    errors = {}
    checks = advisor.job_checks(jobs, errors)
    assert len(checks) == 3

    # Failed transforms check
    transforms_check = [c for c in checks if c["id"] == "failed_transforms"][0]
    assert transforms_check["status"] == "fail"
    assert "t: x" in transforms_check["items"]

    # ML jobs check (no failed jobs)
    ml_check = [c for c in checks if c["id"] == "failed_ml_jobs"][0]
    assert ml_check["status"] == "pass"

    # CCR followers check (unavailable)
    ccr_check = [c for c in checks if c["id"] == "failed_followers"][0]
    assert ccr_check["status"] == "unknown"


def test_job_checks_ccr_unlicensed():
    """With unlicensed ccr, failed_followers check is not present."""
    jobs = {
        "transforms": [],
        "ml": [],
        "ccr": None,
        "errors": {},
        "unlicensed": ["ccr"],
    }
    errors = {}
    checks = advisor.job_checks(jobs, errors)
    assert len(checks) == 2

    ids = [c["id"] for c in checks]
    assert "failed_transforms" in ids
    assert "failed_ml_jobs" in ids
    assert "failed_followers" not in ids
