"""Classify the end of one CLI turn. Never launch, retry or inspect a target."""
import re


def _prose(text):
    """Ignore quoted examples, code and progress entries in end-of-turn prose."""
    lines = []
    fence = None
    for line in text.splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence):
                fence = None
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
        elif not line.startswith((">", "- [ ]", "- [>]", "- [x]")):
            lines.append(re.sub(r'`[^`]*`|„[^“”]*[“”]|“[^”]*”|"[^"]*"', " ", line))
    return "\n".join(lines).replace("**", "").strip().casefold()


# These patterns flag likely unfinished handoffs, never proof that an action failed.
_WAIT = re.compile(r"^i(?: am|'m|’m) waiting (?:for|on)\b")
_PROMISE = re.compile(
    r"^(?:once|when|after)\b.{0,150}i(?: will|'ll|’ll) (?:send|report|share|let)\b")
_DECISION = re.compile(
    r"^(?:should i|shall i|do you want me to|can you confirm|which option)\b.*\?$"
    r"|^i(?: need| am waiting for) your (?:approval|answer|confirmation|decision)\b")
_OPEN = re.compile(r"\bi (?:have )?(?:opened|launched)\b")
_BROWSER = re.compile(r"\b(?:chrome|safari|firefox|browser|tab|website|page|link)\b(?!\.\w)|https?://")
_VERIFY = re.compile(
    r"^(?:(?:all )?tests passed\b|i (?:have )?(?:tested|verified) (?:the )?(?:app|website|link|server)\b)")


_REQUESTED_FILE = re.compile(
    r"^(?:please )?(?:create|prepare|generate|save|export)"
    r"\b[^.?!\n]{0,100}?\b(pdf|docx|xlsx|pptx|csv|mp4|zip)\b", re.I)


def requested_file(prompt):
    text = (prompt or "").strip()
    match = _REQUESTED_FILE.search(text)
    return match[1].casefold() if match and not text.endswith("?") else None


def plan_question(text):
    """Treat questions followed by numbered or bulleted options as a decision."""
    for line in reversed(_prose(text).splitlines()):
        line = line.strip()
        if line.endswith(("?", "？")):
            return True
        if line and not re.fullmatch(r"(?:[-*•]|\d{1,2}[.)]|[a-z][.)])\s+.+", line):
            break
    return False


def has_agent_result(agent):
    """Check receipt separately from terminal status and the availability of a public preview."""
    summary = agent.get("summary")
    return agent.get("summary_kind") == "withheld" or (isinstance(summary, str) and bool(summary.strip()))


def decide(reply, *, agents=(), workflow=None, plan=None, evidence=None, prompt="", permission=None):
    """Return a status and stable public reason. Missing evidence means unknown.

    Only the caller supplies observations for this turn. Read-only permission
    alone does not establish that the provider lacked tools.
    """
    facts = evidence or {}
    if facts.get("pending_changes") is True:
        return "incomplete", "pending_changes"
    pending = facts.get("pending_tools")
    if type(pending) is int and pending > 0:
        return "incomplete", "pending_tools"
    if facts.get("late_tool_failed") is True:
        return "incomplete", "late_tool_failed"
    for key in ("missing_file", "server_unavailable"):
        if facts.get(key) is True:
            return "incomplete", key
    for agent in agents:
        status = agent.get("status")
        if status in ("error", "stopped", "failed", "interrupted"):
            return "incomplete", "agent_failed"
        if status not in ("done", "completed"):
            return "incomplete", "agent_open"
        if not has_agent_result(agent):
            return "incomplete", "agent_no_result"
    if not reply or not reply.strip():
        return "incomplete", "empty_reply"
    if (facts.get("input_question") is True or facts.get("plan_question") is True
            or (workflow == "plan" and plan_question(reply))):
        return "waiting", "user_decision"
    if workflow in ("plan", "revise") or (workflow != "run" and re.search(
            r"\bplan only\b", prompt or "", re.I)):
        return "done", "complete"

    prose = _prose(reply)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", prose)
    last = sentences[-1].strip()
    # A decision often comes before a short list of choices, not at the end.
    rows = prose.splitlines()
    choices = 0
    while rows and choices < 8 and re.fullmatch(r"(?:[-*]|[1-8a-h][.)])\s+.{1,650}", rows[-1]):
        rows.pop()
        choices += 1
        while rows and not rows[-1].strip():
            rows.pop()
    question = rows[-1] if rows and choices >= 2 else last
    if _DECISION.search(question) or re.fullmatch(
            r"(?:which|what|where|when)\b.{0,180}\b(?:should i|should we|do you prefer|do you want)\b.*[?？]", question):
        return "waiting", "user_decision"
    if _WAIT.search(last):
        return "incomplete", "awaiting_review"
    if _PROMISE.search(last):
        return "incomplete", "promised_result"

    # Match claims in the same sentence as their target. A URL alone is
    # neither evidence that a tab was opened nor authority to fetch it.
    open_requested = (re.search(r"\bopen\b", prompt or "", re.I)
                      and _BROWSER.search(prompt.casefold()))
    for sentence in sentences:
        sentence = sentence.strip()
        if re.search(r"\b(?:according to the log|i said that)\b", sentence):
            continue
        opening = _OPEN.search(sentence) and (_BROWSER.search(sentence) or open_requested)
        if opening or _VERIFY.search(sentence):
            key = "opened" if opening else "verified"
            if key == "verified" and re.search(r"\btests\b", sentence):
                if facts.get("tests_passed") is False:
                    return "incomplete", "verification_failed"
                if facts.get("tests_passed") is True:
                    continue
            if facts.get(key) is True:
                continue
            if facts.get("tools_available") is False:
                return "incomplete", "tools_unavailable"
            if facts.get(key) is False:
                return "incomplete", "open_failed" if opening else "verification_failed"
            return "incomplete", "open_unverified" if opening else "verification_missing"
    if facts.get("requested_file_found") is False:
        return "incomplete", "missing_delivery"
    if workflow == "run" and any(isinstance(step, dict) and step.get("status") in ("pending", "in_progress")
                                 for step in (plan or {}).get("plan") or ()):
        return "incomplete", "plan_open"
    return "done", "complete"
