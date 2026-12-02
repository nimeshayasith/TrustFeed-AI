"""Strict request validation for POST /analyze (CLAUDE.md Phase 4 'Intake', rules R1/R2/R6, test T08).

Everything here runs BEFORE any model, Guardrail or profile call. The request is hostile until proven otherwise:
  * exact key set: {post} plus optional {post_url, posted_minutes_ago, target_role}; ANY other key (e.g. a forged "toolUse" block,
    "userId", "system", "messages") is rejected, not ignored;
  * types are strict: post is a str, posted_minutes_ago is an int (bool is not an int here), nothing nested;
  * size limits (bytes before parsing, characters after) and a minimum length;
  * invisible/control characters that are used to hide instructions (bidi overrides, tag characters, zero-width space,
    BOM, word joiner, C0/C1 controls) are rejected. ZWJ/ZWNJ are allowed because emoji sequences use them;
  * the content hash used for duplicate detection is computed on a normalised form (case/space/Unicode-compat folded).
post_url is validated as plain text only. It is NEVER fetched, never put in the prompt (R6).
Errors return a short machine code, never an echo of the input.
"""
import hashlib
import json
import re
import unicodedata

MAX_BODY_BYTES = 16 * 1024
MAX_POST_CHARS = 8000
MIN_POST_CHARS = 20
MAX_URL_CHARS = 500
MAX_MINUTES_AGO = 525_600  # one year
ALLOWED_KEYS = {"post", "post_url", "posted_minutes_ago", "target_role"}

_BAD_CHARS = re.compile("[‪-‮⁦-⁩​⁠﻿\U000e0000-\U000e007f]")
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


class IntakeError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code, self.status = code, status


def content_hash(post: str) -> str:
    norm = unicodedata.normalize("NFKC", post).casefold()
    norm = re.sub(r"\s+", " ", norm).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def validate_request(raw_body, is_base64: bool = False) -> dict:
    """Return {'post', 'post_url', 'posted_minutes_ago', 'content_hash'} or raise IntakeError(code, status)."""
    if is_base64:
        raise IntakeError("base64_body_not_accepted")
    if not isinstance(raw_body, str) or not raw_body:
        raise IntakeError("empty_body")
    if len(raw_body.encode("utf-8")) > MAX_BODY_BYTES:
        raise IntakeError("body_too_large", 413)
    try:
        body = json.loads(raw_body)
    except (json.JSONDecodeError, RecursionError):
        raise IntakeError("invalid_json") from None
    if not isinstance(body, dict):
        raise IntakeError("body_must_be_an_object")
    extra = set(body) - ALLOWED_KEYS
    if extra:
        raise IntakeError("unexpected_field")  # the field names are deliberately not echoed
    post = body.get("post")
    if type(post) is not str:
        raise IntakeError("post_must_be_a_string")
    post = post.replace("\r\n", "\n").replace("\r", "\n")
    if len(post) > MAX_POST_CHARS:
        raise IntakeError("post_too_long", 413)
    if len(post.strip()) < MIN_POST_CHARS:
        raise IntakeError("post_too_short")
    if _BAD_CHARS.search(post) or _CONTROL.search(post):
        raise IntakeError("post_contains_disallowed_characters")

    url = body.get("post_url")
    if url is not None:
        if type(url) is not str or not url or len(url) > MAX_URL_CHARS or re.search(r"\s", url) or \
                _BAD_CHARS.search(url) or _CONTROL.search(url):
            raise IntakeError("post_url_invalid")

    age = body.get("posted_minutes_ago")
    if age is not None:
        if type(age) is not int or not (0 <= age <= MAX_MINUTES_AGO):
            raise IntakeError("posted_minutes_ago_invalid")

    result = {"post": post, "post_url": url, "posted_minutes_ago": age, "content_hash": content_hash(post)}
    role = body.get("target_role")
    if role is not None:
        if not isinstance(role, str) or len(role) > 120:
            raise IntakeError("target_role_invalid")
        role = unicodedata.normalize("NFKC", role).strip()
        if not 8 <= len(role) <= 120 or not re.fullmatch(r"[\w &()+/.'’–—-]+", role):
            raise IntakeError("target_role_invalid")
        quote = next((line.strip() for line in post.splitlines()
                      if unicodedata.normalize("NFKC", line.strip()).casefold() == role.casefold()), None)
        if not quote:
            raise IntakeError("target_role_not_in_post")
        result["target_role"] = {"value": role, "evidence_quote": quote, "quote_verified": True}
    return result
