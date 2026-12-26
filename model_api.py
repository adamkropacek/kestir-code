"""Direct API chat with the visible conversation and its submitted images."""
import base64
import datetime
import email.utils
import http.client
import ipaddress
import json
import math
import re
import socket
import threading
import time
from urllib.parse import urlsplit

import providers
from providers import ProviderError


_PATHS = {"chat": "/chat/completions", "messages": "/messages", "responses": "/responses"}
_MAX_RESPONSE = 8 * 1024 * 1024
_MAX_ERROR = 128 * 1024


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_endpoint(url):
    """Return a base URL with a canonical authority and no trailing slash."""
    invalid = "Use an HTTPS base URL or HTTP on localhost, without credentials, query or fragment."
    if (not isinstance(url, str) or not 1 <= len(url) <= 2048
            or not re.fullmatch(r"[!-~]+", url) or any(c in url for c in "\\?#")):
        raise ValueError(invalid)
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError(invalid) from None
    if (not host or parsed.scheme not in ("http", "https") or parsed.username is not None
            or "%" in host or port == 0 or parsed.netloc.endswith(":")
            or (parsed.scheme == "http" and not _loopback(host))):
        raise ValueError(invalid)
    if ":" in host:
        # urlsplit also accepts extraneous characters after a bracketed address.
        if not re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parsed.netloc):
            raise ValueError(invalid)
        host = f"[{ipaddress.IPv6Address(host)}]"
    elif len(host) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                    for label in host.split(".")):
        raise ValueError(invalid)
    authority = host if port is None else f"{host}:{port}"
    return f"{parsed.scheme}://{authority}{parsed.path.rstrip('/')}"


def _user_message(protocol, text, image):
    images = providers.image_parts(image)
    if not isinstance(text, str) or any(not isinstance(data, bytes) for data in images):
        raise ValueError("Invalid user message")
    if protocol == "ollama":
        message = {"role": "user", "content": text}
        if images:
            message["images"] = [base64.b64encode(data).decode("ascii") for data in images]
        return message
    content = text
    if images:
        kind = "input_text" if protocol == "responses" else "text"
        content = [{"type": kind, "text": content}] if text else []
        for data in images:
            media = "image/jpeg" if data.startswith(b"\xff\xd8\xff") else "image/png"
            encoded = base64.b64encode(data).decode("ascii")
            if protocol == "messages":
                content.append({"type": "image", "source": {"type": "base64", "media_type": media, "data": encoded}})
            else:
                url = f"data:{media};base64,{encoded}"
                content.append({"type": "input_image", "image_url": url} if protocol == "responses"
                               else {"type": "image_url", "image_url": {"url": url}})
    return {"role": "user", "content": content}


def chat_messages(protocol, text, history, image):
    """Only run_history may bind previous images to their original user turn."""
    messages = []
    for turn in history or ():
        if not isinstance(turn, (tuple, list)) or len(turn) not in (2, 3):
            raise ValueError("Invalid history")
        user, reply = turn[:2]
        images = turn[2] if len(turn) == 3 else None
        if not isinstance(user, str) or not isinstance(reply, str):
            raise ValueError("Invalid history")
        if user or images:
            messages.append(_user_message(protocol, user, images))
        if reply:
            messages.append({"role": "assistant", "content": reply})
    messages.append(_user_message(protocol, text, image))
    return messages


def _payload(protocol, model, text, history, image):
    messages = chat_messages(protocol, text, history, image)
    if protocol == "responses":
        payload = {"model": model, "input": messages, "store": False}
    else:
        payload = {"model": model, "messages": messages}
        if protocol == "messages":
            payload["max_tokens"] = 8192
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _post(url, path, headers, body, cancel):
    # http.client connects directly, never follows redirects and never resends a POST.
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, port=url.port, timeout=20)
    conn.auto_open = False
    done = threading.Event()
    stopped = threading.Event()
    result = active = None
    failure = "unavailable"

    def send():
        nonlocal result, failure, active
        try:
            conn.connect()
            # Retain this socket even when getresponse detaches it on Connection: close.
            active = conn.sock
            if _loopback(url.hostname) and not _loopback(active.getpeername()[0]):
                return
            active.settimeout(providers.LOCAL_IDLE_TIMEOUT)
            if stopped.is_set() or cancel.is_set():
                return
            conn.request("POST", path, body=body, headers=headers)
            with conn.getresponse() as response:
                status = response.status
                fields = {k.lower(): v.strip() for k, v in response.getheaders()}
                limit = _MAX_RESPONSE if 200 <= status < 300 else _MAX_ERROR
                if 300 <= status < 400:
                    result = status, {}, b""
                    return
                raw = response.read(limit + 1)
                if len(raw) > limit or response.length:
                    raw = b""
                result = status, fields, raw
        except TimeoutError:
            failure = "idle"
        except (OSError, http.client.HTTPException, ValueError, OverflowError):
            pass
        finally:
            try:
                conn.close()
            finally:
                done.set()

    threading.Thread(target=send, daemon=True).start()
    try:
        while not done.wait(.05):
            if cancel.is_set():
                raise InterruptedError()
        if cancel.is_set():
            raise InterruptedError()
        if result is None:
            raise ProviderError(failure)
        return result
    finally:
        stopped.set()
        if not done.is_set() and active is not None:
            try:
                active.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
_UNIT_MS = {"ms": 1, "s": 1000, "m": 60000, "h": 3600000, "d": 86400000}


def _number(value):
    if isinstance(value, str) and len(value) <= 32:
        try:
            number = float(value)
            if math.isfinite(number) and 0 <= number <= 10**14:
                return number
        except ValueError:
            pass
    return None


def _reset(value, now, *, after=False):
    """Convert provider durations, absolute epochs, RFC 3339 and HTTP dates to Unix ms."""
    if not value or len(value) > 100:
        return None
    number = _number(value)
    if number is not None:
        if number < 10**9:
            return now + int(number * 1000)
        return None if after else int(number if number >= 10**11 else number * 1000)
    parts = _DURATION.findall(value)
    if parts and "".join(a + b for a, b in parts) == value:
        delta = sum(float(a) * _UNIT_MS[b] for a, b in parts)
        return now + int(delta) if delta < 10**12 else None
    try:
        date = (email.utils.parsedate_to_datetime(value) if "," in value else
                datetime.datetime.fromisoformat(value.replace("Z", "+00:00")))
        if date.tzinfo is not None:
            stamp = int(date.timestamp() * 1000)
            return stamp if 0 < stamp < 10**14 else None
    except (ValueError, OverflowError, TypeError, OSError):
        pass
    return None


def _limits(headers, refused, error):
    now = int(time.time() * 1000)
    windows = {}

    def add(period, used, reset):
        if used is None and reset is None:
            return
        # A request can be constrained by both the token and request buckets.
        def score(pct, stamp):
            return (-1 if pct is None else pct, stamp or 0)
        old = windows.get(period)
        if not old or score(used, reset) > score(old["usedPct"], old["resetAtMs"]):
            windows[period] = {"usedPct": used, "resetAtMs": reset}

    for tag, period in (("5h", "session"), ("7d", "weekly")):
        prefix = "anthropic-ratelimit-unified-" + tag + "-"
        used = _number(headers.get(prefix + "utilization"))
        add(period, min(100, used * 100) if used is not None else None,
            _reset(headers.get(prefix + "reset"), now))
    for tag, period in (("primary", "session"), ("secondary", "weekly")):
        prefix = "x-codex-" + tag + "-"
        used = _number(headers.get(prefix + "used-percent"))
        minutes = headers.get(prefix + "window-minutes")
        if minutes:
            period = {"300": "session", "10080": "weekly"}.get(minutes, "other")
        add(period, min(100, used) if used is not None else None,
            _reset(headers.get(prefix + "reset-at"), now) or
            _reset(headers.get(prefix + "reset-after-seconds"), now, after=True))

    # Do not present an RPM or TPM reading as a five-hour or weekly allowance.
    for pattern in ("x-ratelimit-{}", "ratelimit-{}", "x-ratelimit-{}-requests", "x-ratelimit-{}-tokens",
                    "x-ratelimit-{}-project-tokens", "anthropic-ratelimit-requests-{}",
                    "anthropic-ratelimit-tokens-{}", "anthropic-ratelimit-input-tokens-{}",
                    "anthropic-ratelimit-output-tokens-{}"):
        limit, left = (_number(headers.get(pattern.format(field))) for field in ("limit", "remaining"))
        reset = _reset(headers.get(pattern.format("reset")), now)
        used = min(100, 100 * (limit - left) / limit) if limit and left is not None and left <= limit else None
        add("other", used if left != 0 else 100, reset)
    if refused:
        error = error if isinstance(error, dict) else {}
        retry = (_reset(headers.get("retry-after"), now, after=True) or
                 _reset((headers.get("retry-after-ms") or "") + "ms", now) or
                 _reset(str(error.get("resets_at", "")), now) or
                 _reset(str(error.get("resets_in_seconds", "")), now, after=True))
        tag = error.get("rate_limit_type", error.get("rateLimitType"))
        if tag in ("five_hour", "seven_day"):
            period = "session" if tag == "five_hour" else "weekly"
            add(period, 100, retry or windows.get(period, {}).get("resetAtMs"))
        elif retry or not any(w["usedPct"] == 100 for w in windows.values()):
            windows["other"] = {"usedPct": 100, "resetAtMs": retry or windows.get("other", {}).get("resetAtMs")}
    return windows


def _reason(status, record):
    error = record.get("error")
    codes = ()
    if isinstance(error, dict):
        codes = (error.get("code"), error.get("type"))
    if status == 401:
        return "auth"
    if status >= 500 or any(x in ("engine_overloaded_error", "overloaded_error", "server_is_overloaded")
                            for x in codes):
        return "unavailable"
    if status == 429:
        return "limit"
    if 300 <= status < 400:
        return "failed"
    if error is not None:
        for code in codes:
            if code in ("exceeded_current_quota_error", "rate_limit_reached_error"):
                return "limit"
            if isinstance(code, str) and (reason := providers._failure_reason({"error": code})):
                return reason
        return "auth" if status == 403 else "failed"
    if status == 403:
        return "auth"
    if not 200 <= status < 300:
        return "failed"
    return None


def _reply(protocol, record):
    if protocol == "chat":
        choice = record["choices"][0]
        if choice.get("finish_reason") in ("length", "tool_calls", "function_call"):
            raise ProviderError("failed")
        message = choice["message"]
        blocks = message.get("content") or message.get("refusal")
        if isinstance(blocks, str):
            return blocks
    elif protocol == "messages":
        if record.get("stop_reason") in ("max_tokens", "tool_use", "pause_turn"):
            raise ProviderError("failed")
        blocks = record["content"]
    else:
        if record.get("status", "completed") != "completed":
            raise ProviderError("failed")
        blocks = [block for item in record["output"] if item.get("type") == "message"
                  and item.get("role", "assistant") == "assistant" for block in item["content"]]
    final = []
    for block in blocks or ():
        if block.get("type") in ("text", "output_text"):
            final.append(block["text"])
        elif block.get("type") == "refusal":
            final.append(block["refusal"])
    return "\n".join(final)


def run(account, text, history, image, cancel, options, report):
    """Use only caller-supplied content. Never discover local files or forward arbitrary options."""
    if cancel.is_set():
        raise InterruptedError()
    try:
        url = urlsplit(validate_endpoint(account["url"]))
        protocol, model, key = account["protocol"], account["model"], account.get("key", "")
        if protocol not in _PATHS or not isinstance(model, str) or not model.strip():
            raise ProviderError("failed")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]*", key) or (not key and not _loopback(url.hostname)):
            raise ProviderError("auth")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if protocol == "messages":
            headers["anthropic-version"] = "2023-06-01"
            if key:
                headers["x-api-key"] = key
        elif key:
            headers["Authorization"] = "Bearer " + key
        payload = _payload(protocol, model, text, history, image)
        status, headers, raw = _post(url, url.path + _PATHS[protocol], headers, payload, cancel)
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ProviderError("failed") from None

    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        record = None
    valid = isinstance(record, dict)
    record = record if valid else {}
    reason = _reason(status, record)
    readings = _limits(headers, reason == "limit", record.get("error"))
    if report and readings:
        report(readings)
    if reason:
        exc = ProviderError(reason)
        if reason == "limit" and not any(record.get(k) for k in ("choices", "content", "output")):
            exc.safe_retry = True
        raise exc
    if not valid:
        raise ProviderError("output")
    try:
        answer = _reply(protocol, record)
        answer.encode("utf-8")  # Reject lone surrogate escapes before writing chat history.
    except (KeyError, IndexError, TypeError, AttributeError, UnicodeError):
        raise ProviderError("output") from None
    if not answer.strip():
        raise ProviderError("empty")
    usage = record.get("usage")
    if options and isinstance(usage, dict):
        total = {"input_tokens": usage.get("input_tokens", usage.get("prompt_tokens")),
                 "output_tokens": usage.get("output_tokens", usage.get("completion_tokens"))}
        if protocol == "messages":
            for key in ("cache_creation_input_tokens", "cache_read_input_tokens"):
                total[key] = usage.get(key, 0)
        if all(type(n) is int and 0 <= n <= 10**12 for n in total.values()):
            providers.progress(options, {"type": "usage", "model": model, "total": total, "usage": total})
    return answer
