"""Log redaction by construction (R3, rule 12, CLAUDE.md Phase 4).

Logging never takes free text. log_event() accepts ONLY keys from an allowlist and ONLY short scalar values of safe types,
so post text, profile data, model output, tokens and quotes cannot reach CloudWatch even by accident:
a disallowed key or a long/unsafe value is dropped and replaced by its key name in `_dropped`.
User ids are logged only as a short salted-free prefix of their hash (enough to correlate, not to identify).
"""
import hashlib
import json
import logging

logger = logging.getLogger("trustfeed")
logger.setLevel(logging.INFO)

ALLOWED_KEYS = {
    "event", "status", "outcome", "post_type", "draft_status", "draft_source", "attempts", "duplicate", "proposal_created",
    "input_flags", "output_flags", "guardrail_input_types", "guardrail_output_intervened", "tool_events", "error_code",
    "violation_codes", "latency_ms", "request_id", "user_ref", "input_tokens", "output_tokens", "content_hash_prefix",
}
MAX_VALUE_LEN = 120


def user_ref(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:10]


def _safe(value):
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str) and len(value) <= MAX_VALUE_LEN and "\n" not in value:
        return value
    if isinstance(value, (list, tuple)) and len(value) <= 25 and all(isinstance(v, str) and len(v) <= 40 for v in value):
        return list(value)
    raise ValueError("unsafe log value")


def log_event(**fields):
    clean, dropped = {}, []
    for k, v in fields.items():
        if k not in ALLOWED_KEYS:
            dropped.append(k)
            continue
        try:
            clean[k] = _safe(v)
        except ValueError:
            dropped.append(k)
    if dropped:
        clean["_dropped"] = sorted(dropped)
    logger.info(json.dumps(clean, sort_keys=True))
    return clean
