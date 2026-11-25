# ILM: the ILM-managed indices (explain), the policies and the ILM operation mode, made compact for the ILM page,
# the advisor and Ask AI. Collected with the advisor sample. Problems: an index in the ERROR step, or in the same
# step longer than STUCK_HOURS (except the steps that wait by design).

from typing import Any, Dict, List, Optional

STUCK_HOURS = 24
# Steps that wait by design: the rollover conditions (hot) and the next phase's min_age (phase complete)
WAITING_STEPS = ("check-rollover-ready", "complete")
PHASE_ORDER = ("new", "hot", "warm", "cold", "frozen", "delete")

EXPLAIN_FIELDS = ("index", "policy", "phase", "action", "step", "failed_step", "step_time_millis", "phase_time_millis",
                  "lifecycle_date_millis", "is_auto_retryable_error", "failed_step_retry_count",
                  "step_info.type", "step_info.reason", "step_info.message")
EXPLAIN_FILTER = ",".join(f"indices.*.{f}" for f in EXPLAIN_FIELDS)
POLICY_FILTER = "*.policy.phases.*.min_age,*.policy.phases.*.actions,*.modified_date"


def _ms(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _phase_key(name: str) -> int:
    return PHASE_ORDER.index(name) if name in PHASE_ORDER else len(PHASE_ORDER)


def summarize_index(raw: Dict[str, Any], now_ms: int) -> Dict[str, Any]:
    """One index: policy, phase / action / step, since when, its lifecycle age, the error and the problem
    ("error", "stuck" or None)."""
    info = raw.get("step_info") or {}
    step, step_since = raw.get("step"), _ms(raw.get("step_time_millis"))
    lifecycle = _ms(raw.get("lifecycle_date_millis"))
    in_step = now_ms - step_since if step_since else None
    if step == "ERROR":
        problem = "error"
    elif in_step is not None and in_step >= STUCK_HOURS * 3600_000 and step not in WAITING_STEPS:
        problem = "stuck"
    else:
        problem = None
    return {
        "index": raw.get("index"),
        "policy": raw.get("policy"),
        "phase": raw.get("phase"),
        "action": raw.get("action"),
        "step": step,
        "failed_step": raw.get("failed_step"),
        "step_since": step_since,
        "in_step_ms": in_step,
        "phase_since": _ms(raw.get("phase_time_millis")),
        "age_ms": now_ms - lifecycle if lifecycle else None,
        "error_type": info.get("type"),
        "reason": info.get("reason") or info.get("message"),
        "retry_count": raw.get("failed_step_retry_count"),
        "auto_retry": raw.get("is_auto_retryable_error"),
        "problem": problem,
    }


def summarize_policies(raw: Optional[Dict[str, Any]], indices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Policies by name: phases in lifecycle order (min_age, actions), indices using it and how many have a
    problem. Policies used by indices but not defined (deleted) are listed as missing."""
    used: Dict[str, List[int]] = {}
    for i in indices:
        counts = used.setdefault(i["policy"] or "-", [0, 0])
        counts[0] += 1
        counts[1] += bool(i["problem"])
    result = []
    for name in sorted(set(raw or {}) | set(used)):
        p = (raw or {}).get(name)
        phases = ((p or {}).get("policy") or {}).get("phases") or {}
        result.append({
            "name": name,
            "missing": p is None and raw is not None,
            "phases": [{"name": ph, "min_age": phases[ph].get("min_age"), "actions": phases[ph].get("actions") or {}}
                       for ph in sorted(phases, key=_phase_key)],
            "modified": (p or {}).get("modified_date"),
            "indices": used.get(name, [0, 0])[0],
            "problems": used.get(name, [0, 0])[1],
        })
    return result


def summarize(explain: Dict[str, Any], policies: Any, status: Any, now_ms: int) -> Dict[str, Any]:
    """Explain of the managed indices (problems first, then the longest in their step), policies and operation
    mode; a failed policies / status request is left out with its error."""
    indices = [summarize_index(i, now_ms) for i in ((explain or {}).get("indices") or {}).values()]
    rank = {"error": 0, "stuck": 1}
    indices.sort(key=lambda i: (rank.get(i["problem"], 2), -(i["in_step_ms"] or 0), i["index"] or ""))
    errors = {k: str(v) or type(v).__name__ for k, v in (("policies", policies), ("status", status))
              if isinstance(v, Exception)}
    phases: Dict[str, int] = {}
    for i in indices:
        phases[i["phase"] or "-"] = phases.get(i["phase"] or "-", 0) + 1
    return {
        "operation_mode": None if isinstance(status, Exception) else (status or {}).get("operation_mode"),
        "indices": indices,
        "policies": summarize_policies(None if isinstance(policies, Exception) else policies, indices),
        "managed": len(indices),
        "errors_count": sum(i["problem"] == "error" for i in indices),
        "stuck_count": sum(i["problem"] == "stuck" for i in indices),
        "phases": dict(sorted(phases.items(), key=lambda p: _phase_key(p[0]))),
        "stuck_hours": STUCK_HOURS,
        "now": now_ms,
        "errors": errors,
    }
