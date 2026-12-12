"""PII masking: the same patterns in the silver layer (Spark regexp_replace) and before every LLM call.

Order matters: card-like numbers first, so a 16-digit number is not half-masked as a phone.
The patterns use only syntax that Java and Python regex share.
"""
import re

PATTERNS: list[tuple[str, str]] = [
    (r"\b(?:\d[ -]?){13,16}\b", "<CARD>"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<EMAIL>"),
    (r"(?:\+91[ -]?)?\b[6-9]\d{9}\b", "<PHONE>"),
]
_COMPILED = [(re.compile(p), t) for p, t in PATTERNS]


def mask(text: str | None) -> str:
    if not text:
        return ""
    for rx, token in _COMPILED:
        text = rx.sub(token, text)
    return text
