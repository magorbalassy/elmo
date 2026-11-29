# Jobs: transforms, ML anomaly detection jobs (with their datafeeds) and CCR follower indices, made compact for the
# jobs page and the advisor. Each part is fetched separately; a part that fails is left out with its error (a
# license that does not include the feature hides the part), all failing fails the sample.

import time
from typing import Any, Dict, List, Optional

from snapshot_summary import error_text

# Lists are cut after this many entries (the counts cover all)
MAX_JOBS = 500
# Only the fields summarized below
TRANSFORM_FILTER = ("transforms.id,transforms.state,transforms.reason,transforms.node.name,transforms.health.status,"
                    "transforms.checkpointing.last.checkpoint,transforms.checkpointing.last.timestamp_millis,"
                    "transforms.checkpointing.operations_behind,transforms.checkpointing.changes_last_detected_at")
ML_JOB_FILTER = ("jobs.job_id,jobs.state,jobs.assignment_explanation,jobs.node.name,jobs.data_counts.latest_record_timestamp,"
                 "jobs.data_counts.processed_record_count,jobs.model_size_stats.memory_status")
DATAFEED_FILTER = "datafeeds.datafeed_id,datafeeds.state,datafeeds.assignment_explanation,datafeeds.timing_stats.job_id"
CCR_FILTER = ("follow_stats.indices.index,follow_stats.indices.shards.remote_cluster,follow_stats.indices.shards.leader_index,"
              "follow_stats.indices.shards.leader_global_checkpoint,follow_stats.indices.shards.follower_global_checkpoint,"
              "follow_stats.indices.shards.fatal_exception,follow_stats.indices.shards.read_exceptions")


def _failed_first(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(items, key=lambda x: (not x["failed"], x["id"]))[:MAX_JOBS]


def summarize_transforms(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """State, failure reason, node, last checkpoint and how far behind the source it is."""
    result = []
    for t in (raw or {}).get("transforms") or []:
        cp = t.get("checkpointing") or {}
        last = cp.get("last") or {}
        health = t.get("health") or {}
        state = t.get("state")
        result.append({
            "id": t.get("id"),
            "state": state,
            "failed": state == "failed",
            "reason": t.get("reason") or None,
            "health": health.get("status"),
            "node": (t.get("node") or {}).get("name"),
            "checkpoint": last.get("checkpoint"),
            "checkpoint_at": last.get("timestamp_millis"),
            "operations_behind": cp.get("operations_behind"),
            "changes_last_detected_at": cp.get("changes_last_detected_at"),
        })
    return _failed_first(result)


def summarize_ml(jobs_raw: Dict[str, Any], feeds_raw: Optional[Dict[str, Any]], now_ms: int) -> List[Dict[str, Any]]:
    """Anomaly detection jobs: state, assignment / failure reason, node, latest record time (lag behind now) and
    the datafeed's state."""
    feeds = {}
    for f in (feeds_raw or {}).get("datafeeds") or []:
        job_id = (f.get("timing_stats") or {}).get("job_id") or f.get("job_id")
        if job_id:
            feeds[job_id] = f
    result = []
    for j in (jobs_raw or {}).get("jobs") or []:
        counts = j.get("data_counts") or {}
        latest = counts.get("latest_record_timestamp")
        feed = feeds.get(j.get("job_id"))
        state = j.get("state")
        feed_state = feed.get("state") if feed else None
        result.append({
            "id": j.get("job_id"),
            "state": state,
            "failed": state == "failed",
            "reason": j.get("assignment_explanation") or None,
            "node": (j.get("node") or {}).get("name"),
            "latest_record_at": latest,
            "lag_ms": now_ms - latest if latest and state == "opened" else None,
            "processed_records": counts.get("processed_record_count"),
            "datafeed": feed.get("datafeed_id") if feed else None,
            "datafeed_state": feed_state,
            "datafeed_reason": (feed.get("assignment_explanation") or None) if feed else None,
            "memory_status": (j.get("model_size_stats") or {}).get("memory_status"),
        })
    return _failed_first(result)


def summarize_ccr(stats: Dict[str, Any], info: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Follower indices: leader cluster / index, active or paused, operations behind the leader (summed over the
    shards), the fatal error (failed) and read errors."""
    status = {f.get("follower_index"): f for f in (info or {}).get("follower_indices") or []}
    by_index: Dict[str, Dict[str, Any]] = {}
    for idx in ((stats or {}).get("follow_stats") or {}).get("indices") or []:
        name = idx.get("index")
        shards = idx.get("shards") or []
        fatal = next((s.get("fatal_exception") for s in shards if s.get("fatal_exception")), None)
        behind = [(s.get("leader_global_checkpoint") or 0) - (s.get("follower_global_checkpoint") or 0) for s in shards]
        read_errors = sum(len(s.get("read_exceptions") or []) for s in shards)
        first = shards[0] if shards else {}
        by_index[name] = {
            "id": name,
            "state": (status.get(name) or {}).get("status") or "active",
            "failed": bool(fatal),
            "reason": (fatal or {}).get("reason") if isinstance(fatal, dict) else (str(fatal) if fatal else None),
            "remote_cluster": first.get("remote_cluster"),
            "leader_index": first.get("leader_index"),
            "operations_behind": max(0, sum(behind)) if shards else None,
            "read_errors": read_errors,
        }
    # Paused followers have no stats
    for name, f in status.items():
        if name not in by_index:
            by_index[name] = {
                "id": name, "state": f.get("status"), "failed": False, "reason": None,
                "remote_cluster": f.get("remote_cluster"), "leader_index": f.get("leader_index"),
                "operations_behind": None, "read_errors": 0,
            }
    return _failed_first(list(by_index.values()))


def _license_error(text: str) -> bool:
    return "license is non-compliant" in text


def summarize(parts: Dict[str, Any]) -> Dict[str, Any]:
    """`parts`: transforms, ml_jobs, ml_datafeeds, ccr_stats, ccr_info (an Exception when that call failed).
    A section is None when it could not be read (its error in `errors`, except license errors: `unlicensed`)."""
    texts = {k: error_text(v) for k, v in parts.items() if isinstance(v, Exception)}
    if len(texts) == len(parts):
        unique = list(dict.fromkeys(texts.values()))
        raise RuntimeError(unique[0] if len(unique) == 1 else "; ".join(f"{k}: {v}" for k, v in texts.items()))
    unlicensed = sorted({k.split("_")[0] for k, v in texts.items() if _license_error(v)})
    errors = {k: v for k, v in texts.items() if not _license_error(v)}
    ok = {k: None if isinstance(v, Exception) else v for k, v in parts.items()}
    now_ms = round(time.time() * 1000)
    sections = {
        "transforms": summarize_transforms(ok["transforms"]) if ok["transforms"] is not None else None,
        "ml": summarize_ml(ok["ml_jobs"], ok["ml_datafeeds"], now_ms) if ok["ml_jobs"] is not None else None,
        "ccr": summarize_ccr(ok["ccr_stats"], ok["ccr_info"]) if ok["ccr_stats"] is not None else None,
    }
    return {
        **sections,
        "failed": {k: sum(1 for x in v if x["failed"]) if v is not None else None for k, v in sections.items()},
        "errors": errors,
        "unlicensed": unlicensed,
        "now": now_ms,
    }
