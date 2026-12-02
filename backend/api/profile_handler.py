"""GET /profile : returns the CALLER's allowlisted profile.

Rules enforced here (CLAUDE.md):
  R5  The user id comes ONLY from the verified JWT claims that API Gateway's authorizer put in the request context.
      The request body, query string, path and headers are never read, so a caller cannot ask for someone else's record.
  R9  Only an explicit allowlist of profile fields is returned. The stored item may contain a restricted block
      (national id, passport, bank...) which is dropped here, so it can never reach the model or the UI.
  R12 Missing identity or profile -> a refusal status, never a guess.
Why a Lambda that only does GetItem: the IAM role (template.yaml) allows dynamodb:GetItem on ONE table and nothing else.
"""
import json
import os

import boto3

# Explicit allowlist. Adding a field here is a security decision; update the docs if you do.
ALLOWED_FIELDS = ("display_name", "contact_email", "education", "facts", "interests", "job_preferences")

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
    item = table.get_item(Key={"userId": user_id}).get("Item")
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
    profile = load_allowlisted_profile(user_id)
    if profile is None:
        return _resp(404, {"error": "profile not found"})
    return _resp(200, {"profile": profile})
