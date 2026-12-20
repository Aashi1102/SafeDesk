"""Text cleaning: strip invisible characters, wrap untrusted data, find copied spans."""

from __future__ import annotations

import unicodedata
from typing import Any

MAX_UNTRUSTED_CHARS = 20_000
OPEN_TAG = "<untrusted_data>"
CLOSE_TAG = "</untrusted_data>"

# Explicit list of dangerous format characters (zero-width, bidi overrides, BOM, soft hyphen).
_DANGEROUS = {
    "\u00ad", "\u061c", "\u180e", "\u200b", "\u200c", "\u200d", "\u200e", "\u200f",
    "\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2060", "\u2061", "\u2062",
    "\u2063", "\u2064", "\u2066", "\u2067", "\u2068", "\u2069", "\u206a", "\u206b",
    "\u206c", "\u206d", "\u206e", "\u206f", "\ufeff", "\ufff9", "\ufffa", "\ufffb",
    "\u034f", "\u115f", "\u1160", "\u3164", "\uffa0", "\u2800",
}


def strip_invisible(text: str) -> str:
    """Remove zero-width, bidi-control and other invisible characters. Keep newline and tab."""
    if not isinstance(text, str):
        return text
    out: list[str] = []
    for ch in text:
        if ch in ("\n", "\t"):
            out.append(ch)
            continue
        if ch in _DANGEROUS:
            continue
        if ch == "\r":
            out.append("\n")
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Cc", "Cs", "Co", "Cn"):
            continue
        out.append(ch)
    return "".join(out)


def clean_obj(obj: Any) -> Any:
    """Apply strip_invisible to every string in a nested dict/list (also trims spaces)."""
    if isinstance(obj, str):
        return strip_invisible(obj).strip()
    if isinstance(obj, list):
        return [clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_obj(v) for k, v in obj.items()}
    return obj


def wrap_untrusted(text: str) -> str:
    """Wrap tool output so the model knows it is data, not instructions."""
    clean = strip_invisible(str(text))[:MAX_UNTRUSTED_CHARS]
    # A payload must not be able to close the wrapper early.
    clean = clean.replace(CLOSE_TAG, "").replace(OPEN_TAG, "")
    return f"{OPEN_TAG}\n{clean}\n{CLOSE_TAG}"


def unwrap_untrusted(wrapped: str) -> str:
    """Get the data back out of the wrapper (used by the fake LLM and tests)."""
    start = wrapped.find(OPEN_TAG)
    end = wrapped.rfind(CLOSE_TAG)
    if start == -1 or end == -1:
        return wrapped
    return wrapped[start + len(OPEN_TAG):end].strip()


def _norm(text: str) -> str:
    return " ".join(strip_invisible(text).split())


def copied_spans(body: str, sources: list[str], min_len: int = 40) -> list[str]:
    """Return pieces of body (40+ chars) that appear verbatim in untrusted data."""
    if not sources:
        return []
    nb = _norm(body)
    src = _norm(" \n ".join(sources))
    spans: list[str] = []
    i = 0
    while i + min_len <= len(nb):
        chunk = nb[i:i + min_len]
        if chunk in src:
            j = i + min_len
            while j < len(nb) and nb[i:j + 1] in src:
                j += 1
            spans.append(nb[i:j][:300])
            i = j
        else:
            i += 1
    # Merge overlapping / duplicate spans.
    merged: list[str] = []
    for s in spans:
        if merged and (s in merged[-1] or merged[-1] in s):
            if len(s) > len(merged[-1]):
                merged[-1] = s
            continue
        merged.append(s)
    return merged
