"""Short editable titles. Adapted from summarizeDirectSessionTitleText (MIT)
and getThreadDisplayTitle (Apache-2.0). See THIRD_PARTY_NOTICES.txt.
Changed in KESTIR: Python port, multilingual openings, word boundaries and path redaction.
"""
import re
import unicodedata

_OPENING = re.compile(
    r"^(?:hello(?: there)?|hi(?: there)?|hey(?: there)?|good (?:morning|afternoon|evening)|please|"
    r"(?:can|could|would) you(?: please)?|i(?: would|'d) like (?:you )?to|i (?:need|want) you to|"
    r"(?:please )?help me (?:with|to)|let['’]s (?:look at|talk about)|"
    r"(?:i think )?there(?:'s| is) (?:a |an )?(?:problem|bug|issue)|"
    r"ahoj|prosim(?: te)?|prosimte|hele|dobre|mohl bys(?: mi)?|muzes(?: mi)?|"
    r"chtel bych(?:,? aby(?:s|chom)?)?|chci,? aby(?:s|chom)?|"
    r"(?:ted(?:ka)? )?pojdme(?: se)?(?: podivat na| bavit o)?|potreboval bych"
    r")(?:[\s,.!?:-]+|$)")

# A greeting, a pointer to an attachment or an acknowledgement is not the task.
_VAGUE = re.compile(
    r"(?:ok(?:ay)?|yes|no|sure|thanks?(?: you)?|continue|go ahead|go on|start|done|test|"
    r"(?:a |one |quick )?question|(?:i (?:need|want) )?(?:your |some )?help(?: me)?(?: with (?:this|something))?|"
    r"i have (?:a |one )?(?:quick )?(?:question|task|problem|issue)(?: for you)?|are you there|"
    r"how are you|how(?:'s| is) it going|do you have a minute|"
    r"(?:take a look(?: at)?|look(?: at)?|check|review|fix|see|do|read|try|open|view|inspect|what about|what is)"
    r"(?: (?:this|that|it|here|these|this out))?|(?:here(?:'s| is) )?(?:this|it|the file|the screenshot)|"
    r"(?:image|screenshot|file)(?: attached| displayed)?|attachment|code|chat)")

# Stop *before* inspecting private fragments for names or sentence boundaries.
# Allow phrases such as "token usage" without accepting a bare credential value.
_PRIVATE = re.compile(
    r"\x60{3}|\b[\w-]+_token\b|\btoken(?![ -](?:usage|analytics|metrics|counts?|costs?|limits?|"
    r"budgets?|tracking|consumption|pricing|statistics|spend)(?=\s|[.?!,;]|$))\b|"
    r"\b(?:[\w-]*_)?(?:secret|passw\w*|passwd|passphrase|heslo|credential\w*|"
    r"api[-_ ]?(?:key|kl[ií]č)|private[-_ ]?key|authorization|bearer|cookie)\b|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)|[a-z0-9_+-]{32,}|"
    r"(?<!\S)\S*(?:[/\\@]|\bwww\.)|\b[\w-]+\s*=|"
    r"\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?=\s|[?#,.;:!)]|$)", re.I)

_LABEL = re.compile(r"^([^?!,;:/\\]{2,44}?)(?:\s+[-–—]\s+|:\s+)(\S.*)$")
_CAP = "A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ"
_WORD = rf"[{_CAP}][{_CAP}0-9]{{1,23}}"
_NAME = re.compile(rf"(?<!\w){_WORD}(?:[ -]{_WORD}){{0,2}}(?!\w)")
_NAMED = re.compile(
    r"\b(?i:project|client|brand|repo(?:sitory)?|(?:for|in)(?!\s+(?:project|client|brand|repo(?:sitory)?)\b))\s+"
    rf"([{_CAP}][\w&-]+(?:\s+[{_CAP}][\w&-]+){{0,2}})\b")
_GENERIC = {"ai", "api", "pdf", "docx", "xlsx", "html", "sql", "git", "csv", "ssh", "ui", "ux", "qa", "url",
            "png", "jpg", "gpt", "mac", "pc", "web", "test", "data", "workspace", "projects",
            "clients", "personal", "desktop", "downloads", "documents", "home", "users", "tmp", "src",
            "json", "css", "js", "ts", "xml", "ios", "android", "windows", "linux", "os", "cli", "sdk",
            "app", "code", "analytics", "readme", "http", "https", "todo", "pptx", "zip", "faq", "task"}
_PRODUCT = re.compile(r"\b(?:kestir[ _-]+(?:code|core)(?:[ _-]+(?:local|community))?)\b", re.I)
_TASK = re.compile(
    r"^(?:(?:prepare|review|create|check|fix|update|add|make|build|draft|investigate|implement|write|"
    r"show me|help me with|i need|i want|please)[ ,]+)+")
_PREFIX = re.compile(
    r"(?:^|\s+)(?:(?:for|in|on|about|with|to)\s+)?"
    r"(?:for|in|on|about|with|to|(?:the )?(?:project|client|brand|repo(?:sitory)?))$", re.I)
_SUBJECT = re.compile(r"\b(?:presentation|slide deck|slides|pptx)\s+(?:on|about)\s*:?\s+([^,;]+)")
_TOPICS = (
    (r"\b(?:presentation|slide deck|pptx)\b", "presentation"),
)


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def _project(value):
    name = " ".join((value or "").strip(" .,-").split())
    if not name or _fold(name) in _GENERIC or len(name) > 44 or len(name.split()) > 6:
        return ""
    if (_PRIVATE.search(name) or not re.fullmatch(r"[\w][\w .&'’+-]*", name)
            or re.fullmatch(r"[a-f\d_-]{16,}", name, re.I)):
        return ""
    if _PRODUCT.fullmatch(name):
        return "Kestir Code"
    return name[0].upper() + name[1:]


def _topic(text):
    text = text.strip(" ,.:;?!-–—")
    folded = _fold(text)
    if (re.search(r"\b(?:chat|conversation|session|thread)s?\b", folded)
            and re.search(r"\b(?:titles?|nam(?:e[sd]?|ing)|renam\w+)\b", folded)
            and re.search(r"\bauto(?:matic\w*)?\b", folded)):
        return "automatic chat titles"
    if re.search(r"\b(?:no (?:active|running) campaigns|no campaigns (?:are )?running)\b", folded):
        return "no running campaigns"
    for pattern, topic in _TOPICS:
        if re.search(pattern, folded):
            return topic
    # Lowercase initial ordinary words, keep acronyms and identifiers intact.
    if opening := _TASK.match(folded):
        text = text[opening.end():]
    return (text[0].lower() + text[1:]) if len(text) > 1 and text[1].islower() else text


def _label(first, project):
    folded = _fold(first)
    if match := _SUBJECT.search(folded):
        if name := _project(first[match.start(1):match.end(1)].strip(' „“”"')):
            return name, "presentation"
    if match := _LABEL.match(first):
        name = _project(match[1])
        if name and not _TASK.match(_fold(name)):
            # Preserve a specific heading the user supplied.
            return name, match[2].strip(" .")
    match = _PRODUCT.search(first) or _NAMED.search(first)
    if not match or not _project(match[match.lastindex or 0]):
        match = next((m for m in _NAME.finditer(first) if _project(m[0]) and m[0].isupper()), None)
    if match:
        start, end = match.span(match.lastindex or 0)
        name = _project(first[start:end])
        before, after = first[:start].strip(" ,.-"), first[end:].strip(" ,.-")
        body = _PREFIX.sub("", before)
        if _PRODUCT.fullmatch(first[start:end]):
            body = re.sub(r"(?:^|\s+)(?:in|for|to|on) the$", "", body, flags=re.I)
            after = re.sub(r"^(?:app|repo|repository)\b[, ]*", "", after, flags=re.I)
        topic = _topic(" ".join(filter(None, (body, after))))
        if name and topic and _fold(topic) not in {"for", "in", "project", "client"}:
            return name, topic
    if name := _project(project):
        topic = _topic(first)
        if topic and _fold(name) != _fold(topic):
            return name, topic
    return None


def _request(prompts, project):
    """Use only the first concrete user task. A standalone project can introduce it."""
    fallback = "Chat"
    for index, text in enumerate(prompts[:5]):
        text = text or ""
        normalized = " ".join(unicodedata.normalize("NFC", text[:1024]).split())
        if not normalized:
            if not index and not text.strip():
                fallback = "Screenshot"
            continue
        if private := _PRIVATE.search(normalized):
            normalized = normalized[:private.start()].rstrip(" ,.:;(-\"'„")
        if not index:
            fallback = normalized or "Code"
        for sentence in re.split(r"(?<=[.!?])\s+", normalized):
            sentence = sentence.lstrip(" #*").rstrip(" *")
            folded = _fold(sentence)
            while True:
                if opening := _OPENING.match(folded):
                    end = opening.end()
                elif ", " in folded and _VAGUE.fullmatch(folded.split(", ", 1)[0]):
                    end = folded.index(", ") + 2
                else:
                    break
                sentence, folded = sentence[end:], folded[end:]
            key = folded.strip(" \t,.!?:;-<>[]()")
            if not re.search(r"\w", key) or _VAGUE.fullmatch(key):
                continue
            first = sentence.rstrip(".!?")
            match = _NAMED.fullmatch(first)
            if match or _PRODUCT.fullmatch(first) or _NAME.fullmatch(first):
                if name := _project(match[1] if match else first):
                    project = name
                    continue
            return sentence, _label(first, project)
    return fallback, None


def _format(prompts, project, limit):
    summary, result = _request(prompts, project)
    if result:
        name, topic = result
        if topic and len(name) <= limit - 8:
            summary = name + " - " + topic
    summary = summary[0].upper() + summary[1:]
    if len(summary) <= limit:
        return summary
    cut = summary[:limit - 1].rstrip()
    if " " in cut and not summary[limit - 1].isspace():
        prefix = cut.rsplit(" ", 1)[0]
        if len(prefix) >= limit // 2:
            cut = prefix
    return cut.rstrip(" ,.-") + "…"


def title_for(text, limit=48, *, project=None):
    return _format([text], project, max(16, int(limit)))


def conversation_title(prompts, *, project=None):
    """Name a conversation locally from at most five early user messages."""
    return _format(prompts, project, 48)
