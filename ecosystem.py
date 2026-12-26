"""Opaque connection IDs and compatibility checks for old history records."""
import hashlib
import json
import re
import unicodedata


OFF = re.compile(r"\b(?:bez\s+pam[ěe]ti|(?:without|no)\s+memory|(?:nepou[zž][ií]vej|nepou[zž]ij|vynech|vypni|ignoruj)"
                 r"\s+(?:(?:moji|mou|hlavn[ií]|osobn[ií])\s+)?pam[eě][tť]|pam[eě][tť]\s+(?:nepou[zž][ií]vej|vypni|ignoruj))\b", re.I)


def memory_off(text):
    text = unicodedata.normalize("NFC", text)
    # Quoting the switch or asking what it means is not an opt-out.
    text = re.sub(r'["“„`«][^"“”`»\n]{0,80}["“”`»]', '', text)
    return bool(OFF.search(text) and not re.fullmatch(
        r"\s*(?:co znamená|what does)\s+(?:bez pam[ěe]ti|without memory)(?: mean)?\s*\?\s*", text, re.I))


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]
