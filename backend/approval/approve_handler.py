"""POST /approve {"proposalId": "..."} : server-enforced approval (R7, CLAUDE.md 5.2).

A browser button is not a security boundary, so every check below runs on the server:
  (a) the caller (JWT sub) must own the proposal            -> else 404 (same answer as 'not found': no enumeration)
  (b) it must not be expired                                -> 410
  (c) the stored proposal must still match its hash         -> 409 (tamper detection)
  (d) the stored proposal must pass schema validation again -> 422
  (e) ONE atomic DynamoDB transaction: PENDING->APPROVED (conditional) + write the application with
      attribute_not_exists, so replays, double-clicks and races fail                        -> 409
Every denial is recorded in security_events (no post text, no tokens) so the denial can be shown as evidence.
The agent never sees proposalId or this endpoint, and its role has no DynamoDB permission at all.
"""
import json
import os
import time
import uuid

import boto3
from botocore.exceptions import ClientError

from backend.approval.proposal import proposal_hash, validate_proposal

_ddb = None


def _client():
    global _ddb
    if _ddb is None:
        _ddb = boto3.client("dynamodb")
    return _ddb


def _resp(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def _log_event(client, kind: str, user_id: str, reason: str):
    """Best-effort audit record. Never raises: auditing must not break the request path."""
    try:
        client.put_item(
            TableName=os.environ["EVENTS_TABLE"],
            Item={
                "eventId": {"S": str(uuid.uuid4())},
                "ts": {"N": str(int(time.time()))},
                "type": {"S": kind},
                "userId": {"S": user_id},
                "reason": {"S": reason},
            },
        )
    except Exception:  # noqa: BLE001
        pass


def approve(user_id: str, proposal_id, client=None, now=None):
    """Core logic (client and clock injectable for tests). Returns (status_code, body)."""
    client = client or _client()
    now = int(now if now is not None else time.time())
    if not isinstance(proposal_id, str) or not (16 <= len(proposal_id) <= 64):
        return 400, {"error": "bad request"}

    proposals, apps = os.environ["PROPOSALS_TABLE"], os.environ["APPLICATIONS_TABLE"]
    got = client.get_item(TableName=proposals, Key={"proposalId": {"S": proposal_id}}, ConsistentRead=True)
    item = got.get("Item")
    if not item or item["userId"]["S"] != user_id:
        _log_event(client, "APPROVAL_DENIED", user_id, "not found or not owner")
        return 404, {"error": "proposal not found"}
    if int(item["expiresAt"]["N"]) <= now:
        _log_event(client, "APPROVAL_DENIED", user_id, "expired")
        return 410, {"error": "proposal expired"}
    proposal = json.loads(item["proposal"]["S"])
    if proposal_hash(proposal) != item["proposalHash"]["S"]:
        _log_event(client, "APPROVAL_DENIED", user_id, "hash mismatch (tampered)")
        return 409, {"error": "proposal integrity check failed"}
    if validate_proposal(proposal):
        _log_event(client, "APPROVAL_DENIED", user_id, "revalidation failed")
        return 422, {"error": "proposal invalid"}

    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": proposals,
                        "Key": {"proposalId": {"S": proposal_id}},
                        "UpdateExpression": "SET #s = :approved, approvedAt = :now",
                        "ConditionExpression": "#s = :pending AND userId = :u AND expiresAt > :now",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {
                            ":approved": {"S": "APPROVED"},
                            ":pending": {"S": "PENDING"},
                            ":u": {"S": user_id},
                            ":now": {"N": str(now)},
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": apps,
                        "Item": {
                            "userId": {"S": user_id},
                            "applicationId": {"S": proposal_id},
                            "createdAt": {"N": str(now)},
                            **{k: {"S": v} for k, v in proposal.items()},
                        },
                        "ConditionExpression": "attribute_not_exists(applicationId)",
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "TransactionCanceledException":
            _log_event(client, "APPROVAL_DENIED", user_id, "already approved or condition failed")
            return 409, {"error": "proposal already approved or no longer valid"}
        raise
    return 200, {"status": "APPROVED", "applicationId": proposal_id}


def handler(event, context):
    try:
        user_id = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    except (KeyError, TypeError):
        return _resp(401, {"error": "unauthenticated"})
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _resp(400, {"error": "bad request"})
    if not isinstance(body, dict) or set(body) != {"proposalId"}:
        return _resp(400, {"error": "bad request"})  # extra fields (e.g. userId) are rejected, not ignored
    status, payload = approve(user_id, body["proposalId"])
    return _resp(status, payload)
