"""Task-based local model routing and offline cohort comparison for the banker agent."""

DEFAULT_MODEL = "qwen/qwen3.5-9b"
ESCALATION_MODEL = "qwen/qwen3.8-27b"

ESCALATION_TASKS = frozenset({
    "identity_resolution",
    "chronology",
    "disagreement_adjudication",
})


def select_model(
    task,
    *,
    assessment=None,
    default_model=DEFAULT_MODEL,
    escalation_model=ESCALATION_MODEL,
    escalation_enabled=False,
    available_models=(),
):
    """Pick the local model for one task. Escalate only when opted in and available."""
    if task == "citation_validation":
        return {"model": "deterministic", "reason": "Rule-based citation validation.", "escalated": False}
    needs_escalation = task in ESCALATION_TASKS
    if assessment:
        identity = (assessment.get("identity_assessment") or {}).get("status")
        dispute = assessment.get("disagreement_type") or ""
        if identity == "ambiguous" or dispute in ("internal", "timeline", "identity"):
            needs_escalation = True
    available = set(available_models or ())
    if (
        escalation_enabled
        and needs_escalation
        and escalation_model
        and escalation_model != default_model
        and (not available or escalation_model in available)
    ):
        return {
            "model": escalation_model,
            "reason": f"Escalated {task} to larger model.",
            "escalated": True,
        }
    return {
        "model": default_model,
        "reason": f"Using baseline model for {task}.",
        "escalated": False,
    }


def compare_model_runs(eval_report):
    """Group frozen evaluation results by model and highlight overlapping contacts."""
    by_model = {}
    contacts_by_model = {}
    for run_name, stats in sorted((eval_report.get("by_run") or {}).items()):
        model = stats.get("model") or "unknown"
        bucket = by_model.setdefault(model, {
            "runs": [],
            "investigations": 0,
            "accepted": 0,
            "fallbacks": 0,
            "expectation_passed": 0,
            "expectation_failed": 0,
            "expectation_errors": 0,
            "tool_calls": [],
        })
        bucket["runs"].append(run_name)
        bucket["investigations"] += stats["investigations"]
        bucket["accepted"] += stats["accepted"]
        bucket["fallbacks"] += stats["fallbacks"]
        bucket["expectation_passed"] += stats["expectation_passed"]
        bucket["expectation_failed"] += stats["expectation_failed"]
        bucket["expectation_errors"] += stats["expectation_errors"]
        bucket["tool_calls"].extend(stats.get("tool_calls") or [])
        contacts_by_model.setdefault(model, set()).update(stats.get("contact_ids") or [])

    shared = set.intersection(*contacts_by_model.values()) if len(contacts_by_model) > 1 else set()
    summary = {}
    for model, bucket in sorted(by_model.items()):
        calls = sorted(bucket["tool_calls"])
        n = bucket["investigations"]
        summary[model] = {
            "runs": bucket["runs"],
            "investigations": n,
            "accepted": bucket["accepted"],
            "fallbacks": bucket["fallbacks"],
            "accepted_rate": round(bucket["accepted"] / n, 3) if n else 0.0,
            "expectation_passed": bucket["expectation_passed"],
            "expectation_failed": bucket["expectation_failed"],
            "expectation_errors": bucket["expectation_errors"],
            "median_tool_calls": calls[len(calls) // 2] if calls else 0,
            "max_tool_calls": calls[-1] if calls else 0,
        }
    return {"models": summary, "overlapping_contact_ids": sorted(shared)}
