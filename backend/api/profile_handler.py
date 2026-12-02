"""GET /profile and POST /profile/resume-facts operate on the caller's profile.

Rules enforced here (CLAUDE.md):
  R5  The user id comes ONLY from the verified JWT claims that API Gateway's authorizer put in the request context.
      The request body can supply only facts, never a user ID or a profile key.
  R9  Only an explicit allowlist of profile fields is returned. The stored item may contain a restricted block
      (national id, passport, bank...) which is dropped here, so it can never reach the model or the UI.
  R12 Missing identity or profile -> a refusal status, never a guess.
"""
import hashlib
import json
import os
import unicodedata

import boto3

from backend.validation.output_filters import scan_text

# Explicit allowlist. Adding a field here is a security decision; update the docs if you do.
ALLOWED_FIELDS = ("display_name", "contact_email", "education", "facts", "interests", "job_preferences", "resume_facts")

_table = None


def _get_table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(os.environ["PROFILES_TABLE"])
    return _table


def _resp(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def load_allowlisted_profile(user_id: str, table=None):
    """Shared with the future Intake Lambda (F1): fetch ONE user's profile, allowlisted fields only."""
    table = table or _get_table()
    item = table.get_item(Key={"userId": user_id}, ConsistentRead=True).get("Item")
    if not item:
        return None
    source = item.get("allowed_fields", {})
    return {k: source[k] for k in ALLOWED_FIELDS if k in source}


def handler(event, context):
    try:
        claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
        user_id = claims["sub"]
    except (KeyError, TypeError):
        return _resp(401, {"error": "unauthenticated"})
    if not isinstance(user_id, str) or not user_id:
        return _resp(401, {"error": "unauthenticated"})
    if event.get("routeKey") == "POST /profile/resume-facts":
        return update_resume_facts(user_id, event)
    profile = load_allowlisted_profile(user_id)
    if profile is None:
        return _resp(404, {"error": "profile not found"})
    return _resp(200, {"profile": profile})


def update_resume_facts(user_id, event):
    raw = event.get("body")
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 16384 or event.get("isBase64Encoded"):
        return _resp(400, {"error": "invalid_resume_facts"})
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return _resp(400, {"error": "invalid_resume_facts"})
    if not isinstance(payload, dict) or set(payload) != {"facts"}:
        return _resp(400, {"error": "invalid_resume_facts"})
    lines = payload["facts"]
    if not isinstance(lines, list) or len(lines) > 12:
        return _resp(400, {"error": "invalid_resume_facts"})

    entries = []
    seen = set()
    for line in lines:
        if not isinstance(line, str) or not line.isprintable() or not 8 <= len(line.strip()) <= 300:
            return _resp(400, {"error": "invalid_resume_facts"})
        line = line.strip()
        normalised = unicodedata.normalize("NFKC", line)
        if scan_text(normalised) or "<" in normalised or ">" in normalised:
            return _resp(400, {"error": "sensitive_resume_fact"})
        digest = hashlib.sha256(normalised.casefold().encode("utf-8")).hexdigest()
        if digest not in seen:
            entries.append({"fact_id": "resume_" + digest[:24], "type": "resume", "text": line})
            seen.add(digest)

    table = _get_table()
    try:
        table.update_item(
            Key={"userId": user_id},
            UpdateExpression="SET allowed_fields.resume_facts = :facts",
            ConditionExpression="attribute_exists(userId) AND attribute_exists(allowed_fields)",
            ExpressionAttributeValues={":facts": entries},
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return _resp(404, {"error": "profile_not_found"})
    return _resp(200, {"resume_facts": entries})
