"""Non-content run receipts. Raw commands, prompts, tool results and paths stay out of the receipt."""
import json


def begin(job):
    return {"v": 1, "ui_only": True, "provider": job.provider, "permission": job.options["permission"],
            "source_plan": bool(job.options.get("plan_from")),
            "without_memory": bool(job.options.get("without_memory")),
            "workflow": job.options.get("workflow", "chat"), "machine": job.options["machine"],
            "phase": "planning" if job.options.get("workflow") == "plan" else "executing",
            "checks": {}, "attempts": 0, "events": 0}


def save(db, job, phase, reason=None, final=None):
    if not job.record:
        job.record = begin(job)
    job.record["phase"] = phase
    job.record["changes"] = len(job.additions)
    if reason:
        job.record["reason"] = reason
    value = json.dumps(job.record, separators=(",", ":"), allow_nan=False)
    db.execute("UPDATE turns SET run_record=? WHERE request_id IN (?,?)", (value, job.rid, final or job.rid))


def observe(record, event):
    """Record protocol counts without inspecting commands or their output."""
    if not isinstance(event, dict):
        return
    kind = event.get("type")
    if kind == "item.completed":
        record["events"] += 1
    elif kind == "system" and event.get("subtype") == "init":
        for key in ("tools", "agents", "skills"):
            if isinstance(event.get(key), list):
                record["reported_" + key] = len(event[key])
