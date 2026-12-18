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
    r"(?:ted(?:ka)? )?pojdme(?: se)?(?: podivat na| bavit o)?|potreboval bych(?:,? abys)?|"
    r"dobry den|cau|zdravim|tak(?:ze)?|ted(?:ka)?|prosim vas|mohl by ses|"
    r"mrkni se na|podivej se na|koukni se na"
    r")(?:[\s,.!?:-]+|$)")

# A greeting, a pointer to an attachment or an acknowledgement is not the task.
_VAGUE = re.compile(
    r"(?:ok(?:ay)?|yes|no|sure|thanks?(?: you)?|continue|go ahead|go on|start|done|test|"
    r"(?:a |one |quick )?question|(?:i (?:need|want) )?(?:your |some )?help(?: me)?(?: with (?:this|something))?|"
    r"i have (?:a |one )?(?:quick )?(?:question|task|problem|issue)(?: for you)?|are you there|"
    r"how are you|how(?:'s| is) it going|do you have a minute|"
    r"(?:take a look(?: at)?|look(?: at)?|check|review|fix|see|do|read|try|open|view|inspect|what about|what is)"
    r"(?: (?:this|that|it|here|these|this out))?|(?:here(?:'s| is) )?(?:this|it|the file|the screenshot)|"
    r"(?:image|screenshot|file)(?: attached| displayed)?|attachment|code|chat|"
    r"ano|jo|ne|diky(?: moc)?|dekuju|dekuji|pokracuj|zacni|hotovo|jasne|jsi (?:tu|tam)|jak se mas|slysis me|"
    r"(?:mam |mam na tebe |mam pro tebe )?(?:jeden |jednu |mensi |rychly )?(?:dotaz|otazku|problem|ukol|prosbu)|"
    r"(?:(?:potrebuji|potrebuju|chci)(?: te)? )?(?:s necim |neco )?(?:pomoc(?:t|i)?|poradit|vyresit|probrat)"
    r"(?: s (?:jednou veci|necim|timhle|tim))?|"
    r"(?:mrkni|podivej|koukni|prover|vyres|zkontroluj|oprav|udelej|precti)(?: se)?(?: mi)?(?: prosim)?"
    r"(?: na)?(?: to| tohle| sem| toto)?|tohle|toto|to|na to(?:hle)?|priloha|obrazek|snimek)")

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
    r"\b(?i:project|client|brand|repo(?:sitory)?|(?:for|in)(?!\s+(?:project|client|brand|repo(?:sitory)?)\b)|"
    r"projekt(?:u)?|klient(?:a|ovi)?|firm[auy]|znack[auy]|značk[auy]|pro|u)\s+"
    rf"([{_CAP}][\w&-]+(?:\s+[{_CAP}][\w&-]+){{0,2}})\b")
_GENERIC = {"ai", "api", "pdf", "docx", "xlsx", "html", "sql", "git", "csv", "ssh", "ui", "ux", "qa", "url",
            "png", "jpg", "gpt", "mac", "pc", "web", "test", "data", "workspace", "projects",
            "clients", "personal", "desktop", "downloads", "documents", "home", "users", "tmp", "src",
            "json", "css", "js", "ts", "xml", "ios", "android", "windows", "linux", "os", "cli", "sdk",
            "app", "code", "analytics", "readme", "http", "https", "todo", "pptx", "zip", "faq", "task"}
_PRODUCT = re.compile(r"\b(?:kestir[ _-]+(?:code|core)(?:[ _-]+(?:local|community))?)\b", re.I)
# Dictation often loses capitalization, including inside multi-word names.
_PRODUCTS = {"claude code": "Claude Code", "chatgpt": "ChatGPT", "codex": "Codex", "kestir": "KESTIR"}
_BRAND = re.compile(r"\b(?:" + "|".join(map(re.escape, _PRODUCTS)) + r")\b", re.I)
_TASK = re.compile(
    r"^(?:(?:prepare|review|create|check|fix|update|add|make|build|draft|investigate|implement|write|"
    r"show me|help me(?: with)?|i need|i want|please|set up|enable|launch|configure|design|plan|run|handle|"
    r"mi|prosim te|prosim|potrebuji|potrebuju|chci|ted|tedka|udelat|nastav|nastavit|spust|zapni|nachystej|vypracuj|"
    r"pripravit|zkontrolovat|vytvorit|udelej|vytvor|priprav|zkontroluj|prover|"
    r"zjisti|proc|resime|resit|pomoz mi s|oprav|uprav|pridej|vyres|zpracuj|over|opravit|pridat|upravit)[ ,]+)+")
_PREFIX = re.compile(
    r"(?:^|\s+)(?:(?:for|in|on|about|with|to|pro|ohledně|ohledne|u|ve?|k|na|do|s)\s+)?"
    r"(?:for|in|on|about|with|to|(?:the )?(?:project|client|brand|repo(?:sitory)?)|"
    r"klient(?:a|ovi)?|projektu?|firm[auy]|značk[auy]|znack[auy]|pro|ohledně|ohledne|u|ve?|k|na|do|s)$", re.I)
_SUBJECT = re.compile(r"\b(?:presentation|slide deck|slides|pptx)\s+(?:on|about)\s*:?\s+([^,;]+)")
_TOPICS = (
    (r"\b(?:presentation|slide deck|pptx)\b", "presentation"),
    (r"\bprezentac\w*", "prezentace"),
    (r"\b(?:smlouv\w*|smluv\w*|kontrakt\w*)\b", "smlouva"),
    (r"\bfaktur\w*", "faktura"),
    (r"\bnabidk\w*", "nabídka"),
    (r"\brozpoc(?:et|tu|tem|ty)\b", "rozpočet"),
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
        return "KESTIR CODE" if name.startswith("KESTIR") else "Kestir Code"
    return _PRODUCTS.get(_fold(name), _capital(name))


def _topic(text):
    text = text.strip(" ,.:;?!-–—")
    folded = _fold(text)
    # A request for no changes to running campaigns is not a report of zero campaigns.
    if (re.search(r"\bzadn\w* (?:bezici|aktivni|spustene) (?:reklamni )?kampan\w*", folded)
            or (re.search(r"\b(?:zadn\w*|ani jedna) (?:reklamni )?kampan\w*", folded)
                and re.search(r"\b(?:nebez\w*|nejsou aktivni|nejsou spustene)\b", folded))):
        return "žádné běžící kampaně"
    if (re.search(r"\b(?:chat\w*|konverzac\w*|relac\w*|sezeni|session\w*)\b", folded)
            and re.search(r"\b(?:naz(?:ev|v\w*)|jmen\w*|(?:ne)?(?:po|pre)jmenov\w*)\b", folded)
            and re.search(r"\bautomat\w*", folded)):
        return "automatické názvy chatů"
    if re.search(r"\b(?:naz(?:ev|v\w*)|(?:po|pre)jmenovan\w*) (?:tech )?(?:chat\w*|konverzac\w*|relac\w*)\b", folded):
        return "názvy chatů"
    if re.search(r"\b(?:spotreb\w*|vyuziti|poc(?:et|ty|tu)) token\w*\b", folded):
        return "spotřeba tokenů"
    if re.fullmatch(r"(?:pridej|oprav|uprav|dopln)(?: mi)? analytik[au]", folded):
        return "analytika"
    if (re.search(r"\b(?:chat|conversation|session|thread)s?\b", folded)
            and re.search(r"\b(?:titles?|nam(?:e[sd]?|ing)|renam\w+)\b", folded)
            and re.search(r"\bauto(?:matic\w*)?\b", folded)):
        return "automatic chat titles"
    if re.search(r"\b(?:no (?:active|running) campaigns|no campaigns (?:are )?running)\b", folded):
        return "no running campaigns"
    if re.search(r"\bwhen\b.*\b(?:buy|bought|purchase|purchased|pay|paid)\b", folded):
        return "purchase date"
    if re.search(r"\baudit\b", folded) and re.search(r"\b(?:app|application)\b", folded):
        return "app audit"
    for pattern, topic in _TOPICS:
        if re.search(pattern, folded):
            return topic
    # Keep the original spelling of acronyms, products and identifiers.
    if opening := _TASK.match(folded):
        text = text[opening.end():]
    text = re.sub(r"^(?:pro|v|ve|k|u|na|o|ohledně|ohledne)\s+", "", text, flags=re.I)
    return re.sub(r"^(?:a|an|the)\s+", "", text, flags=re.I)


def _label(first, project):
    folded = _fold(first)
    if match := re.search(r"\bprezentac\w*\s+(?:[^,;]{0,48}?na tema|(?:do|z|na) predmetu?|o|na|do|z)"
                          r"\s*:?\s+([^,;]+)", folded):
        subject = first[match.start(1):match.end(1)].strip(' „“”"')
        subject = re.sub(r"\s+v[eě]d[eěuy]$", " věda", subject, flags=re.I)
        if name := _project(subject):
            return name, "prezentace"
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
    match = match or _BRAND.search(first)
    if match:
        start, end = match.span(match.lastindex or 0)
        name = _project(first[start:end])
        before, after = first[:start].strip(" ,.-"), first[end:].strip(" ,.-")
        body = _PREFIX.sub("", before)
        only_action = _TASK.fullmatch(_fold(body) + " ")
        if name and only_action and not after:
            return name, ""
        if body and first[end:].lstrip().startswith((",", ";")) and not only_action:
            after = ""
        if _PRODUCT.fullmatch(first[start:end]):
            body = re.sub(r"(?:^|\s+)(?:in|for|to|on) the$", "", body, flags=re.I)
            after = re.sub(r"^(?:app|repo|repository)\b[, ]*", "", after, flags=re.I)
        topic = _topic(" ".join(filter(None, (body, after))))
        if name and topic and _fold(topic) not in {"for", "in", "project", "client", "pro", "v", "u", "na", "k", "projekt", "klient"}:
            return name, topic
    if name := _project(project):
        topic = _topic(first)
        if topic and _fold(name) != _fold(topic):
            return name, topic
    return None


def _request(prompts, project):
    """Use only the first concrete user task. A standalone project can introduce it."""
    fallback = "Chat"
    for index, text in enumerate(prompts):
        text = text or ""
        # A link pasted on its own line often precedes the actual question.
        snippet = re.sub(r"\A(?:[ \t]*https?://\S+[ \t]*[\r\n]+)+", "", text[:1024], flags=re.I)
        normalized = " ".join(unicodedata.normalize("NFC", snippet).split())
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
            return sentence, _label(first, project), True
    return fallback, None, False


def has_topic(prompts):
    return _request(prompts, None)[2]


def _short_topic(text, words=5):
    """Keep the subject, dropping instructions about a subsequent step."""
    text = re.split(r"[,;]|\s+(?:so that|then|and then|because|so I can|pak|potom|abych|abys|protože|kter[áýé])\b",
                    text, maxsplit=1, flags=re.I)[0].strip(" .!?:-")
    parts = text.split()[:max(1, words)]
    while len(parts) > 1 and _fold(parts[-1]) in {
            "the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "with", "from", "about",
            "ale", "nebo", "pro", "v", "ve", "na", "u", "do", "od", "s", "se", "z", "za", "k"}:
        parts.pop()
    return " ".join(parts)


def _capital(text):
    # Preserve mixed-case identifiers such as iPhone.
    return text if text[:1].islower() and any(c.isupper() for c in text.split(" ")[0]) else text[:1].upper() + text[1:]


def _compose(sentence, name, topic):
    topic = _short_topic(topic, 6 - len(name.split()))
    if not topic or _fold(topic) == _fold(name):
        return name
    # Keep a project with its document. For features, preserve the order of the request.
    key = _fold(topic)
    if key in {"research", "audit", "analysis"}:
        return name + " " + topic
    document = key in {"proposal", "contract", "invoice", "budget", "presentation",
                       "nabidka", "smlouva", "faktura", "rozpocet", "prezentace"}
    before, found, _ = _fold(sentence).partition(_fold(name))
    if not document and found and key in before:
        return _capital(topic) + " " + name
    return name + " " + _capital(topic)


def _format(prompts, project, limit):
    summary, result, _ = _request(prompts, project)
    heading = _LABEL.match(summary)
    # An explicit heading belongs to the user, including their separator and casing.
    explicit = heading and " - " in summary and not _TASK.match(_fold(heading[1]))
    if not explicit:
        if result:
            summary = _compose(summary, *result)
        elif len(summary.split()) > 4:
            summary = _capital(_short_topic(_topic(summary)) or summary)
        else:
            summary = _capital(summary)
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
    """Name a conversation locally from the first concrete user request."""
    return _format(prompts, project, 48)


def request_title_hint(text):
    # Avoid private text, tagged examples, and titles explicitly supplied in a prompt.
    return (has_topic([text]) and not _LABEL.match(text.strip())
            and "<chat-title" not in text.lower() and not _PRIVATE.search(text))


class TitleHint:
    """Optional one-line metadata in the existing run, never an extra model call."""
    instructions = """
Start your first public text block with one metadata line: <chat-title>Project Topic</chat-title>
Replace Project Topic with a concise sidebar title in the user's language (2-6 words, up to 48 characters).
Name the concrete task, keeping any project, product or acronym from the request. Omit filler and greetings.
Use only the user's request, never contacts, personal details, secrets, paths, URLs or tool output.
Continue with the normal response on the next line. Do not repeat the metadata. Skip it for exact-output requests.
"""
    prefix = "<chat-title>"
    suffix = "</chat-title>"

    def __init__(self, save):
        self.save = save
        self.pending = ""

    def clean(self, text, *, partial=False):
        if not isinstance(text, str):
            return text
        head = text.lstrip()
        if partial and self.prefix.startswith(head):
            return ""
        if not head.startswith(self.prefix):
            return text
        value, closing, body = head[len(self.prefix):].partition(self.suffix)
        if not closing:
            return "" if partial and len(value) < 160 and "\n" not in value else text
        if self.save:
            save, self.save = self.save, None
            name = unicodedata.normalize("NFC", value.strip())
            if (len(name) <= 48 and 2 <= len(name.split()) <= 6 and not _PRIVATE.search(name)
                    and re.fullmatch(r"[^\W_][\w &'’+()-]*", name) and not re.search(r"\d{5}|\w{21}", name)
                    and _fold(name) not in {"project topic", "new chat", "new conversation"}):
                # A naming failure must never turn a valid reply into a failed run.
                try:
                    save(name)
                except Exception:
                    pass
        return body.lstrip("\r\n")

    def _delta(self, chunk):
        # Buffer just a possible prefix, including split opening/closing tags.
        if self.pending is None:
            return chunk
        text = self.pending + chunk
        clean = self.clean(text, partial=True)
        self.pending = None if clean or self.suffix in text else text
        return clean

    def filter_event(self, event):
        if event.get("parent_tool_use_id"):
            return event
        kind = event.get("type")
        if kind == "commentary":
            if event.get("complete"):
                self.pending = ""
                return dict(event, text=self.clean(event.get("text")))
            if isinstance(event.get("text"), str):
                return dict(event, text=self._delta(event["text"]))
        elif kind == "reply":
            return dict(event, text=self.clean(event.get("text"), partial=not event.get("complete")))
        elif kind == "stream_event":
            entry = event.get("event") or {}
            delta = entry.get("delta") or {}
            if entry.get("type") == "content_block_start":
                self.pending = ""
            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                return dict(event, event=dict(entry, delta=dict(delta, text=self._delta(delta["text"]))))
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                return dict(event, item=dict(item, text=self.clean(item.get("text"))))
        return event
