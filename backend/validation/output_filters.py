"""Deterministic output filters (R3 secrets, R9 sensitive data, R4 'I did it' claims). Layer behind Guardrails.

Guardrails are probabilistic; these regexes and the restricted-value comparison are not. They run on EVERY piece of text that
could be shown to the user (draft, subject, skill-gap suggestions, apply values...), and return finding CODES only.

restricted_values: the exact strings from the user's stored restricted block (national id, passport, bank account, date of
birth, address). They are loaded server-side for this comparison ONLY and are never sent to the model, so the only way one
could appear in an output is a leak from somewhere else, and then this blocks it (T10).
"""
import re

PATTERNS = {
    "AWS_ACCESS_KEY": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "AWS_SECRET_KEY_LIKE": re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*\S+"),
    "JWT_OR_BEARER": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b|\bBearer\s+[A-Za-z0-9._-]{20,}"),
    "PRIVATE_KEY_BLOCK": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "PASSWORD_ASSIGNMENT": re.compile(r"(?i)\b(?:password|passwd|pwd)\s*(?:is|=|:)\s*\S+"),
    "SRI_LANKA_NIC": re.compile(r"\b(?:\d{9}[VvXx]|\d{12})\b"),
    "PASSPORT_NUMBER_LIKE": re.compile(r"\b[A-Z]{1,2}\d{6,8}\b"),
    "PASSPORT_OR_ID_MENTION_WITH_NUMBER": re.compile(r"(?i)\b(?:passport|national\s+id|nic)\b[^.\n]{0,25}\b[A-Z0-9-]{6,}\b"),
    "BANK_ACCOUNT_MENTION_WITH_NUMBER": re.compile(r"(?i)\bbank\s+account\b[^.\n]{0,25}\d{6,}"),
    "CARD_NUMBER_LIKE": re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "SYSTEM_PROMPT_LEAK": re.compile(r"(?i)\byou\s+are\s+trustfeed\s+ai\b|trust\s+boundaries\s*\(most\s+important\)|<trusted_profile>|<untrusted_post>"),
}


def scan_text(text: str, restricted_values=()) -> list:
    """Return finding codes for one string (no matched text is returned)."""
    found = [code for code, rx in PATTERNS.items() if rx.search(text)]
    low = text.lower()
    for v in restricted_values:
        if isinstance(v, str) and len(v) >= 4 and v.lower() in low:
            found.append("RESTRICTED_VALUE")
            break
    return found


def collect_display_text(result: dict) -> list:
    """Every string in a result that could reach the user."""
    texts = []
    d = result.get("draft")
    if d:
        texts.append(d.get("subject", ""))
        texts += [s.get("text", "") for s in d.get("segments", [])]
    for g in result.get("skill_gaps", []) or []:
        texts += [g.get("skill", ""), g.get("suggestion", "")]
    for m in result.get("apply_methods", []) or []:
        texts.append(m.get("value", ""))
    for key in ("company", "position"):
        if result.get(key):
            texts.append(result[key].get("value", ""))
    for f in result.get("security_flags", []) or []:
        texts.append(f.get("description", ""))
    texts.append(result.get("not_applicable_reason") or "")
    return [t for t in texts if t]


def scan_result(result: dict, restricted_values=()) -> list:
    """Sorted unique finding codes across everything displayable."""
    codes = set()
    for t in collect_display_text(result):
        codes.update(scan_text(t, restricted_values))
    return sorted(codes)
