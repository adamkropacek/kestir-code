"""One offline Parakeet request. Input is raw 16 kHz mono s16le, output is JSON."""
import contextlib
import re
import json
from pathlib import Path
import sys

RATE = 16000
MIN_BYTES, MAX_BYTES = 2 * int(0.35 * RATE), 2 * 180 * RATE
ROOT = Path.home() / ".local/share/kestir-code/dictation"
MODEL = ROOT / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"


# Keep addresses, paths, identifiers and inline code out of the vocabulary.
PROTECTED = re.compile(r'`[^`\n]*`|(?<!\S)\S*(?:[@/\\]|\w[._-]\w)\S*')
WORD = re.compile(r"\w+(?:['’]\w+)*")
FILE = ROOT / "vocabulary.txt"


def alternatives(value):
    return [tuple(entry.casefold().split()) for entry in value.split("|")]


def load_vocabulary(path):
    rules = {}
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
            return rules
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return rules
    except (OSError, UnicodeError) as error:
        print("Dictionary unavailable", type(error).__name__, file=sys.stderr)
        return rules
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        target, _, right = line.partition("=")
        aliases, marker, condition = right.partition("?")
        phrases = alternatives(aliases)
        cues = alternatives(condition) if marker else []
        if (not target.strip() or any(not p or not all(WORD.fullmatch(w) for w in p)
                                     for p in phrases + cues) or any(len(c) != 1 for c in cues)):
            print("Invalid dictionary line", number, file=sys.stderr)
            continue
        for phrase in phrases:
            rules.setdefault(phrase[0], []).append((phrase, target.strip(), {c[0] for c in cues}))
    for entries in rules.values():
        entries.sort(key=lambda entry: -len(entry[0]))
    return rules


def _sentence(match, rules):
    text = match.group()
    tokens = list(WORD.finditer(text))
    words = tuple(t.group().casefold() for t in tokens)
    parts = []
    pos = i = 0
    while i < len(words):
        for phrase, target, cues in rules.get(words[i], ()):
            end = i + len(phrase)
            if words[i:end] != phrase:
                continue
            start_char, end_char = tokens[i].start(), tokens[end-1].end()
            source = text[start_char:end_char]
            if len(phrase) > 1 and tuple(source.casefold().split()) != phrase:
                continue
            if cues and cues.isdisjoint(words[max(0, i-18):i] + words[end:end+18]):
                continue
            if source[0].isupper() and target[0].islower():
                target = target[0].upper() + target[1:]
            parts.extend((text[pos:start_char], target))
            pos = end_char
            i = end
            break
        else:
            i += 1
    return "".join(parts) + text[pos:]


def correct(text, path=FILE):
    rules = load_vocabulary(path)
    if not rules:
        return text
    parts = []
    pos = 0
    for item in PROTECTED.finditer(text):
        parts.extend((re.sub(r"[^.!?;\n]+", lambda m: _sentence(m, rules), text[pos:item.start()]), item.group()))
        pos = item.end()
    parts.append(re.sub(r"[^.!?;\n]+", lambda m: _sentence(m, rules), text[pos:]))
    return "".join(parts)


def chunks(pcm, np):
    # Bound encoder memory for long recordings. Prefer a pause near each cut.
    while len(pcm) > 40 * RATE:
        start, window = 32 * RATE, RATE // 5
        frames = pcm[start:38 * RATE].reshape(-1, window)
        quietest = int(np.argmin(np.mean(frames * frames, axis=1)))
        cut = start + quietest * window + window // 2
        yield pcm[:cut]
        pcm = pcm[cut:]
    yield pcm


def decode(raw):
    # Use the optional offline Sherpa runtime. Do not start a
    # desktop hotkey, create a recording file or write its dictation history.
    sys.path.insert(0, str(ROOT / "lib"))
    import numpy as np
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    if np.max(np.abs(pcm)) < 0.02 and np.mean(pcm * pcm) < 0.002 ** 2:
        return ""
    import sherpa_onnx
    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(MODEL / "encoder.int8.onnx"), decoder=str(MODEL / "decoder.int8.onnx"),
        joiner=str(MODEL / "joiner.int8.onnx"), tokens=str(MODEL / "tokens.txt"),
        model_type="nemo_transducer", num_threads=4, feature_dim=128)
    parts = []
    for chunk in chunks(pcm, np):
        stream = recognizer.create_stream()
        stream.accept_waveform(RATE, chunk)
        recognizer.decode_stream(stream)
        parts.append(stream.result.text.strip())
    return correct(" ".join(filter(None, parts)))


if __name__ == "__main__":
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if not MIN_BYTES <= len(data) <= MAX_BYTES or len(data) % 2:
        sys.exit(2)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            text = decode(data)
        sys.stdout.buffer.write(json.dumps({"text": text}).encode("ascii") + b"\n")
    except Exception:
        sys.exit(1)  # Do not log paths, microphone data or recognition results.
