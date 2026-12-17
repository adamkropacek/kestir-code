"""One offline Parakeet request. Input is raw 16 kHz mono s16le, output is JSON."""
import contextlib
import json
from pathlib import Path
import sys

RATE = 16000
MIN_BYTES, MAX_BYTES = 2 * int(0.35 * RATE), 2 * 180 * RATE
ROOT = Path.home() / ".local/share/kestir-code/dictation"
MODEL = ROOT / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"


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
    return " ".join(filter(None, parts))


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
