# Snapshots: SLM status and policies, repositories, snapshots in progress and the newest snapshots, made compact
# for the snapshots page and the advisor. Each part is fetched separately; a part that fails is left out with its
# error (e.g. a missing privilege), all failing fails the sample.

import re
import time
from typing import Any, Dict, List, Optional

# Newest snapshots listed (over all repositories)
RECENT_SNAPSHOTS = 100
# Repository settings shown (the rest can be long or sensitive)
REPO_SETTINGS = ("location", "bucket", "container", "base_path", "client", "url", "region")


def _ms(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def summarize_policies(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """SLM policies by name: schedule, repository, last success / failure (time in ms), whether the last run
    failed, next run, counters."""
    result = []
    for name, p in sorted((raw or {}).items()):
        policy = p.get("policy") or {}
        success, failure = p.get("last_success") or {}, p.get("last_failure") or {}
        success_at, failure_at = _ms(success.get("time")), _ms(failure.get("time"))
        stats = p.get("stats") or {}
        result.append({
            "name": name,
            "snapshot_name": policy.get("name"),
            "schedule": policy.get("schedule"),
            "repository": policy.get("repository"),
            "retention": policy.get("retention") or None,
            "last_success_at": success_at,
            "last_success_snapshot": success.get("snapshot_name"),
            "last_failure_at": failure_at,
            "last_failure_snapshot": failure.get("snapshot_name"),
            "last_failure_details": (failure.get("details") or "")[:2000] or None,
            "failing": failure_at is not None and (success_at is None or failure_at > success_at),
            "next_run_at": _ms(p.get("next_execution_millis")),
            "in_progress": (p.get("in_progress") or {}).get("name"),
            "taken": stats.get("snapshots_taken"),
            "failed": stats.get("snapshots_failed"),
            "deleted": stats.get("snapshots_deleted"),
            "deletion_failures": stats.get("snapshot_deletion_failures"),
        })
    return result


def summarize_repositories(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"name": name, "type": r.get("type"),
             "settings": {k: v for k, v in (r.get("settings") or {}).items() if k in REPO_SETTINGS}}
            for name, r in sorted((raw or {}).items())]


def summarize_running(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    result = []
    for s in (raw or {}).get("snapshots") or []:
        shards, stats = s.get("shards_stats") or {}, s.get("stats") or {}
        total, done = (stats.get("total") or {}).get("size_in_bytes"), (stats.get("processed") or {}).get("size_in_bytes")
        result.append({
            "snapshot": s.get("snapshot"), "repository": s.get("repository"), "state": s.get("state"),
            "started_at": _ms(stats.get("start_time_in_millis")),
            "shards_done": shards.get("done"), "shards_failed": shards.get("failed"), "shards_total": shards.get("total"),
            "bytes_total": total, "bytes_done": done,
            "percent": round(done / total * 100, 1) if total and done is not None else None,
        })
    return result


def summarize_recent(raw: Dict[str, Any]) -> Dict[str, Any]:
    snaps = []
    for s in (raw or {}).get("snapshots") or []:
        shards = s.get("shards") or {}
        snaps.append({
            "snapshot": s.get("snapshot"), "repository": s.get("repository"), "state": s.get("state"),
            "started_at": _ms(s.get("start_time_in_millis")), "ended_at": _ms(s.get("end_time_in_millis")),
            "duration_ms": _ms(s.get("duration_in_millis")),
            "shards_total": shards.get("total"), "shards_failed": shards.get("failed"),
            "policy": (s.get("metadata") or {}).get("policy"), "reason": s.get("reason"),
        })
    total = (raw or {}).get("total")
    return {"snapshots": snaps, "total": total if total is not None else len(snaps)}


def error_text(e: Exception) -> str:
    """Error of a failed call; a missing privilege as "missing privilege: read_slm" (the first privilege that
    grants the action) instead of the long security exception."""
    text = str(e) or type(e).__name__
    m = re.search(r"is unauthorized.*granted by the cluster privileges \[([^,\]]+)", text)
    return f"missing privilege: {m.group(1)}" if m else text


def summarize(parts: Dict[str, Any]) -> Dict[str, Any]:
    """`parts`: slm_status, policies, repositories, running, recent (an Exception when that call failed)."""
    errors = {k: error_text(v) for k, v in parts.items() if isinstance(v, Exception)}
    if len(errors) == len(parts):
        texts = list(dict.fromkeys(errors.values()))
        raise RuntimeError(texts[0] if len(texts) == 1 else "; ".join(f"{k}: {v}" for k, v in errors.items()))
    ok = {k: None if isinstance(v, Exception) else v for k, v in parts.items()}
    recent = summarize_recent(ok["recent"]) if ok["recent"] is not None else None
    return {
        "slm_mode": (ok["slm_status"] or {}).get("operation_mode") if ok["slm_status"] is not None else None,
        "policies": summarize_policies(ok["policies"]) if ok["policies"] is not None else None,
        "repositories": summarize_repositories(ok["repositories"]) if ok["repositories"] is not None else None,
        "running": summarize_running(ok["running"]) if ok["running"] is not None else None,
        "recent": recent["snapshots"] if recent else None,
        "recent_total": recent["total"] if recent else None,
        "errors": errors,
        "now": round(time.time() * 1000),
    }
