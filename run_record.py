"""Non-content run receipts. Raw commands, prompts, tool results and paths stay out of the receipt."""
import json
import re
import shlex
from pathlib import Path

import completion
import result_checks


def command_body(raw):
    """The Codex app server sends the command wrapped in the login shell."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 256_000 or "\0" in raw:
        raise ValueError("Invalid command")
    if re.match(r"^(?:/[^\s]+/)?(?:ba|z|da)?sh\s+-", raw):
        words = shlex.split(raw)
        if len(words) == 3 and words[1] in ("-c", "-lc", "-cl"):
            return words[2]
    return raw

STATES = ("planning", "executing", "verifying", "waiting", "incomplete", "interrupted", "stopped", "error", "done")


def begin(job):
    return {"v": 1, "provider": job.provider, "permission": job.options["permission"],
            "workflow": job.options.get("workflow", "chat"), "machine": job.options["machine"],
            "merged": len(job.merged), "phase": "planning" if job.options.get("workflow") else "executing",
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
    """Only store facts with fixed keys. A command starting is not a successful check."""
    if not isinstance(event, dict):
        return
    kind = event.get("type")
    facts = record["checks"]
    if kind == "item.completed":
        item = event.get("item")
        if not isinstance(item, dict):
            return
        if item.get("type") == "command_execution":
            record["events"] += 1
            if type(item.get("exit_code")) is not int:
                return
            try:
                cmd = command_body(item.get("command"))
            except ValueError:
                return
            output = item.get("aggregated_output")
            if not isinstance(output, str):
                output = ""
            if re.search(r"(?:^|[;&|\n]\s*|\s-m\s+)(?:[\w/.-]*/)?(?:pytest|unittest|cargo test|npm test|go test|swift test)\b",cmd):
                if item["exit_code"] != 0:
                    facts["tests_passed"] = False
                elif re.search(r"\b(?:[1-9]\d* passed|Ran [1-9]\d* tests?|[1-9]\d* passing|test result: ok)\b",output):
                    facts["tests_passed"] = True
        elif item.get("type") in ("mcp_tool_call", "file_change", "web_search"):
            record["events"] += 1
    elif kind == "system" and event.get("subtype") == "init":
        for key in ("tools", "agents", "skills"):
            if isinstance(event.get(key), list):
                record["reported_" + key] = len(event[key])
        if "reported_tools" in record:
            facts["tools_available"] = bool(record["reported_tools"])


def verify(job, reply, workspace):
    if job.options["machine"] != "mac" or job.options.get("workflow") == "plan":
        return
    if job.rid.startswith(("schedule_", "phone_")):
        return
    roots = [Path(workspace)]
    try:
        # A follow-up about formatting does not cancel the original deliverable.
        request = getattr(job, "accepted_request", "") or job.text
        requested = next((ext for text in [*reversed(job.updates), request]
                          if (ext := completion.requested_file(text))), None)
        checks = result_checks.check(reply, roots=roots, cancel=job.cancel, requested=requested)
        if checks.get("missing_file") and job.cancel is not None and not job.cancel.wait(.15):
            # A local export can finish just after the provider's final event.
            # Reinspect the same metadata once. Never rerun a tool, grant or model.
            second = result_checks.check(reply, roots=roots, cancel=job.cancel, requested=requested)
            if second.get("checked_files", 0) >= checks.get("checked_files", 0):
                checks = second
            checks["file_rechecks"] = 1
        job.record["checks"].update(checks)
    except (OSError, ValueError, TypeError):
        job.record["checks"]["check_errors"] = 1


def finish(job, reply, agents, trace):
    facts = job.record["checks"]
    job.record["agent_results"] = len(agents)
    job.record["open_steps"] = sum(isinstance(step, dict) and step.get("status") in ("pending", "in_progress")
                                   for step in (trace or {}).get("plan") or ())
    if facts.get("check_errors"):
        return "incomplete", "check_error"
    return completion.decide(reply, agents=agents, workflow=job.options.get("workflow"),
        plan=trace, evidence=facts, prompt="\n".join([job.text, *job.updates]), permission=job.options["permission"])
