"""Per-process progress for the active view. Keep only bounded, filtered tool previews in memory."""
from collections import OrderedDict, deque
import difflib
import itertools
import os
from pathlib import PurePath
import re
import secrets
import shlex
import stat
import threading
import time

import workspace

_LOCK = threading.Lock()
_PROGRESS = OrderedDict()
_ACTIVE_REQUESTS = set()
_HISTORY_LIMIT = 48
_ACTIONS = deque(maxlen=150)
_ACTION_REVISION = 0
_LABELS = {"command_execution": "Command", "file_change": "File changes", "mcp_tool_call": "Tool",
           "web_search": "Search", "collab_tool_call": "Subagent", "agent_message": "Response",
           "Read": "Read file", "Write": "Write file", "Edit": "Edit file", "Glob": "Find files",
           "Grep": "Search files", "Bash": "Command", "Agent": "Subagent", "Task": "Subagent"}


def begin_request(rid):
    """Keep live state until the worker has persisted the answer and usage."""
    with _LOCK:
        _ACTIVE_REQUESTS.add(rid)


def _trim_progress():
    if len(_PROGRESS) <= _HISTORY_LIMIT:
        return
    history = [key for key in _PROGRESS if key not in _ACTIVE_REQUESTS]
    for key in history[:-_HISTORY_LIMIT]:
        del _PROGRESS[key]


def finish_request(rid):
    with _LOCK:
        _ACTIVE_REQUESTS.discard(rid)
        if rid in _PROGRESS:
            _PROGRESS.move_to_end(rid)
        _trim_progress()


def forget_chat(chat_id, request_ids):
    """Drop cached previews only after the conversation deletion has committed."""
    with _LOCK:
        for rid in request_ids:
            _ACTIVE_REQUESTS.discard(rid)
            _PROGRESS.pop(rid, None)
        for records in (_AGENTS, _PROCESSES):
            for key in list(records):
                if key[0] == chat_id:
                    del records[key]
        keep = [entry for entry in _ACTIONS if entry["chat_id"] != chat_id]
        global _ACTION_REVISION
        _ACTION_REVISION += 1
        _ACTIONS.clear()
        _ACTIONS.extend(keep)


def read(rid, *, started=None, chat_id=None):
    with _LOCK:
        state = _PROGRESS.get(rid, {})
        result = {k: v for k, v in state.items() if not k.startswith("_")}
        last = state.get("_last_output")
        if started is not None:
            current = time.monotonic()
            result["elapsed_s"] = max(0, int(current - started))
            result["silent_s"] = max(0, int(current - max(started, last or started)))
            # The recent activity list can lose the original command during a long
            # transfer. Only count outstanding reports for this exact live turn.
            if chat_id:
                pending = [row["_started"] for (chat, request, _), row in _PROCESSES.items()
                           if chat == chat_id and request == rid and row["status"] == "running"]
                if pending and current - min(pending) >= 60:
                    result["pending_commands"] = len(pending)
        return result


def public_trace(rid):
    """Only public progress notes and checklist entries, bounded to this process."""
    with _LOCK:
        state = _PROGRESS.get(rid, {})
        return {k: state[k] for k in ("notes", "plan", "plan_description") if state.get(k)}


def finish_trace(rid):
    """Keep provenance internal. A progress note is never a native task update."""
    with _LOCK:
        state = _PROGRESS.get(rid, {})
        return {k: state[k] for k in ("plan", "plan_description", "plan_revised",
                                       "_plan_source", "_check_start") if k in state}


_STEP = re.compile(r"^[ \t]*[-*] \[([ xX>])\] (.+)$", re.MULTILINE)


def _checklist(text):
    return [{"text": label, "status": {" ": "pending", ">": "in_progress"}.get(mark, "completed")}
            for mark, label in _STEP.findall(text)]


def _note(state, text, complete, *, event_count=None):
    if not isinstance(text, str):
        return
    if not complete:
        state["commentary"] = (state.get("commentary", "") + text)[:4000]
        return
    note = (text or state.get("commentary", "")).strip()[:4000]
    state.pop("commentary", None)
    if note:
        # Some Codex surfaces have no update_plan tool. Only accept an explicit
        # public checklist, never reasoning, arbitrary tool arguments or a reply.
        # A quoted example or fenced checklist does not edit the task.
        items = [] if re.search(r"(?m)^\s*(?:```|~~~|>)", note) else _checklist(note)
        if items:
            if state.get("_plan_source") != "provider":
                _update_plan(state, {"items": items}, codex=True, source="commentary")
                state["_check_start"] = event_count
            note = _STEP.sub("", note).strip()
            if not note:
                return
        state["notes"] = [*state.get("notes", [])[-7:], note]
        state.pop("note_folded", None)


def visible_activity(chat_id):
    """Bounded, standardized labels only. Never return the command, arguments or output."""
    return activity_snapshot(chat_id)[0]


def tool_timings(chat_id):
    """One optional epoch-ms interval per visible label, in start order."""
    return activity_snapshot(chat_id)[1]


def activity_snapshot(chat_id, *, include_details=False, include_facts=False, since=None):
    """Capture each column under one lock, even as other chats evict old actions."""
    with _LOCK:
        revision = str(_ACTION_REVISION)
        if since == revision:
            return revision, None
        labels, timings, details, facts = {}, {}, {}, {}
        for entry in _ACTIONS:
            if entry["chat_id"] == chat_id:
                rid = entry["request_id"]
                labels.setdefault(rid, []).append(entry["label"])
                key, end = entry["_key"], entry["_finished_at"]
                interval = None
                # Claude tool_use alone does not confirm that the tool ran.
                if key and not entry.get("_completion_only") and (end is not None or key[0] == "codex"):
                    interval = {"started_at": entry["created_at"], "finished_at": end}
                timings.setdefault(rid, []).append(interval)
                if include_details:
                    details.setdefault(rid, []).append(entry["_detail"])
                if include_facts:
                    facts.setdefault(rid, []).append(_public_fact(entry.get("_fact")))
        result = (labels, timings, details) if include_details else (labels, timings)
        if include_facts:
            result = (*result, facts)
        return (revision, result) if since is not None else result


def slice_text(data, offset):
    if offset is None:
        return data
    text = data.get("text", "")
    n = int(offset)
    # Stream deltas append to the existing text. Complete snapshots can replace it.
    append = 0 < n <= len(text) and not data.get("snapshot")
    return dict(data, text=text[n:] if append else text, append=append, offset=len(text))


def activity():
    with _LOCK:
        fields = ("request_id", "chat_id", "kind", "label", "created_at")
        result = []
        for entry in reversed(_ACTIONS):
            row = {k: entry[k] for k in fields}
            # Activity spans chats. Only expose the fixed action name, never a path or output.
            title = _public_fact(entry.get("_fact")).get("title")
            row["label"] = title or row["label"]
            result.append(row)
        return result


def _tool_key(provider, value):
    if isinstance(value, str) and 0 < len(value) <= 256 and value.strip():
        return provider, value


# Do not retain outputs, file contents, arbitrary tool arguments or raw provider objects.
# Omit the full preview on sensitive markers instead of trying to redact individual values.
_SENSITIVE = re.compile(
    r"secret|passw|passwd|passphrase|heslo|token|credential|api[-_ ]?key|private[-_ ]?key|"
    r"authorization|bearer|cookie|keychain|\.env\b|\.ssh\b|\.netrc\b|id_(?:rsa|ed25519)|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)|[a-z0-9_+-]{32,}|"
    r"://[^/\s]*@|(?:^|\s)(?:-p|-u|-H|--user|--header)\b|\b[A-Z_]\w*=|<<", re.I)
_COMMAND = re.compile(r"^(?:[\w./~+-]+/)?(?:bash|zsh|sh|git|ls|pwd|cd|find|rg|grep|head|tail|"
                      r"cat|sed|awk|wc|sort|uniq|diff|stat|du|df|echo|printf|python[\d.]*|"
                      r"node|npm|npx|yarn|pnpm|make|cargo|go|swift|pytest|test|mkdir|cp|mv|rm)\b(?=\s|$)")


def _path_preview(path):
    if not isinstance(path, str) or not path or len(path) > workspace.MAX_PATH or _SENSITIVE.search(path):
        return ""
    if "/" not in path and "." not in path:
        return ""
    if all(workspace._allowed(part) for part in path.split("/") if part and part != "."):
        return path
    return ""


def _file_targets(name, data):
    """Literal operands only. Never infer a path from a progress label, output or reply."""
    if not isinstance(data, dict):
        return ()
    paths = []
    if name in ("Read", "Write", "Edit", "MultiEdit"):
        paths.append((data.get("file_path"), "Edit" if name == "MultiEdit" else name))
    elif name == "file_change" and isinstance(data.get("changes"), list):
        for change in data["changes"][:64]:
            if isinstance(change, dict) and _change_kind(change) in ("add", "update"):
                paths.append((change.get("path"), "Write" if _change_kind(change) == "add" else "Edit"))
    elif name in ("command_execution", "Bash"):
        actions = data.get("command_actions", data.get("commandActions"))
        if isinstance(actions, list):
            paths.extend((action.get("path"), "Read") for action in actions[:64]
                         if isinstance(action, dict) and action.get("type") == "read")
        # CLI providers sometimes omit commandActions. Trust only a simple
        # invocation of a known reader, with no redirection or directory change.
        if not paths:
            words = _tokens(_detail(name, data)) or []
            if not words or any(token and token[0] in _PUNCT for token in words):
                return ()
            program, args = _prog(words[0]), words[1:]
            if program in ("cat", "head", "tail"):
                names = _positionals(args, ("-n", "-c", "--lines", "--bytes")) if program != "cat" else _positionals(args)
                paths.extend((path, "Read") for path in names[:64])
            elif program == "sed" and len(args) == 3 and args[0] == "-n" and re.fullmatch(r"[0-9,$]+p", args[1]):
                paths.append((args[2], "Read"))
    return tuple((path, operation) for path, operation in paths if _safe_target(path, bare=True)
                 and ".." not in path.replace("\\", "/").split("/"))


def file_activity(chat_id):
    """Private desktop snapshot. The caller must bind each event to its saved turn and root."""
    with _LOCK:
        return [(entry["request_id"], path, operation, entry["_fact"]["status"])
                for entry in reversed(_ACTIONS) if entry["chat_id"] == chat_id
                for path, operation in entry.get("_files", ())]


def _detail(name, data):
    if not isinstance(data, dict):
        return ""
    if name in ("command_execution", "Bash"):
        command = data.get("command")
        if (isinstance(command, str) and len(command) <= 2048 and command.isprintable()
                and _COMMAND.match(command) and not _SENSITIVE.search(command)):
            # Codex quotes the actual command as one argument to the login shell.
            # Unwrap only an exact shell invocation, and check the inner preview too.
            if re.match(r"^(?:[\w./~+-]+/)?(?:bash|zsh|sh)\s", command):
                try:
                    words = shlex.split(command)
                except ValueError:
                    return ""
                if len(words) == 3 and words[1] in ("-c", "-lc", "-cl"):
                    inner = words[2]
                    return inner if _COMMAND.match(inner) and not _SENSITIVE.search(inner) else ""
            return command
    elif name in ("Read", "Write", "Edit"):
        return _path_preview(data.get("file_path"))
    elif name == "file_change" and isinstance(data.get("changes"), list):
        lines = []
        for change in data["changes"][:20]:
            if isinstance(change, dict):
                path = _path_preview(change.get("path"))
                kind = change.get("kind")
                if path:
                    lines.append(f"{kind}  {path}" if kind in ("add", "update", "delete") else path)
        return "\n".join(lines)[:2048]
    return ""


# Action facts: a fixed title, a file name at most and integers. Commands, queries, arguments,
# outputs, file contents and full paths are parsed in place and never stored.
_TITLES = frozenset({"Read", "Edit", "Write", "Delete", "Move", "Copy", "Create folder", "Search", "List",
                     "Git", "Run tests", "Build", "Lint", "Install", "Fetch", "Web search", "Subagent",
                     "Tool", "Shell", "Run command"})
_STATUSES = ("running", "done", "error", "unknown")
_OUTPUT_TITLES = frozenset({"Read", "Search", "List", "Git", "Run tests", "Build", "Lint", "Install",
                            "Fetch", "Shell", "Run command"})
_MAX_COUNT = 10_000_000
_MAX_SCAN_TEXT = 64 * 1024 * 1024
_PUNCT = "();<>|&\n"
_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_IDENT = re.compile(r"[A-Za-z][\w.-]{0,47}")
_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_SHELLS = frozenset({"bash", "zsh", "sh", "dash", "ksh", "fish"})
_SKIP = frozenset({"cd", "pushd", "popd", "export", "set", "unset", "source", ".", "true", ":", "alias",
                   "ulimit", "umask", "trap", "wait", "shopt", "setopt", "exit", "return", "local", "declare",
                   "typeset", "readonly", "shift"})
_PREFIXES = frozenset({"env", "time", "command", "exec", "nohup", "nice", "builtin", "noglob", "timeout"})
_READERS = frozenset({"cat", "head", "tail", "less", "more", "nl", "bat", "wc", "file", "stat", "xxd",
                      "hexdump", "od", "strings"})
_LISTERS = frozenset({"ls", "tree", "find", "fd", "du", "exa", "eza"})
_SEARCHERS = frozenset({"rg", "grep", "egrep", "fgrep", "ag", "ack"})
_TEST_TOOLS = frozenset({"pytest", "py.test", "jest", "vitest", "mocha", "ava", "tox", "nox", "ctest",
                         "phpunit", "rspec", "nose2", "karma"})
_LINTERS = frozenset({"ruff", "flake8", "pylint", "mypy", "pyright", "eslint", "prettier", "black", "isort",
                      "shellcheck", "swiftlint", "golangci-lint", "rubocop", "stylelint", "biome"})
_PACKAGERS = frozenset({"npm", "yarn", "pnpm", "bun"})
_BUILDERS = frozenset({"cargo", "go", "swift", "deno", "dotnet", "mvn", "gradle", "gradlew", "xcodebuild",
                       "bazel"})
_RUNNERS = frozenset({"npx", "bunx", "uvx", "pipx"})
_RUN_TOOLS = frozenset({"uv", "poetry", "pipenv", "hatch", "pdm"})
_INSTALLERS = frozenset({"pip", "pip3", "brew", "apt", "apt-get", "gem", "conda"})
_GIT_SUBS = frozenset("""status diff log show add commit branch checkout switch restore stash fetch pull push rebase
                         merge reset rev-parse blame apply tag remote init clone cherry-pick revert worktree mv rm
                         describe shortlog""".split())
# Chained commands: helpers such as echo or pwd rank below the real work, ties keep the first.
_HELPERS = frozenset({"pwd", "echo", "printf", "print", "date", "sleep", "false", "clear", "whoami", "hostname",
                      "[", "[[", "test", "which", "type", "read", "tput"})
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "fi", "done", "esac"})
_HEADERS = frozenset({"for", "case", "select", "function"})
_RANKS = {"Run tests": 5, "Build": 5, "Lint": 5, "Install": 5, "Edit": 4, "Write": 4, "Delete": 4, "Move": 4,
          "Copy": 4, "Create folder": 4, "Search": 3, "Read": 3, "Git": 3, "Fetch": 3}
_INTERPRETERS = frozenset({"node", "ruby", "php", "lua", "tsx", "ts-node", "rscript"})
_SEARCH_VALUES = frozenset("""glob iglob type type-not type-add max-count context after-context before-context
                              max-depth include exclude exclude-dir color colors sort sortr threads max-columns
                              encoding replace max-filesize pre ignore-file""".split())
_SEARCH_FLAGS = frozenset("""line-number no-line-number ignore-case smart-case case-sensitive fixed-strings word-regexp
                             line-regexp files-with-matches files-without-match count count-matches hidden no-ignore
                             no-ignore-vcs no-heading heading with-filename no-filename recursive dereference-recursive
                             invert-match only-matching quiet silent multiline pcre2 perl-regexp extended-regexp
                             basic-regexp json vimgrep follow null text binary column no-messages trim stats
                             sort-files unrestricted no-config search-zip byte-offset""".split())


def _safe_target(value, *, bare=False):
    """The last path component only, and only when nothing in the path looks sensitive."""
    if not isinstance(value, str) or not value or len(value) > workspace.MAX_PATH or not value.isprintable():
        return ""
    value = value.replace("\\", "/")
    if _SENSITIVE.search(value) or any(char in value for char in "*?[]{}$`<>|;&'\"=!"):
        return ""
    if not bare and "/" not in value and "." not in value:
        return ""
    parts = [part for part in value.split("/") if part not in ("", ".", "..", "~")]
    if not parts or not all(workspace._allowed(part) for part in parts) or len(parts[-1]) > 80:
        return ""
    return parts[-1]


def _safe_ident(value):
    if isinstance(value, str) and _IDENT.fullmatch(value) and not _SENSITIVE.search(value):
        return value
    return ""


def _count(value):
    return value if type(value) is int and 0 <= value <= _MAX_COUNT else None


def _count_lines(text):
    if not isinstance(text, str) or len(text) > _MAX_SCAN_TEXT:
        return None
    return _count(text.count("\n") + (1 if text and not text.endswith("\n") else 0))


def _content_lines(content):
    """Claude tool_result content: a string or a list of text blocks. Images are not output lines."""
    if isinstance(content, str):
        return _count_lines(content)
    if not isinstance(content, list) or len(content) > 1000:
        return None
    total = 0
    for block in content:
        if not isinstance(block, dict):
            return None
        if block.get("type") == "text":
            lines = _count_lines(block.get("text"))
            if lines is None:
                return None
            total += lines
    return _count(total)


def _diff_counts(text):
    """(added, removed) from a unified diff, or None unless every hunk is complete and consistent."""
    if not isinstance(text, str) or len(text) > _MAX_SCAN_TEXT:
        return None
    added = removed = old = new = hunks = 0
    for line in text.split("\n"):
        if old > 0 or new > 0:
            if line.startswith("\\"):
                continue
            if line.startswith("+"):
                new, added = new - 1, added + 1
            elif line.startswith("-"):
                old, removed = old - 1, removed + 1
            elif line.startswith(" ") or line == "":
                old, new = old - 1, new - 1
            else:
                return None
            if old < 0 or new < 0:
                return None
            continue
        if line.startswith("\\"):
            continue
        match = _HUNK.match(line)
        if match:
            hunks += 1
            old = int(match[1]) if match[1] is not None else 1
            new = int(match[2]) if match[2] is not None else 1
            if old > _MAX_COUNT or new > _MAX_COUNT:
                return None
    if old or new or not hunks:
        return None
    return (added, removed) if _count(added) is not None and _count(removed) is not None else None


def _patch_counts(patch):
    """Claude structuredPatch: hunks whose lines start with "+", "-" or " "."""
    if not isinstance(patch, list) or len(patch) > 10_000:
        return None
    added = removed = 0
    for hunk in patch:
        lines = hunk.get("lines") if isinstance(hunk, dict) else None
        if not isinstance(lines, list):
            return None
        for line in lines:
            if not isinstance(line, str):
                return None
            added += line.startswith("+")
            removed += line.startswith("-")
    return (added, removed) if _count(added) is not None and _count(removed) is not None else None


def _text_counts(old, new):
    """Line changes for one exact Claude replacement. Bounded, because the diff is quadratic."""
    if not isinstance(old, str) or not isinstance(new, str) or len(old) + len(new) > 400_000:
        return None
    a, b = old.splitlines(), new.splitlines()
    if len(a) + len(b) > 2000:
        return None
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            removed, added = removed + i2 - i1, added + j2 - j1
    return added, removed


def _tokens(command):
    if not isinstance(command, str) or not command or len(command) > 8192 or "\0" in command:
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=_PUNCT)
    lexer.whitespace, lexer.whitespace_split = " \t\r", True
    try:
        return list(itertools.islice(lexer, 2000))
    except ValueError:
        return None


def _segments(tokens):
    """Simple commands with their output redirection targets. Stops after a here-document."""
    segments, words, outputs, pending, heredoc = [], [], [], None, False
    for token in tokens:
        if token and all(char in _PUNCT for char in token):
            if "<" in token or ">" in token:
                if words and words[-1].isdigit():
                    words.pop()  # 2>&1
                if token.startswith("<<") and not token.startswith("<<<"):
                    heredoc = True
                pending = "out" if ">" in token else "in"
                continue
            if words or outputs:
                segments.append((words, outputs))
            words, outputs, pending = [], [], None
            if heredoc:
                return segments
            continue
        if pending:
            if pending == "out" and not token.isdigit() and token != "/dev/null":
                outputs.append(token)
            pending = None
            continue
        words.append(token)
    if words or outputs:
        segments.append((words, outputs))
    return segments


def _prog(word):
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _positionals(args, values=()):
    result, skip, ended = [], False, False
    for arg in args:
        if skip:
            skip = False
        elif not ended and arg == "--":
            ended = True
        elif not ended and arg.startswith("-") and len(arg) > 1:
            skip = arg in values
        else:
            result.append(arg)
    return result


def _last_target(items, bare=False):
    for item in reversed(items):
        target = _safe_target(item, bare=bare)
        if target:
            return target
    return ""


def _strip(words):
    """Words from the program on, without assignments, shell keywords and wrappers such as env."""
    index = 0
    while index < len(words):
        word = words[index]
        if _ASSIGN.match(word) or word in _KEYWORDS:
            index += 1
            continue
        if word in _HEADERS:
            return []
        prefix = _prog(word)
        if prefix not in _PREFIXES:
            break
        index += 1
        if prefix == "command" and index < len(words) and words[index] in ("-v", "-V"):
            return []  # a lookup, nothing runs
        while index < len(words) and (words[index].startswith("-") or _ASSIGN.match(words[index])):
            index += 1
        if prefix == "timeout" and index < len(words):
            index += 1
    return words[index:]


def _rank(found, words):
    title, target = found
    if title != "Run command":
        return _RANKS.get(title, 1)
    rest = _strip(words)
    if rest and _prog(rest[0]) in _HELPERS:
        return 0
    return 2 if target else 1


def _shell(command, depth):
    # Keep the outer quotes in zsh -lc '...'. _segments stops at the heredoc
    # header. A quote in the body can break lexing, so retry just that header.
    tokens = _tokens(command)
    if tokens is None and len(command) <= 8192:
        match = re.search(r"(?<!<)<<(?!<)", command)
        end = command.find("\n", match.end()) if match else -1
        if end >= 0:
            tokens = _tokens(command[:end])
    if tokens is None:
        return "Run command", ""
    best, best_rank = None, -1
    for words, outputs in _segments(tokens):
        found = _classify(words, outputs, depth)
        if found:
            rank = _rank(found, words)
            if rank > best_rank:
                best, best_rank = found, rank
    return best


def _search_place(prog, args):
    """Where a search ran. The pattern may be private, so any doubt about the options drops the target."""
    values = "efABCm" + ("gtTMjrEd" if prog == "rg" else "dD")
    places, given, skip, ended = [], False, False, False
    for arg in args:
        if skip:
            skip = False
        elif ended or arg == "-" or not arg.startswith("-"):
            places.append(arg)
        elif arg == "--":
            ended = True
        elif arg.startswith("--"):
            name, eq, _ = arg[2:].partition("=")
            if name in ("regexp", "file"):
                given, skip = True, not eq
            elif name in _SEARCH_VALUES:
                skip = not eq
            elif not eq and name not in _SEARCH_FLAGS:
                return ""  # an unknown option may take the next word as its value
        else:
            for i, char in enumerate(arg[1:], 1):
                if char in values:
                    given = given or char in "ef"
                    skip = i == len(arg) - 1
                    break
    return _last_target(places if given else places[1:], bare=True)


def _classify(words, outputs, depth):
    """(title, target) for one simple command, None for navigation such as cd."""
    words = _strip(words)
    if not words:
        return None
    prog, args = _prog(words[0]), words[1:]
    pos = _positionals(args)
    if prog in _SKIP:
        return None
    if depth > 3:
        return "Run command", ""
    if prog in _HELPERS and not (outputs and prog in ("echo", "printf", "print")):
        # Their arguments are text or tests, never a target.
        return "Run command", prog if prog in _KNOWN else ""
    if prog in _SHELLS:
        for i, arg in enumerate(args):
            if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
                inner = args[i + 1] if i + 1 < len(args) else None
                return (_shell(inner, depth + 1) if inner else None) or ("Run command", "")
        return "Run command", _last_target(pos[:1])
    if outputs and prog in ("cat", "echo", "printf"):
        return "Write", _last_target(outputs)
    if prog == "tee":
        return "Write", _last_target(pos[:1])
    if prog in ("sed", "perl"):
        if any(arg.startswith("-i") or arg == "--in-place" or (prog == "perl" and arg.startswith("-p") and "i" in arg)
               for arg in args):
            files = _positionals(args, ("-e", "-f"))
            return "Edit", _last_target(files[-1:] if prog == "perl" or "-e" in args else files[1:])
        if prog == "sed":
            return "Read", _last_target(pos[1:] if "-e" not in args else pos)
        return "Run command", "perl"
    if prog == "awk":
        return "Read", _last_target(_positionals(args, ("-F", "-v", "-f"))[1:])
    if prog in _READERS:
        return "Read", _last_target(_positionals(args, ("-n", "-c")))
    if prog in _SEARCHERS:
        if "--files" in args:
            return "List", ""
        return "Search", _search_place(prog, args)
    if prog in _LISTERS:
        # fd takes the search pattern first, so it gets no target.
        return "List", "" if prog == "fd" else _last_target(pos[:1] if prog == "find" else pos, bare=True)
    if prog == "git":
        sub = _positionals(args, ("-C", "-c", "--git-dir", "--work-tree"))[:1]
        sub = sub[0] if sub else ""
        if sub == "grep":
            return "Search", ""
        if sub in ("ls-files", "ls-tree"):
            return "List", ""
        return "Git", sub if sub in _GIT_SUBS else ""
    if prog in _TEST_TOOLS:
        return "Run tests", prog
    if prog == "playwright" and pos[:1] == ["test"]:
        return "Run tests", prog
    if prog in _LINTERS:
        return "Lint", prog
    if prog == "tsc":
        return "Build", prog
    if re.fullmatch(r"python[\d.]*|py", prog):
        if "-m" in args:
            module = args[args.index("-m") + 1] if args.index("-m") + 1 < len(args) else ""
            if module in ("pytest", "unittest", "nose2", "tox", "nox"):
                return "Run tests", module
            if module in ("pip", "pip3"):
                return "Install", "pip"
            if module in _LINTERS:
                return "Lint", module
            if module == "build":
                return "Build", "python"
            return "Run command", _safe_ident(module)
        if "-c" in args:
            return "Run command", "python"
        return "Run command", _last_target(_positionals(args, ("-W", "-X"))[:1]) or "python"
    if prog in _INTERPRETERS:
        if any(arg in ("-e", "--eval", "-p", "--print") or arg.startswith(("--eval=", "--print="))
               or (prog == "php" and arg == "-r") for arg in args):
            return "Run command", prog
        script = _positionals(args, ("-r", "--require", "--import", "--loader", "-I", "-C"))[:1]
        return "Run command", _last_target(script) or prog
    if prog in _PACKAGERS:
        sub = pos[0] if pos else ""
        script = pos[1] if sub in ("run", "run-script") and len(pos) > 1 else sub
        if script in ("test", "t") or script.startswith("test:"):
            return "Run tests", prog
        if sub in ("install", "i", "ci", "add"):
            return "Install", prog
        if script == "build" or script.startswith("build:"):
            return "Build", prog
        if script == "lint" or script.startswith("lint:"):
            return "Lint", prog
        if sub in ("exec", "dlx", "x") and len(pos) > 1:
            return _classify(args[args.index(sub) + 1:], [], depth + 1) or ("Run command", "")
        if prog in ("yarn", "pnpm", "bun") and sub in _TEST_TOOLS:
            return "Run tests", sub
        return "Run command", ""
    if prog in _RUNNERS:
        return _classify(pos, [], depth + 1) or ("Run command", "")
    if prog in _RUN_TOOLS and pos[:1] == ["run"]:
        return _classify(args[args.index("run") + 1:], [], depth + 1) or ("Run command", "")
    if prog in _RUN_TOOLS and (pos[:2] == ["pip", "install"] or pos[:1] in (["add"], ["sync"], ["install"])):
        return "Install", prog
    if prog in _BUILDERS:
        sub = pos[0] if pos else ""
        if sub == "test" or (prog == "xcodebuild" and "test" in pos):
            return "Run tests", prog
        if sub in ("build", "check") or (prog == "xcodebuild" and not pos):
            return "Build", prog
        return "Run command", ""
    if prog in ("make", "gmake", "just"):
        return ("Run tests", prog) if pos[:1] in (["test"], ["tests"], ["check"]) else ("Build", prog)
    if prog in _INSTALLERS and pos[:1] in (["install"], ["add"]):
        return "Install", prog
    if prog in ("curl", "wget", "http"):
        return "Fetch", ""
    if prog == "apply_patch":
        return "Edit", ""
    if prog == "touch":
        return "Write", _last_target(pos)
    if prog == "mkdir":
        return "Create folder", _last_target(pos, bare=True)
    if prog in ("rm", "rmdir", "unlink", "trash"):
        return "Delete", _last_target(pos)
    if prog in ("mv", "cp"):
        return ("Move" if prog == "mv" else "Copy"), _last_target(pos[:1])
    if prog in _KNOWN:
        return "Run command", prog
    # Unknown programs, including shell variables, can take arbitrary private arguments.
    return "Run command", ""


# Common tools may be named. An unknown program could be private, so its name stays hidden.
_KNOWN = frozenset("""awk caffeinate chmod codesign date defaults df diff docker du ffmpeg ffprobe file gh hdiutil jq kill
                   launchctl lsof magick mdfind open osascript perl pgrep plutil ps rsync scp sed shasum sips sort sqlite3
                   ssh stat swift swiftc sw_vers systemctl tar textutil uname unzip wc which xattr xcrun zip""".split())


def _command_fact(command):
    if isinstance(command, list):
        if not command or len(command) > 200 or not all(isinstance(word, str) and len(word) <= 8192
                                                       for word in command):
            return {"title": "Run command"}
        found = _classify(list(command), [], 0)
    elif isinstance(command, str) and command.strip():
        found = _shell(command, 0)
    else:
        return {"title": "Shell"}
    title, target = found or ("Run command", "")
    return {"title": title, "target": target} if target else {"title": title}


def _change_kind(change):
    kind = change.get("kind")
    if isinstance(kind, dict):
        kind = kind.get("type")
    return kind if kind in ("add", "update", "delete") else None


def _change_counts(change):
    diff = change.get("diff")
    counts = _diff_counts(diff)
    if counts or not isinstance(diff, str) or "@@" in diff:
        return counts
    # A Codex add or delete can carry the whole file content instead of hunks.
    lines = _count_lines(diff)
    kind = _change_kind(change)
    if lines is None or kind not in ("add", "delete"):
        return None
    return (lines, 0) if kind == "add" else (0, lines)


def _changes_fact(changes, *, counts):
    if not isinstance(changes, list) or not changes or len(changes) > 500:
        return None
    if not all(isinstance(change, dict) and isinstance(change.get("path"), str) for change in changes):
        return {"title": "Edit"}
    kinds = {_change_kind(change) for change in changes}
    fact = {"title": "Write" if kinds == {"add"} else "Delete" if kinds == {"delete"} else "Edit"}
    target = _safe_target(changes[0]["path"]) if len(changes) == 1 else f"{len(changes)} files"
    if target:
        fact["target"] = target
    if counts:
        found = [_change_counts(change) for change in changes]
        if all(found):
            added, removed = sum(a for a, _ in found), sum(r for _, r in found)
            if _count(added) is not None and _count(removed) is not None:
                fact["added"], fact["removed"] = added, removed
    return fact


def _claude_start(name, data):
    """(fact, pending): pending holds only integers that count once the tool really succeeded."""
    data = data if isinstance(data, dict) else {}
    if not isinstance(name, str):
        return {"title": "Tool"}, None
    if name == "Bash":
        return _command_fact(data.get("command")), None
    if name in ("Read", "NotebookRead", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        fact = {"title": "Read" if name in ("Read", "NotebookRead") else "Write" if name == "Write" else "Edit"}
        path = data.get("file_path") if "file_path" in data else data.get("notebook_path")
        target = _safe_target(path)
        if target:
            fact["target"] = target
        pending = None
        if name == "Edit" and data.get("replace_all") is not True:
            pending = _text_counts(data.get("old_string"), data.get("new_string"))
        elif name == "MultiEdit" and isinstance(data.get("edits"), list) and 0 < len(data["edits"]) <= 50:
            found = [_text_counts(edit.get("old_string"), edit.get("new_string"))
                     if isinstance(edit, dict) and edit.get("replace_all") is not True else None
                     for edit in data["edits"]]
            if all(found):
                pending = sum(a for a, _ in found), sum(r for _, r in found)
        elif name == "Write":
            lines = _count_lines(data.get("content"))
            pending = ("create", lines) if lines is not None else None
        return fact, pending
    simple = {"Grep": "Search", "Glob": "List", "LS": "List", "WebSearch": "Web search", "WebFetch": "Fetch",
              "Agent": "Subagent", "Task": "Subagent", "BashOutput": "Shell", "KillShell": "Shell",
              "KillBash": "Shell"}
    if name in simple:
        fact = {"title": simple[name]}
        if name == "LS":
            target = _safe_target(data.get("path"), bare=True)
            if target:
                fact["target"] = target
        return fact, None
    if isinstance(name, str) and name.startswith("mcp__"):
        tool = _safe_ident(name.rsplit("__", 1)[-1])
        return ({"title": "Tool", "target": tool} if tool else {"title": "Tool"}), None
    return {"title": "Tool"}, None


def _codex_command(item):
    """Prefer a structured action from Codex. Its query and command are never targets."""
    fallback = _command_fact(item.get("command"))
    actions = item.get("command_actions", item.get("commandActions"))
    if not isinstance(actions, list) or not actions or len(actions) > 200:
        return fallback
    names = {"read": "Read", "listFiles": "List", "search": "Search"}
    # A mixed shell script may also build, test or modify files.
    if fallback["title"] not in ("Shell", "Run command", "List", "Read", "Search"):
        return fallback
    best = None
    for action in actions:
        if not isinstance(action, dict) or not isinstance(action.get("type"), str):
            continue
        title = names.get(action["type"])
        if not title:
            continue
        target = _safe_target(action.get("path"), bare=True)
        if not best or (target and "target" not in best) or (title == "Read" and target):
            best = {"title": title}
            if target:
                best["target"] = target
        if title == "Read" and target:
            break
    return best or fallback


CODEX_TOOLS = {"commandExecution": "command_execution", "fileChange": "file_change", "mcpToolCall": "mcp_tool_call",
               "webSearch": "web_search", "collabAgentToolCall": "collab_tool_call", "dynamicToolCall": "dynamic_tool_call"}


def codex_tool(item):
    result = {"type": CODEX_TOOLS[item["type"]], "id": item.get("id"), "status": item.get("status")}
    if item["type"] == "commandExecution":
        result.update(command=item.get("command"), exit_code=item.get("exitCode"),
                      aggregated_output=item.get("aggregatedOutput"))
        actions = item.get("commandActions")
        if isinstance(actions, list) and len(actions) <= 200:
            result["command_actions"] = [{"type": a.get("type"), "path": a.get("path")}
                                         for a in actions if isinstance(a, dict)]
    elif item["type"] in ("mcpToolCall", "dynamicToolCall"):
        result["tool"] = item.get("tool")
        if item.get("success") is False or item.get("error"):
            result["status"] = "failed"
    elif item["type"] == "fileChange":
        changes = item.get("changes")
        if isinstance(changes, list):
            result["changes"] = [{"path": change.get("path"), "diff": change.get("diff"),
                                  "kind": _change_kind(change)}
                                 for change in changes if isinstance(change, dict)]
    elif item["type"] == "collabAgentToolCall":
        # Keep only safe completion summaries. Never forward the prompt or raw provider objects.
        receivers, states = item.get("receiverThreadIds"), item.get("agentsStates")
        result["tool"] = item.get("tool") if isinstance(item.get("tool"), str) else None
        result["receiver_thread_ids"] = ([r for r in receivers[:32] if isinstance(r, str)]
                                         if isinstance(receivers, list) else [])
        result["agents_states"] = ({k: codex_state(v)
                                    for k, v in list(states.items())[:64] if isinstance(k, str)}
                                   if isinstance(states, dict) else {})
    return result


def _codex_start(kind, item):
    if kind == "command_execution":
        return _codex_command(item)
    if kind == "file_change":
        return _changes_fact(item.get("changes"), counts=False) or {"title": "Edit"}
    if kind in ("mcp_tool_call", "dynamic_tool_call"):
        tool = _safe_ident(item.get("tool"))
        return {"title": "Tool", "target": tool} if tool else {"title": "Tool"}
    return {"title": "Web search" if kind == "web_search" else "Subagent" if kind == "collab_tool_call" else "Tool"}


def _complete_claude(row, result, meta):
    fact = row["_fact"]
    is_error = result.get("is_error")
    fact["status"] = "error" if is_error is True else "done" if is_error is None or is_error is False else "unknown"
    if fact["status"] != "done":
        return
    title, pending = fact.get("title"), row.pop("_pending", None)
    meta = meta if isinstance(meta, dict) else {}
    if title in _OUTPUT_TITLES:
        info = meta.get("file") if title == "Read" else None
        lines = _count(info.get("numLines")) if isinstance(info, dict) else None
        if lines is None:
            lines = _content_lines(result.get("content"))
        if lines is not None:
            fact["lines"] = lines
    elif title in ("Edit", "Write"):
        counts = None
        if title == "Write" and meta.get("type") == "create" and pending and pending[0] == "create":
            counts = (pending[1], 0)
        elif "structuredPatch" in meta and not (title == "Write" and meta.get("type") == "create"):
            counts = _patch_counts(meta["structuredPatch"])
        elif title == "Edit" and pending and pending[0] != "create":
            counts = pending
        if counts:
            fact["added"], fact["removed"] = counts


def empty_search(item):
    """Exit 1 is the no-match result only for one unambiguous search command."""
    code = item.get("exit_code", item.get("exitCode"))
    if (item.get("type") not in ("command_execution", "commandExecution")
            or type(code) is not int or code != 1
            or item.get("status") not in (None, "completed", "failed", "success")
            or item.get("aggregated_output", item.get("aggregatedOutput")) != ""
            or item.get("error") or item.get("stderr")):
        return False
    cmd = item.get("command")
    words = _tokens(cmd) if isinstance(cmd, str) else cmd
    if not isinstance(words, list) or not words or not all(isinstance(w, str) for w in words):
        return False
    if len(words) == 3 and _prog(words[0]) in ("bash", "zsh", "sh") and words[1] in ("-c", "-lc"):
        words = _tokens(words[2])
    return bool(words and 1 < len(words) < 2000 and _prog(words[0]) in ("rg", "grep", "egrep", "fgrep")
                and not any(w in ("--files", "--help", "--version") or "$(" in w or "`" in w or
                            (w and all(c in _PUNCT for c in w)) for w in words))


def _complete_codex(row, item):
    fact, kind = row["_fact"], item.get("type")
    status = item.get("status")
    code = item.get("exit_code", item.get("exitCode"))
    if status == "declined":
        fact["blocked"] = True
    elif kind == "command_execution" and type(code) is int and 0 < abs(code) <= 255:
        fact["exit_code"] = code
    if empty_search(item):
        fact["status"] = "done"
        fact.pop("exit_code", None)
    elif status in ("failed", "declined", "error", "errored") or (type(code) is int and code != 0):
        fact["status"] = "error"
    elif kind == "mcp_tool_call" and item.get("error") not in (None, "", {}):
        fact["status"] = "error"
    elif status in (None, "completed", "success"):
        fact["status"] = "done"
    else:
        fact["status"] = "unknown"
    if kind == "command_execution":
        if item.get("command_actions") or item.get("commandActions") or (
                item.get("command") and fact.get("title") in ("Shell", "Run command") and not fact.get("target")):
            updated = _codex_command(item)
            if updated["title"] not in ("Shell", "Run command") or updated.get("target"):
                fact.pop("target", None)
                fact.update(updated)
        lines = _count_lines(item.get("aggregated_output", item.get("aggregatedOutput")))
        if lines is not None and fact.get("title") in _OUTPUT_TITLES:
            fact["lines"] = lines
    elif kind == "file_change":
        found = _changes_fact(item.get("changes"), counts=fact["status"] == "done")
        if found:
            fact.pop("added", None), fact.pop("removed", None), fact.pop("target", None)
            fact.update(found)


def _public_fact(fact):
    if not isinstance(fact, dict):
        return {}
    result = {}
    if fact.get("title") in _TITLES:
        result["title"] = fact["title"]
    if isinstance(fact.get("target"), str) and 0 < len(fact["target"]) <= 120:
        result["target"] = fact["target"]
    for key in ("added", "removed", "lines"):
        if _count(fact.get(key)) is not None:
            result[key] = fact[key]
    if fact.get("status") in _STATUSES:
        result["status"] = fact["status"]
    if fact.get("blocked") is True and result.get("status") == "error":
        result["blocked"] = True
    elif result.get("status") == "error" and type(fact.get("exit_code")) is int and 0 < abs(fact["exit_code"]) <= 255:
        result["exit_code"] = fact["exit_code"]
    return result


def action_facts(chat_id):
    """{request_id: [fact, ...]} aligned with activity_snapshot labels. Only for the local desktop."""
    with _LOCK:
        facts = {}
        for entry in _ACTIONS:
            if entry["chat_id"] == chat_id:
                facts.setdefault(entry["request_id"], []).append(_public_fact(entry.get("_fact")))
        return facts


# A shell may outlive its launch acknowledgement or the activity deque. Keep a separate,
# bounded record of provider events, never a PID, provider output or a raw command line.
# For a background command it also keeps the path of the output file named by the CLI.
_PROCESSES = OrderedDict()
_PROCESS_IDS = itertools.count(1)
_MAX_PROCESSES = 150
_PROCESS_FIELDS = ("id", "request_id", "created_at", "finished_at", "status", "command", "title", "target",
                   "exit_code", "completion_only")
_SHELL_TASKS = ("local_bash", "bash", "shell", "remote_bash", "powershell", "local_shell")
_PS_TOOLS = {"get-childitem": "List", "get-content": "Read", "select-string": "Search"}
_PS_WRAPPER = re.compile(
    r"""(?i)["']?(?:[a-z]:[\\/][\w .\\/()-]+[\\/])?(?:powershell|pwsh)(?:\.exe)?["']?"""
    r"(?: +-(?:NoLogo|NoProfile|NonInteractive))* +-(?:Command|c) +(.+)")
_SIMPLE_RUN = re.compile(
    r"pwd|sleep [0-9]{1,6}(?:\.[0-9]{1,3})?|git (?:status|diff|log|show|branch|ls-files|rev-parse)"
    r"(?: +(?:--(?:short|branch|stat|name-only|name-status|oneline|cached|staged|porcelain|show-toplevel)"
    r"|-[sb]|-[0-9]{1,4}|HEAD))*|(?:npm|pnpm|yarn) (?:run )?(?:test|build|lint|dev|start)"
    r"|(?:cargo|go|swift|make) (?:test|build|check)|rg --files|python[\d.]* -m http\.server [0-9]{1,5}")
_PROCESS_ERRORS = ("failed", "error", "errored", "declined", "interrupted", "stopped", "cancelled", "canceled", "killed")


def processes(chat_id):
    """Newest first. Only the local, chat-scoped view may read these previews."""
    with _LOCK:
        return [{k: row[k] for k in _PROCESS_FIELDS}
                for (chat, _, _), row in reversed(_PROCESSES.items()) if chat == chat_id]


_OUTPUT_TAIL = 8192
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
# Unlike _SENSITIVE this allows "frame=12", file names and ruled lines, which progress output is made of.
_OUTPUT_SECRET = re.compile(
    r"secret|passw|passphrase|heslo|token|credential|api[-_ ]?key|private[-_ ]?key|authorization|bearer|cookie|"
    r"keychain|\bpwd\b|key[\"']?\s*[=:]|\b(?:sk[-_]|gh[pousr]_|github_pat_|AKIA|xox[baprs]-|eyJ)|://[^/\s]*@|"
    r"(?=[a-z_+-]*[0-9])(?=[0-9_+-]*[a-z])[a-z0-9_+-]{32,}", re.I)


def _output_path(meta):
    """Only the file the CLI itself reports for this task, never a path found in text."""
    task, path = meta.get("backgroundTaskId"), meta.get("backgroundOutputPath")
    if (not isinstance(task, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", task)
            or not isinstance(path, str) or len(path) > 1024 or not os.path.isabs(path)):
        return None
    parts = PurePath(path).parts
    return path if ".." not in parts and parts[-2:] == ("tasks", task + ".output") else None


def _output_tail(path):
    """The last complete view of a command's output: one short line and the age of the last write."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or hasattr(os, "getuid") and info.st_uid != os.getuid():
            return None
        start = max(0, info.st_size - _OUTPUT_TAIL)
        os.lseek(fd, start, os.SEEK_SET)
        data = os.read(fd, _OUTPUT_TAIL)
    except OSError:
        return None
    finally:
        os.close(fd)
    # A progress bar redraws one line with carriage returns.
    lines = re.split(r"[\r\n]+", _ESCAPES.sub("", data.decode("utf-8", "replace")))
    if start:
        # The first line may have lost the name that marks its value as a secret.
        lines = lines[1:]
    lines = [text for line in lines
             if (text := " ".join("".join(c if c.isprintable() else " " for c in line).split()))]
    result = {"output": "", "age_s": max(0, int(time.time_ns() / 1e9 - info.st_mtime))}
    if not lines:
        return dict(result, hidden=True) if data.strip() else result
    # A label such as "Password:" can stand on the line above its value.
    if any(_OUTPUT_SECRET.search(line) for line in lines[-2:]):
        return dict(result, hidden=True)
    return dict(result, output=lines[-1] if len(lines[-1]) <= 160 else lines[-1][:159] + "…")


def command_output(chat_id, rid):
    """Background commands still running in this turn. Desktop only. Read on demand, never stored."""
    with _LOCK:
        rows = [(row["id"], row["_label"] or row["command"] or row["title"], row["_output"])
                for (chat, request, _), row in _PROCESSES.items()
                if chat == chat_id and request == rid and row["status"] == "running" and row["_output"]]
    result = []
    for key, label, path in reversed(rows):
        if (tail := _output_tail(path)) is not None:
            result.insert(0, dict(tail, id=key, label=label))
            if len(result) == 3:
                break
    return result


def _process_path(word):
    # No expressions, providers (Env:, Variable:), network shares or hidden/sensitive components.
    path = word.replace("\\", "/").removeprefix("$HOME/").removeprefix("./")
    if path == ".":
        return True
    path = re.sub(r"^(?:[a-zA-Z]:)?/(?!/)", "", path)
    return bool(path and len(path) <= workspace.MAX_PATH and re.fullmatch(r"[\w./ -]+", path)
                and all(workspace._allowed(part) for part in path.rstrip("/").split("/")))


def _powershell_preview(command, tool):
    # Only explicit path switches are safe on Select-String. Its first positional is a query.
    if tool == "select-string":
        match = re.fullmatch(r"""(?i)(Select-String +-(?:LiteralPath|Path) +("[^"]+"|'[^']+'|[^ ]+))"""
                             r"(?: +-Pattern +.+)?", command)
        if match and _process_path(match[2].strip("'\"")):
            return match[1]
        return ""
    try:
        words = shlex.split(command, posix=False)[1:]
    except ValueError:
        return ""
    flags = ("-file", "-directory", "-recurse", "-force", "-name") if tool == "get-childitem" else ("-raw",)
    paths = False
    words = iter(words)
    for arg in words:
        option = arg.lower()
        if option in flags:
            continue
        if option in ("-path", "-literalpath"):
            arg = next(words, "")
        elif option == "-encoding" and tool == "get-content":
            if next(words, "").lower() not in ("utf8", "utf8bom", "unicode", "ascii", "default"):
                return ""
            continue
        elif option in ("-exclude", "-include", "-filter") and tool == "get-childitem":
            pattern = next(words, "")
            if not re.fullmatch(r"\*\.[a-zA-Z0-9]{1,8}", pattern) or not workspace._allowed(pattern):
                return ""
            continue
        elif option.startswith("-"):
            return ""
        if paths or not all(_process_path(part.strip("'\"")) for part in arg.split(",")):
            return ""
        paths = True
    return command


def _simple_preview(command):
    if re.match(r"^(?:[\w./~+-]+/)?(?:bash|zsh|sh) ", command):
        try:
            parts = shlex.split(command)
        except ValueError:
            return ""
        if len(parts) != 3 or parts[1] not in ("-c", "-lc", "-cl") or _SENSITIVE.search(parts[2]):
            return ""
        command = parts[2]
    if _SIMPLE_RUN.fullmatch(command):
        return command
    if re.fullmatch(r"node +[\w./-]+\.[cm]?js", command):
        return command if _process_path(command.split()[1]) else ""
    match = re.fullmatch(r"(?:pytest|python[\d.]*(?: -B)? -m (?:unittest|pytest))((?: +[\w./-]+)*)", command)
    if match:
        # Test selectors may carry queries and arbitrary user arguments. Only test names and paths.
        for arg in match[1].split():
            if not re.fullmatch(r"-[qv]+|--(?:verbose|quiet)|discover", arg) and not (
                    re.fullmatch(r"(?:(?:tests?/)?test_[\w.]+|tests?(?:[./][\w./]+)?)", arg) and _process_path(arg)):
                return ""
        return command
    if re.fullmatch(r"(?:ls|cat|head|tail|wc|stat)(?: +[\w./-]+)*", command):
        for word in command.split()[1:]:
            if word.startswith("-"):
                if not re.fullmatch(r"-[laFhncrst]+", word):
                    return ""
            elif not _process_path(word):
                return ""
        return command
    return ""


def _process_info(data, fact):
    title = fact.get("title", "Shell")
    target = _safe_target(fact.get("target"), bare=True) if title != "Run command" else ""
    command = data.get("command")
    if command in (None, ""):
        # Codex may supply only a structured read/search action, including its filtered basename.
        return "", title, target
    if isinstance(command, list):
        if not command or len(command) > 100 or not all(isinstance(s, str) and len(s) <= 2048 for s in command):
            return "", title, ""
        command = " ".join(command) if _prog(command[0]) in ("pwsh", "powershell") else shlex.join(command)
    if not isinstance(command, str) or len(command) > 2048 or not command.isprintable() or _SENSITIVE.search(command):
        return "", title, ""
    wrapper = _PS_WRAPPER.fullmatch(command)
    if wrapper:
        command = wrapper[1]
        if command[0] in ("'", '"') and command[-1] == command[0]:
            command = command[1:-1]
    tool = command.partition(" ")[0].lower()
    if tool in _PS_TOOLS:
        return _powershell_preview(command, tool), _PS_TOOLS[tool], ""
    # The sidebar is always visible. Do not copy arbitrary arguments, search terms, inline
    # scripts, log messages or compound commands from the opt-in desktop disclosure.
    return _simple_preview(command), title, target


def _process_label(value):
    text = " ".join(value.split()) if isinstance(value, str) and len(value) <= 300 else ""
    return text[:120] if text.isprintable() and not _SENSITIVE.search(text) else ""


def _process_add(chat, rid, key, data, fact, created, *, completion_only=False):
    if not key or not isinstance(chat, str) or not chat or (chat, rid, key) in _PROCESSES:
        return
    data = data if isinstance(data, dict) else {}
    preview, title, target = _process_info(data, fact)
    if len(_PROCESSES) >= _MAX_PROCESSES:
        # A long-running shell should survive a burst of short commands in another chat.
        old = next((k for k, r in _PROCESSES.items() if r["status"] != "running"), next(iter(_PROCESSES)))
        del _PROCESSES[old]
    _PROCESSES[chat, rid, key] = {
        "id": f"process-{next(_PROCESS_IDS)}", "request_id": rid, "created_at": created, "finished_at": None,
        "command": preview, "title": title, "target": target, "status": "running", "exit_code": None,
        "_started": time.monotonic(), "completion_only": completion_only, "_background": data.get("run_in_background") is True, "_task": None,
        "_label": _process_label(data.get("description")), "_output": None}


def _process_finish(row, data, *, error=False, success=False):
    if not row or row["finished_at"] is not None:
        return
    code = data.get("exit_code", data.get("exitCode"))
    if type(code) is not int or not -(2 ** 31) <= code < 2 ** 32:
        code = None
    status = data.get("status")
    if not error and empty_search(data):
        state = "done"
    elif error or code or status in _PROCESS_ERRORS:
        state = "error"
    elif status in ("completed", "success") or (status is None and (code == 0 or success)):
        state = "done"
    else:
        state = "unknown"
    row.update(status=state, exit_code=code, finished_at=max(row["created_at"], time.time_ns() // 1_000_000))


def _codex_process_end(chat, rid, key, item):
    if not key or not isinstance(chat, str) or not chat:
        return
    row = _PROCESSES.get((chat, rid, key))
    if not row:
        _process_add(chat, rid, key, item, _codex_command(item), time.time_ns() // 1_000_000, completion_only=True)
        row = _PROCESSES[chat, rid, key]
    elif row["finished_at"] is None and not row["command"] and (
            item.get("command") or item.get("command_actions") or item.get("commandActions")):
        row["command"], row["title"], row["target"] = _process_info(item, _codex_command(item))
    _process_finish(row, item)


def _claude_process_result(chat, rid, key, result, meta):
    row = _PROCESSES.get((chat, rid, key))
    if not row or row["status"] != "running":
        return
    meta = meta if isinstance(meta, dict) else {}
    failed = result.get("is_error") is True or meta.get("interrupted") is True
    task = _tool_key("claude", meta.get("backgroundTaskId") or meta.get("background_task_id"))
    if (task or meta.get("status") == "async_launched" or meta.get("backgroundedByUser") is True
            or meta.get("backgroundedByAssistant") is True):
        row["_background"] = True
        row["_task"] = row["_task"] or task
        row["_output"] = row["_output"] or _output_path(meta)
    # A background tool_result acknowledges the launch, not completion of the command.
    if row["_background"] and not failed and meta.get("status") not in _PROCESS_ERRORS:
        return
    success = result.get("is_error") is False or ("is_error" not in result and "content" in result)
    _process_finish(row, meta, error=failed, success=success)


def _claude_process_task(chat, rid, event):
    if event.get("task_type") not in (*_SHELL_TASKS, None):
        return
    key = _tool_key("claude", event.get("tool_use_id"))
    task = _tool_key("claude", event.get("task_id"))
    row = _PROCESSES.get((chat, rid, key))
    if not key and task:
        matches = [r for (c, req, _), r in _PROCESSES.items() if c == chat and req == rid and r["_task"] == task]
        row = matches[0] if len(matches) == 1 else None
    if not row or row["finished_at"] is not None or (task and row["_task"] and task != row["_task"]):
        return
    if event.get("subtype") == "task_started":
        row["_task"], row["_background"] = task or row["_task"], True
    elif event.get("status") in (*_PROCESS_ERRORS, "completed", "success"):
        _process_finish(row, event)


# Only public labels, explicit final answers and provider summaries belong on agent cards.
# Scope all provider identifiers to the owning chat and request.
_AGENTS = OrderedDict()
_MAX_AGENTS = 512
_MAX_RUN_AGENTS = 64
_AGENT_FIELDS = ("id", "request_id", "name", "status", "created_at", "finished_at", "summary", "summary_kind")
_AGENT_STATUSES = frozenset({"running", "done", "error", "stopped", "unknown"})
_AGENT_UNSAFE = re.compile(r"[\\/`$<>|;{}=~#@\x00-\x1f\x7f]")
_CODEX_AGENT_STATES = {"pendinginit": "running", "running": "running", "completed": "done", "errored": "error",
                       "error": "error", "failed": "error", "shutdown": "stopped", "interrupted": "stopped",
                       "notfound": "unknown"}
_CLAUDE_TASK_STATES = {"completed": "done", "failed": "error", "error": "error", "stopped": "stopped",
                       "killed": "stopped", "cancelled": "stopped", "canceled": "stopped"}


def subagents(chat_id, *, previews=False):
    """Keep the list lightweight. Only the selected agent needs the whole conversation."""
    with _LOCK:
        rows = []
        for row in _AGENTS.values():
            if row["_chat"] != chat_id:
                continue
            card = {k: row[k] for k in _AGENT_FIELDS}
            if previews and row["status"] == "running" and row["_entries"]:
                last = row["_entries"][-1]
                fact = _public_fact(last.get("_fact"))
                card["latest"] = last.get("note", "")[:240] or " ".join(
                    fact[k] for k in ("title", "target") if k in fact)
            rows.append(card)
        return rows


def _agent_snapshot(row, status):
    """Return only public messages, checklist steps and structured action facts."""
    entries = []
    for item in row["_entries"]:
        if "_fact" in item:
            fact = _public_fact(item["_fact"])
            if status != "running" and fact.get("status") == "running":
                fact["status"] = "unknown"
            entries.append(dict(fact=fact, started_at=item["started_at"], finished_at=item["finished_at"]))
        else:
            entries.append({"note": item["note"]})
    return {"entries": entries, "plan": [dict(step) for step in row.get("_plan", [])],
            "truncated": row.get("_truncated", False)}


def agent_activity(chat_id, agent_id, status=None):
    with _LOCK:
        for row in _AGENTS.values():
            if row["_chat"] == chat_id and row["id"] == agent_id:
                return _agent_snapshot(row, status or row["status"])


def _agent_append(row, entry):
    entries = row["_entries"]
    if len(entries) == entries.maxlen:
        row["_truncated"] = True
    entries.append(entry)


def _agent_plan(row, steps):
    row["_plan"] = [dict(text=label, status=s["status"]) for s in steps[:20]
                    if (label := agent_summary(s["text"]))]


def _agent_note(row, text, key=None):
    if not isinstance(text, str) or len(text) > 120000:
        return
    if key and any(e["_key"] == key for e in row["_entries"]):
        return
    note = agent_summary(text, checklist=True)
    if not note:
        return
    steps = _checklist(note)
    if steps:
        _agent_plan(row, _plan(steps, codex=True))
        note = _STEP.sub("", note).strip()
    if note and (not row["_entries"] or row["_entries"][-1].get("note") != note[:2000]):
        _agent_append(row, {"_key": key, "note": note[:2000]})


def _agent_action(row, key, item, *, codex=False, complete=False, meta=None):
    if not key:
        return
    event = next((e for e in reversed(row["_entries"]) if e["_key"] == key), None)
    if not event:
        if codex:
            fact, pending = _codex_start(item["type"], item), None
        elif not complete:
            fact, pending = _claude_start(item.get("name"), item.get("input"))
        else:
            return
        fact["status"] = "running"
        event = dict(_key=key, _fact=fact, _pending=pending, finished_at=None,
                     started_at=None if complete else time.time_ns() // 1_000_000)
        _agent_append(row, event)
    if complete and "_fact" in event and event["finished_at"] is None:
        if codex:
            _complete_codex(event, item)
        else:
            _complete_claude(event, item, meta)
        event["finished_at"] = time.time_ns() // 1_000_000


def _claude_child(chat_id, rid, event):
    row = _agent_find(chat_id, rid, _tool_key("claude", event.get("parent_tool_use_id")))
    if not row or row["status"] != "running":
        return
    msg = event.get("message")
    parts = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(parts, list):
        return
    for part in parts:
        if not isinstance(part, dict):
            continue
        if event.get("type") == "assistant":
            if part.get("type") == "text":
                _agent_note(row, part.get("text"))
            elif part.get("type") == "tool_use":
                if part.get("name") == "TodoWrite" and isinstance(part.get("input"), dict):
                    _agent_plan(row, _plan(part["input"].get("todos")))
                else:
                    _agent_action(row, _tool_key("claude", part.get("id")), part)
        elif event.get("type") == "user" and part.get("type") == "tool_result":
            _agent_action(row, _tool_key("claude", part.get("tool_use_id")), part, complete=True,
                          meta=event.get("tool_use_result") if len(parts) == 1 else None)


def _agent_restart(row):
    if row["summary"]:
        _agent_note(row, row["summary"])
    for entry in row["_entries"]:
        if entry.get("_fact", {}).get("status") == "running":
            entry["_fact"]["status"] = "unknown"
    row.update(status="running", finished_at=None, summary="", summary_kind="", _plan=[],
               created_at=time.time_ns() // 1_000_000)


def _agent_text(value, limit):
    if not isinstance(value, str) or len(value) > 4000:
        return ""
    text = " ".join(value.split())
    if not text or _SENSITIVE.search(text) or _AGENT_UNSAFE.search(text):
        return ""
    return text[:limit].rstrip()


def agent_name(value):
    """Public titles and task labels only. Never derive names from prompt text."""
    text = _agent_text(value, 96)
    return "" if _AGENT_PRIVATE.search(text) else text


_AGENT_PRIVATE = re.compile(
    r"(?i)\b(?:reasoning|chain.of.thought|system.prompt|developer.instructions|private.prompt|"
    r"tool.arguments|tool.use.id|parent.tool.use.id|agentid|api.token|access.key|"
    r"password|pin.code|passcode|ssh.key|BEGIN [A-Z ]*KEY)\b|[\x00-\x08\x0b-\x1f\x7f]"
    r"|[\u200b-\u200f\u202a-\u202e\u2066-\u2069]|[<>{}@~]|\$\(|\b[A-Z]:\\")
_AGENT_LINK = re.compile(r"\[([^\]\n]{1,250})\]\([^\n)]{1,2048}\)")
_AGENT_BLOCK = re.compile(r"(?im)-----BEGIN [^\n]*KEY-----|^[ \t]*(?:password|passphrase|api[ _-]?key|"
                          r"token|authorization|credential|secret|heslo)[ \t]*[:=][ \t]*$")


def agent_summary(value, *, checklist=False):
    """A bounded plain-text excerpt. Do not retain unsafe lines, code blocks or link destinations."""
    if not isinstance(value, str) or not value or len(value) > 120000 or _AGENT_BLOCK.search(value):
        return ""
    lines, fenced = [], False
    for line in value.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        # "[>]" is a progress marker, not markup. Still check the entire label.
        step = _STEP.fullmatch(line) if checklist else None
        if fenced or _SENSITIVE.search(line) or _AGENT_PRIVATE.search(step[2] if step else line):
            continue
        line = _AGENT_LINK.sub(r"\1", line)
        text = " ".join(word for word in line.split() if ("/" not in word and "\\" not in word)
                        or re.fullmatch(r"\d+/\d+[.,]?", word))
        if text and any(c.isalnum() for c in text):
            lines.append(text)
    result = "\n".join(lines)
    return result if len(result) <= 8000 else result[:7999].rstrip() + "…"


def _unmoderated(item):
    moderation = item.get("moderation")
    return moderation is None or (isinstance(moderation, dict)
        and moderation.get("moderated") is False and not moderation.get("display"))


def _agent_result(value, kind):
    """Keep receipt of an explicit result separate from the text allowed in its preview."""
    if not isinstance(value, str) or not value.strip():
        return "", ""
    preview = agent_summary(value)
    if (preview or value).strip().lower().strip(" .!") in (
            "", "completed", "done", "finished", "success", "succeeded"):
        return "", ""
    return (preview, kind) if preview else ("", "withheld")


def _agent_find(chat_id, rid, key):
    if not key:
        return None
    return _AGENTS.get((chat_id, rid, key))


def _agent_add(chat_id, rid, key, name, fallback):
    if not key:
        return None
    if (chat_id, rid, key) in _AGENTS:
        return _AGENTS[(chat_id, rid, key)]
    if sum(1 for c, r, _ in _AGENTS if c == chat_id and r == rid) >= _MAX_RUN_AGENTS:
        return None
    row = {"id": f"agent-{secrets.token_hex(8)}", "request_id": rid, "name": name or fallback, "status": "running",
           "created_at": time.time_ns() // 1_000_000, "finished_at": None, "summary": "", "summary_kind": "",
           "_chat": chat_id, "_task": None, "_background": False, "_name_rank": 0, "_entries": deque(maxlen=120)}
    _AGENTS[(chat_id, rid, key)] = row
    while len(_AGENTS) > _MAX_AGENTS:
        _AGENTS.popitem(last=False)
    return row


def _agent_set(row, status, summary="", summary_kind="summary"):
    if not row or status not in _AGENT_STATUSES:
        return
    if row["status"] not in ("running", "unknown", status):
        return
    if summary and (summary_kind == "answer" or row["summary_kind"] != "answer"):
        row.update(summary=summary, summary_kind=summary_kind)
    elif summary_kind == "withheld" and not row["summary"]:
        row["summary_kind"] = "withheld"
    if status in ("stopped", "error") and row["summary_kind"] == "withheld":
        row["summary_kind"] = ""
    if row["status"] == status:
        return
    row["status"] = status
    if status not in ("running", "unknown"):
        row["finished_at"] = max(time.time_ns() // 1_000_000, row["created_at"])


def _agent_settle(chat_id, rid):
    # The end of the parent turn does not say whether a subagent finished.
    for row in _AGENTS.values():
        if row["_chat"] == chat_id and row["request_id"] == rid and row["status"] == "running":
            row["status"] = "unknown"


def _codex_activity(chat_id, rid, item):
    # New app-server versions also report subAgentActivity outside collaboration calls.
    thread = item.get("agentThreadId") or item.get("agent_thread_id")
    kind = item.get("kind")
    if not _tool_key("codex", thread) or kind not in ("started", "interacted", "interrupted", "completed"):
        return
    path = item.get("agentPath") or item.get("agent_path")
    # These are agent aliases (/root/review), never display an arbitrary file path.
    alias = path.rsplit("/", 1)[-1] if isinstance(path, str) and re.fullmatch(
        r"/root(?:/[a-zA-Z0-9_-]{1,60}){1,8}", path) else ""
    title = agent_name(item.get("title"))
    label = agent_name(alias.replace("_", " ").replace("-", " "))
    name = title or label or agent_name(item.get("nickname"))
    rank = 3 if title else 2 if label else 1
    key = ("codex-agent", thread)
    row = _agent_find(chat_id, rid, key)
    if row is None:
        row = _agent_add(chat_id, rid, key, name, "Codex subagent")
    if not row:
        return
    if name and rank >= row["_name_rank"]:
        row.update(name=name, _name_rank=rank)
    if kind == "completed":
        _agent_set(row, "done")
    elif kind == "interrupted":
        _agent_set(row, "stopped")


def codex_child(options, thread, method, params):
    """Accept only known child threads. Never forward a child's stream to the parent reply."""
    if not _tool_key("codex", thread):
        return
    with _LOCK:
        row = _agent_find(options.get("chat_id"), options.get("request_id"), ("codex-agent", thread))
        if not row:
            return
        if method == "thread/name/updated":
            if title := agent_name(params.get("threadName")):
                row.update(name=title, _name_rank=3)
            return
        turn = params.get("turn")
        turn = turn if isinstance(turn, dict) else {}
        turn_id = turn.get("id") or params.get("turnId")
        if not _tool_key("codex", turn_id):
            return
        if method == "turn/started":
            if row.get("_turn") != turn_id and row["status"] in ("done", "stopped", "error"):
                _agent_restart(row)
            row["_turn"] = turn_id
            return
        if row.get("_turn") and turn_id != row["_turn"]:
            return
        if method == "turn/plan/updated":
            plan = params.get("plan")
            if isinstance(plan, list):
                _agent_plan(row, _plan([dict(text=s.get("step"), status=s.get("status"))
                                        for s in plan[:40] if isinstance(s, dict)], codex=True))
            return
        if method in ("item/started", "item/completed"):
            items = [params.get("item")]
        elif method == "turn/completed":
            status = _CODEX_AGENT_STATES.get(turn.get("status")) if isinstance(turn.get("status"), str) else None
            if status not in ("done", "stopped", "error"):
                return
            _agent_set(row, status)
            items = turn.get("items") if status == "done" else []
        else:
            return
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            key = _tool_key("codex", item.get("id"))
            if key:
                key = (turn_id, key)
            if kind == "agentMessage" and method != "item/started":
                if not _unmoderated(item):
                    continue
                if item.get("phase") == "commentary":
                    _agent_note(row, item.get("text"), key)
                elif item.get("phase") == "final_answer" and row["status"] in ("running", "unknown", "done"):
                    _agent_set(row, row["status"], *_agent_result(item.get("text"), "answer"))
            elif isinstance(kind, str) and kind in CODEX_TOOLS:
                _agent_action(row, key, codex_tool(item), codex=True, complete=method != "item/started")


class _WithheldAgentState(dict):
    """Private receipt, never inferred from provider fields or serialized in the tool event."""


def codex_state(state):
    """Only a completed agent may supply a result. Error and progress messages are diagnostic."""
    if isinstance(state, _WithheldAgentState):
        return state
    if not isinstance(state, dict):
        return {"status": state if isinstance(state, str) else None}
    status = state.get("status")
    public = {"status": status if isinstance(status, str) else None}
    if status == "completed" and _unmoderated(state):
        summary, kind = _agent_result(state.get("message"), "summary")
        if summary:
            public["message"] = summary
        elif kind == "withheld":
            return _WithheldAgentState(public)
    return public


def _codex_agents(chat_id, rid, item):
    tool = item.get("tool")
    tool = tool.replace("_", "").lower() if isinstance(tool, str) else ""
    receivers = item.get("receiver_thread_ids", item.get("receiverThreadIds"))
    receivers = [r for r in receivers[:32] if _tool_key("codex", r)] if isinstance(receivers, list) else []
    states = item.get("agents_states", item.get("agentsStates"))
    states = states if isinstance(states, dict) and len(states) <= 64 else {}
    threads = list(dict.fromkeys([*receivers, *(k for k in states if _tool_key("codex", k))]))
    for thread in threads:
        key = ("codex-agent", thread)
        row = _agent_find(chat_id, rid, key)
        # Only a spawn creates an agent; wait, send and close refer to existing ones.
        if row is None and tool == "spawnagent" and thread in receivers:
            row = _agent_add(chat_id, rid, key, "", "Codex subagent")
        if row is None:
            continue
        found = codex_state(states.get(thread))
        status = found["status"]
        status = _CODEX_AGENT_STATES.get(status.replace("_", "").lower()) if isinstance(status, str) else None
        if tool in ("followuptask", "resumeagent") and item.get("status") == "completed" and status == "running":
            if row["status"] != "running":
                _agent_restart(row)
        elif status:
            kind = "withheld" if isinstance(found, _WithheldAgentState) else "summary"
            _agent_set(row, status, found.get("message"), kind)
        elif tool == "spawnagent" and item.get("status") in ("failed", "interrupted"):
            _agent_set(row, "error" if item["status"] == "failed" else "stopped")
        elif tool in ("closeagent", "interruptagent") and item.get("status") == "completed" and row["status"] == "running":
            _agent_set(row, "stopped")


def _claude_agent_result(row, result, meta):
    if result.get("is_error") is True:
        _agent_set(row, "error")
        return
    if result.get("is_error") not in (None, False):
        return
    status = meta.get("status") if isinstance(meta, dict) else None
    if status == "async_launched":
        # Some CLI versions omit task_started and later notify by task ID only.
        task = meta.get("agentId")
        if not row["_task"] and isinstance(task, str) and 0 < len(task) <= 256:
            row["_task"] = task
        row["_background"] = True
        return
    if row["_background"]:
        return
    if status in ("failed", "error", "stopped"):
        _agent_set(row, _CLAUDE_TASK_STATES[status])
    elif status == "completed" or (status is None and result.get("content") not in (None, "", [])):
        # A completed Agent envelope identifies the assistant's text. The generic tool_result
        # can contain private execution details and is never a source of public text.
        answer = ""
        if status == "completed" and _unmoderated(meta) and _unmoderated(result):
            blocks = meta.get("content")
            if isinstance(blocks, list):
                answer = "\n".join(block["text"] for block in blocks[:64]
                    if isinstance(block, dict) and block.get("type") == "text"
                    and isinstance(block.get("text"), str) and _unmoderated(block))
        _agent_set(row, "done", *_agent_result(answer, "answer"))


def claude_task_status(event):
    status = event.get("status")
    return _CLAUDE_TASK_STATES.get(status.lower()) if isinstance(status, str) else None


def _claude_task(chat_id, rid, event):
    if event.get("task_type") in _SHELL_TASKS:
        return
    row = _agent_find(chat_id, rid, _tool_key("claude", event.get("tool_use_id")))
    task = event.get("task_id")
    task = task if isinstance(task, str) and 0 < len(task) <= 256 else None
    if row is not None and task and row["_task"] and row["_task"] != task:
        return
    if row is None and task and not event.get("tool_use_id"):
        row = next((r for r in reversed(_AGENTS.values()) if r["_chat"] == chat_id
                    and r["request_id"] == rid and r["_task"] == task), None)
    if row is None:
        return
    if event.get("subtype") == "task_started":
        row["_task"] = task or row["_task"]
        return
    status = claude_task_status(event)
    if status == "done" and _unmoderated(event):
        _agent_set(row, status, *_agent_result(event.get("summary"), "summary"))
    elif status:
        _agent_set(row, status, agent_summary(event.get("summary")) if _unmoderated(event) else "")


def _plan(items, *, codex=False):
    """Only public checklist entries. Never show reasoning, tool outputs or arbitrary arguments."""
    if not isinstance(items, list):
        return []
    steps = []
    for item in items[:40]:
        if not isinstance(item, dict):
            continue
        label = item.get("text" if codex else "content")
        if not isinstance(label, str) or not label.strip() or _SENSITIVE.search(label):
            continue
        status = item.get("status", "pending")
        status = _PLAN_STATUS.get(status.lower()) if isinstance(status, str) else None
        if codex and item.get("completed") is True:
            status = "completed"
        elif codex and status is None:
            # Codex todo items carry only "completed"; an open step is still part of the plan.
            status = "pending"
        if status in ("completed", "in_progress", "pending"):
            steps.append({"text": label.strip()[:300], "status": status})
    return steps


_PLAN_STATUS = {"completed": "completed", "complete": "completed", "done": "completed",
                "in_progress": "in_progress", "inprogress": "in_progress", "in-progress": "in_progress",
                "active": "in_progress", "pending": "pending", "todo": "pending",
                "not_started": "pending", "notstarted": "pending"}


def _replace_plan(state, steps, source="provider"):
    old = state.get("plan") or []
    if old and steps and [s["text"] for s in old] != [s["text"] for s in steps]:
        state["plan_revised"] = True
    state["plan"] = steps
    state["_plan_source"] = source
    state.pop("_check_start", None)


def _update_plan(state, data, *, codex=False, source="provider"):
    _replace_plan(state, _plan(data.get("items" if codex else "todos"), codex=codex), source)
    description = data.get("explanation") or data.get("description")
    state.pop("plan_description", None)
    if isinstance(description, str) and description.strip() and not _SENSITIVE.search(description):
        state["plan_description"] = description.strip()[:400]


def context_tokens(chat_id, rid):
    with _LOCK:
        state = _PROGRESS.get(rid, {})
        return state.get("tokens") if state.get("_context_chat") == chat_id else None


def turn_usage(chat_id, rid):
    """The latest cumulative provider total. A context gauge is not a usage total."""
    with _LOCK:
        reading = _PROGRESS.get(rid, {}).get("_usage")
        return reading[1:] if reading and reading[0] == chat_id else None


def _meter(state, chat_id, model, data):
    if not isinstance(data, dict):
        return
    inputs = [data.get("input_tokens", data.get("inputTokens")),
              data.get("cache_read_input_tokens", data.get("cacheReadInputTokens", 0)),
              data.get("cache_creation_input_tokens", data.get("cacheCreationInputTokens", 0))]
    output = data.get("output_tokens", data.get("outputTokens"))
    if not all(type(v) is int and 0 <= v <= 10**12 for v in [*inputs, output]):
        return
    if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}", model) or _SENSITIVE.search(model):
        model = ""
    # Claude reports cache reads and creation separately. Codex cachedInputTokens
    # and reasoningOutputTokens are already included in its input/output totals.
    state["_usage"] = (chat_id, model, sum(inputs), output)


def progress(options, event):
    if options.get("run_receipt") is not None:
        import run_record
        run_record.observe(options["run_receipt"], event)
    # The desktop lock may itself read events. Never call back under _LOCK.
    if isinstance(event, dict) and event.get("parent_tool_use_id"):
        with _LOCK:
            _claude_child(options.get("chat_id"), options.get("request_id"), event)
        return
    _progress(options, event)
    save = options.get("on_plan")
    if save and isinstance(event, dict) and event.get("type") in (
            "item.started", "item.updated", "item.completed", "assistant", "user", "commentary"):
        with _LOCK:
            state = _PROGRESS.get(options.get("request_id"), {})
            if "plan" not in state:
                return
            snapshot = {k: state[k] for k in ("plan", "plan_description", "plan_revised") if k in state}
        save(snapshot)


def _progress(options, event):
    rid = options.get("request_id")
    if not rid or not isinstance(event, dict):
        return
    with _LOCK:
        if rid in _PROGRESS:
            state = _PROGRESS[rid]
            _PROGRESS.move_to_end(rid)
        else:
            state = _PROGRESS[rid] = {"text": "", "label": "", "tokens": None, "window": None}
            _trim_progress()
        kind = event.get("type")
        if kind:
            state["_last_output"] = time.monotonic()
        # A global revision also invalidates a request when another chat evicts a row.
        global _ACTION_REVISION
        if kind in ("assistant", "user", "item.started", "item.completed", "turn.completed", "turn.failed", "result", "system"):
            _ACTION_REVISION += 1
        chat_id = options.get("chat_id")
        def find_action(key):
            if key:
                return next((row for row in reversed(_ACTIONS) if row["request_id"] == rid
                             and row["chat_id"] == chat_id and row["_key"] == key), None)
        def action(name, key, data, codex=False):
            if find_action(key):
                return
            if state.get("notes"):
                state["note_folded"] = True
            state["label"] = _LABELS.get(name, "Tool") if isinstance(name, str) else "Tool"
            if codex:
                fact, pending = _codex_start(name, data if isinstance(data, dict) else {}), None
            else:
                fact, pending = _claude_start(name, data)
            fact["status"] = "running"
            _ACTIONS.append({"request_id": rid, "chat_id": chat_id, "kind": "tool",
                             "label": state["label"], "created_at": time.time_ns() // 1_000_000,
                             "_key": key, "_finished_at": None, "_detail": _detail(name, data),
                             "_fact": fact, "_pending": pending,
                             "_files": _file_targets(name, data) if key else ()})
            if (codex and name == "command_execution") or (not codex and name in ("Bash", "PowerShell")):
                _process_add(chat_id, rid, key, data, fact, _ACTIONS[-1]["created_at"])
        def settle():
            # A turn boundary does not say whether an unfinished tool succeeded.
            for (chat, request, _), row in _PROCESSES.items():
                if chat == chat_id and request == rid and row["status"] == "running":
                    row["status"] = "unknown"
            for row in _ACTIONS:
                if (row["request_id"] == rid and row["chat_id"] == chat_id
                        and row.get("_fact", {}).get("status") == "running"):
                    row["_fact"]["status"] = "unknown"
                    row.pop("_pending", None)
        def finish(key):
            row = find_action(key)
            if row and row["_finished_at"] is None:
                end = time.time_ns() // 1_000_000
                if end >= row["created_at"]:
                    row["_finished_at"] = end
                else:
                    row["_key"] = None
        def usage(u):
            if not isinstance(u, dict):
                return
            sizes = [u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
            if all(type(x) is int and x >= 0 for x in sizes) and 0 < sum(sizes) <= 10**12:
                state["tokens"] = sum(sizes)
                state["_context_chat"] = chat_id
            limit = u.get("model_context_window") or u.get("contextWindow")
            if type(limit) is int and limit > 0:
                state["window"] = limit
        # Provider reasoning and private tool results never enter these text fields.
        if kind == "commentary":
            _note(state, event.get("text"), event.get("complete"),
                  event_count=(options.get("run_receipt") or {}).get("events"))
            return
        if kind == "claude_intermediate":
            state["waiting_for_agents"] = True
        elif kind in ("result", "turn.completed", "turn.failed", "stream_event", "assistant"):
            state.pop("waiting_for_agents", None)
        if kind in ("waiting_for_tools", "waiting_for_agents"):
            state[kind] = True
            return
        if kind == "reply" and isinstance(event.get("text"), str):
            state["snapshot"] = True
            state["text"] = event["text"][:120000]
            return
        if kind == "usage":
            _meter(state, chat_id, event.get("model"), event.get("total"))
            usage(event.get("usage"))
            return
        item = event.get("item")
        if (kind in ("item.started", "item.updated", "item.completed") and isinstance(item, dict)
                and item.get("type") == "todo_list"):
            _update_plan(state, item, codex=True, source="proposal" if options.get("_proposal") else "provider")
            return
        if (kind in ("item.started", "item.updated", "item.completed") and isinstance(item, dict)
                and item.get("type") in ("sub_agent_activity", "subAgentActivity")):
            _codex_activity(chat_id, rid, item)
            return
        if kind == "system" and event.get("subtype") in ("task_started", "task_notification"):
            _claude_process_task(chat_id, rid, event)
            _claude_task(chat_id, rid, event)
            return
        if kind in ("command.started", "command.completed"):
            record = item if isinstance(item, dict) else event
            key = _tool_key("codex", record.get("id"))
            if kind == "command.started":
                _process_add(chat_id, rid, key, record, _codex_command(record), time.time_ns() // 1_000_000)
            else:
                _codex_process_end(chat_id, rid, key, record)
            return
        if kind == "stream_event":
            entry = event.get("event") or {}
            delta = entry.get("delta") or {}
            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                state["text"] = (state["text"] + delta["text"])[:120000]
            if entry.get("type") == "message_start":
                usage(entry.get("message", {}).get("usage"))
        elif kind in ("assistant", "user"):
            message = event.get("message")
            if not isinstance(message, dict):
                return
            if kind == "assistant":
                usage(message.get("usage"))
            content = message.get("content")
            if not isinstance(content, list):
                return
            # Claude reports the structured result once per user event; it is unambiguous only
            # when that event carries a single tool_result.
            results = [item for item in content if isinstance(item, dict) and item.get("type") == "tool_result"]
            meta = event.get("tool_use_result") if kind == "user" and len(results) == 1 else None
            for item in content:
                if not isinstance(item, dict):
                    continue
                if kind == "assistant" and item.get("type") == "tool_use":
                    if state["text"]:
                        _note(state, state["text"], True)
                        state["text"], state["snapshot"] = "", True
                    if item.get("name") in ("Agent", "Task"):
                        data = item.get("input") if isinstance(item.get("input"), dict) else {}
                        found = _agent_add(chat_id, rid, _tool_key("claude", item.get("id")),
                                           agent_name(data.get("description"))
                                           or agent_name(data.get("name")), "Claude subagent")
                        if found and data.get("run_in_background") is True:
                            found["_background"] = True
                    if item.get("name") == "TodoWrite" and isinstance(item.get("input"), dict):
                        _update_plan(state, item["input"])
                        continue
                    if item.get("name") in ("TaskCreate", "TaskUpdate") and isinstance(item.get("input"), dict):
                        key = _tool_key("claude", item.get("id"))
                        if key:
                            data = item["input"]
                            subject = data.get("subject")
                            tasks = state.setdefault("_tasks_pending", {})
                            if len(tasks) < 40:
                                tasks[key] = (str(data.get("taskId") or "")[:64],
                                              subject[:300] if isinstance(subject, str) and not _SENSITIVE.search(subject) else "",
                                              data.get("status"))
                        continue
                    action(item.get("name"), _tool_key("claude", item.get("id")), item.get("input"))
                elif kind == "user" and item.get("type") == "tool_result":
                    key = _tool_key("claude", item.get("tool_use_id"))
                    task = state.get("_tasks_pending", {}).pop(key, None)
                    if task and not item.get("is_error"):
                        tid, subject, status = task
                        created = meta.get("task") if isinstance(meta, dict) else None
                        if not tid and isinstance(created, dict):
                            tid = str(created.get("id") or "")[:64]
                        if not tid and isinstance(item.get("content"), str):
                            match = re.match(r"Task #(\d+) created", item["content"])
                            if match:
                                tid = match[1]
                        tasks = state.setdefault("_tasks", {})
                        if tid and (tid in tasks or len(tasks) < 40):
                            old = tasks.get(tid, {})
                            if status == "deleted":
                                tasks.pop(tid, None)
                            elif subject or old:
                                tasks[tid] = {"content": subject or old.get("content"),
                                              "status": status or old.get("status", "pending")}
                            _replace_plan(state, _plan(list(tasks.values())))
                        continue
                    found = _AGENTS.get((chat_id, rid, key)) if key else None
                    if found:
                        _claude_agent_result(found, item, meta)
                    _claude_process_result(chat_id, rid, key, item, meta)
                    row = find_action(key)
                    if row and row.get("_fact", {}).get("status") == "running":
                        _complete_claude(row, item, meta)
                    finish(key)
        elif kind == "item.started":
            item = event.get("item") or {}
            if isinstance(item, dict) and item.get("type") not in ("reasoning", "agent_message"):
                action(item.get("type"), _tool_key("codex", item.get("id")), item, codex=True)
                if item.get("type") == "collab_tool_call":
                    _codex_agents(chat_id, rid, item)
        elif kind == "item.updated" and isinstance(item, dict) and item.get("type") == "collab_tool_call":
            _codex_agents(chat_id, rid, item)
        elif kind == "item.completed":
            item = event.get("item") or {}
            if not isinstance(item, dict):
                return
            if item.get("type") == "collab_tool_call":
                _codex_agents(chat_id, rid, item)
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                if item.get("phase") in ("commentary", "partial_answer"):
                    _note(state, item["text"], True)
                else:
                    state["snapshot"] = True
                    state["text"] = item["text"][:120000]
            elif item.get("type") not in ("reasoning", "agent_message"):
                key = _tool_key("codex", item.get("id"))
                if item.get("type") == "command_execution":
                    _codex_process_end(chat_id, rid, key, item)
                row = find_action(key)
                # Some Codex file edits have only a completion event, with no known start time.
                if key and not row and item.get("type") == "file_change" and item.get("changes"):
                    action(item["type"], key, item, codex=True)
                    row = find_action(key)
                    row["_completion_only"] = True
                if row and not row["_detail"]:
                    row["_detail"] = _detail(item.get("type"), item)
                if row and row.get("_fact", {}).get("status") == "running":
                    if files := _file_targets(item.get("type"), item):
                        row["_files"] = files
                    _complete_codex(row, item)
                finish(key)
        elif kind in ("turn.completed", "turn.failed"):
            state.pop("waiting_for_tools", None)
            _meter(state, chat_id, event.get("model"), event.get("usage"))
            if kind == "turn.completed" and not event.get("cumulative_only"):
                usage(event.get("usage"))
            settle()
            _agent_settle(chat_id, rid)
            # A turn boundary is not evidence of when an unfinished tool stopped.
            for row in _ACTIONS:
                if row["request_id"] == rid and row["chat_id"] == chat_id and row["_finished_at"] is None:
                    row["_key"] = None
        elif kind in ("result", "claude_intermediate"):
            if kind == "result":
                settle()
                _agent_settle(chat_id, rid)
            elif state["text"]:
                # Preserve the already filtered progress separately from the
                # next reply. A child may still be running in this process.
                _note(state, state["text"], True)
                state["text"], state["snapshot"] = "", True
            used = event.get("modelUsage") or {}
            if isinstance(used, dict) and len(used) == 1:
                usage(next(iter(used.values())))
                _meter(state, chat_id, *next(iter(used.items())))
            _meter(state, chat_id, (next(iter(used)) if isinstance(used, dict) and len(used)==1
                                    else "multiple-models" if used else ""), event.get("usage"))
