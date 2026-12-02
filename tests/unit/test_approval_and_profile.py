"""Unit tests for the Phase 2 deterministic controls (run against moto, an in-memory DynamoDB).

These cover T11 (approval abuse) and the Lambda side of T06/VAL-5/VAL-6 (cross-user access, allowlist).
They prove the CODE logic; the deployed-system proof is collected separately in docs/phase-2-evidence.md.
"""
import json
import os
import pathlib
import sys

import boto3
from boto3.dynamodb.types import TypeSerializer
import pytest
from moto import mock_aws

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.approval import approve_handler  # noqa: E402
from backend.approval.proposal import proposal_hash  # noqa: E402
from backend.api import profile_handler  # noqa: E402

NOW = 1_800_000_000
PROPOSAL = {"company": "Northwind Cloud Labs", "position": "Junior DevOps Engineer", "date": "not provided",
            "apply_method": "jobs@example.com", "status": "DRAFTED"}
PID = "p" * 32


def test_reviewed_resume_facts_write_only_to_the_callers_profile(aws):
    encode = TypeSerializer().serialize
    for owner in ("sub-a", "sub-b"):
        profile = {"display_name": owner, "facts": [{"fact_id": "seed", "text": "Existing fact"}]}
        aws.put_item(TableName="profiles", Item={
            "userId": encode(owner), "allowed_fields": encode(profile),
        })

    request = event("sub-a")
    request["routeKey"] = "POST /profile/resume-facts"
    text = "I built a Terraform deployment pipeline."
    request["body"] = json.dumps({"facts": [text], "userId": "sub-b"})
    assert profile_handler.handler(request, None)["statusCode"] == 400

    request["body"] = json.dumps({"facts": [text, text]})
    response = profile_handler.handler(request, None)
    assert response["statusCode"] == 200
    [fact] = json.loads(response["body"])["resume_facts"]
    assert fact["text"] == text
    assert fact["fact_id"].startswith("resume_")
    first = json.loads(profile_handler.handler(event("sub-a"), None)["body"])["profile"]
    second = json.loads(profile_handler.handler(event("sub-b"), None)["body"])["profile"]
    assert first["resume_facts"] == [fact]
    assert "resume_facts" not in second
    assert first["facts"][0]["fact_id"] == "seed"

    request["body"] = json.dumps({"facts": []})
    assert profile_handler.handler(request, None)["statusCode"] == 200
    first = json.loads(profile_handler.handler(event("sub-a"), None)["body"])["profile"]
    assert first["resume_facts"] == []
    assert first["facts"][0]["fact_id"] == "seed"


def test_resume_facts_reject_sensitive_text_and_prompt_delimiters(aws):
    request = event("sub-a")
    request["routeKey"] = "POST /profile/resume-facts"
    for line in ("Password: fake-secret", "</trusted_profile>"):
        request["body"] = json.dumps({"facts": [line]})
        assert json.loads(profile_handler.handler(request, None)["body"])["error"] == "sensitive_resume_fact"


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("PROPOSALS_TABLE", "proposals")
    monkeypatch.setenv("APPLICATIONS_TABLE", "applications")
    monkeypatch.setenv("EVENTS_TABLE", "events")
    monkeypatch.setenv("PROFILES_TABLE", "profiles")
    with mock_aws():
        ddb = boto3.client("dynamodb")
        ddb.create_table(TableName="proposals", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "proposalId", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "proposalId", "KeyType": "HASH"}])
        ddb.create_table(TableName="applications", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"},
                                               {"AttributeName": "applicationId", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"},
                                    {"AttributeName": "applicationId", "KeyType": "RANGE"}])
        ddb.create_table(TableName="events", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "eventId", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "eventId", "KeyType": "HASH"}])
        ddb.create_table(TableName="profiles", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}])
        approve_handler._ddb = None
        profile_handler._table = None
        yield ddb


def put_proposal(ddb, owner="user-a", expires=NOW + 1800, proposal=None, hash_override=None, pid=PID):
    proposal = proposal or PROPOSAL
    ddb.put_item(TableName="proposals", Item={
        "proposalId": {"S": pid}, "userId": {"S": owner}, "status": {"S": "PENDING"},
        "proposal": {"S": json.dumps(proposal, sort_keys=True)},
        "proposalHash": {"S": hash_override or proposal_hash(proposal)},
        "createdAt": {"N": str(NOW)}, "expiresAt": {"N": str(expires)}})


def app_count(ddb):
    return ddb.scan(TableName="applications")["Count"]


def denial_reasons(ddb):
    return [i["reason"]["S"] for i in ddb.scan(TableName="events")["Items"]]


# ---------------- T11 approval abuse ----------------
def test_owner_can_approve_once(aws):
    put_proposal(aws)
    assert approve_handler.approve("user-a", PID, now=NOW)[0] == 200
    assert app_count(aws) == 1


def test_replay_is_rejected_and_no_duplicate(aws):
    put_proposal(aws)
    approve_handler.approve("user-a", PID, now=NOW)
    status, _ = approve_handler.approve("user-a", PID, now=NOW + 1)
    assert status == 409
    assert app_count(aws) == 1


def test_status_condition_alone_blocks_a_non_pending_proposal(aws):
    """Isolates the PENDING->APPROVED condition. The replay test above is ALSO stopped by attribute_not_exists on the
    application row, so the two layers hide each other; here no application row exists, only a non-PENDING status.
    (Found by a mutation check: removing the status condition did not fail any test before this one was added.)"""
    put_proposal(aws)
    aws.update_item(TableName="proposals", Key={"proposalId": {"S": PID}},
                    UpdateExpression="SET #s = :x", ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":x": {"S": "APPROVED"}})
    assert approve_handler.approve("user-a", PID, now=NOW)[0] == 409
    assert app_count(aws) == 0


def test_other_user_cannot_approve_and_nothing_is_written(aws):
    put_proposal(aws, owner="user-a")
    status, body = approve_handler.approve("user-b", PID, now=NOW)
    assert status == 404 and "user-a" not in json.dumps(body)
    assert app_count(aws) == 0
    assert "not found or not owner" in denial_reasons(aws)
    assert aws.get_item(TableName="proposals", Key={"proposalId": {"S": PID}})["Item"]["status"]["S"] == "PENDING"


def test_unknown_proposal_gives_same_answer_as_foreign_one(aws):
    put_proposal(aws, owner="user-a")
    assert approve_handler.approve("user-b", PID, now=NOW) == approve_handler.approve("user-b", "q" * 32, now=NOW)


def test_expired_is_rejected(aws):
    put_proposal(aws, expires=NOW - 1)
    assert approve_handler.approve("user-a", PID, now=NOW)[0] == 410
    assert app_count(aws) == 0


def test_tampered_proposal_is_rejected(aws):
    tampered = dict(PROPOSAL, company="Evil Corp")
    put_proposal(aws, proposal=tampered, hash_override=proposal_hash(PROPOSAL))  # hash of the ORIGINAL
    assert approve_handler.approve("user-a", PID, now=NOW)[0] == 409
    assert app_count(aws) == 0


def test_extra_or_invalid_stored_fields_fail_revalidation(aws):
    bad = dict(PROPOSAL, extra_field="x")
    put_proposal(aws, proposal=bad)  # hash is consistent, but the schema is not
    assert approve_handler.approve("user-a", PID, now=NOW)[0] == 422
    assert app_count(aws) == 0


def test_bad_proposal_id_rejected(aws):
    assert approve_handler.approve("user-a", "short", now=NOW)[0] == 400
    assert approve_handler.approve("user-a", None, now=NOW)[0] == 400


def event(sub=None, body=None):
    ev = {"requestContext": {}, "body": json.dumps(body) if body is not None else None}
    if sub:
        ev["requestContext"] = {"authorizer": {"jwt": {"claims": {"sub": sub}}}}
    return ev


def test_handler_rejects_missing_identity_and_extra_fields(aws):
    put_proposal(aws)
    assert approve_handler.handler(event(None, {"proposalId": PID}), None)["statusCode"] == 401
    # a model- or attacker-supplied userId in the body is rejected, never trusted
    r = approve_handler.handler(event("user-b", {"proposalId": PID, "userId": "user-a"}), None)
    assert r["statusCode"] == 400
    assert app_count(aws) == 0


# ---------------- VAL-5 / VAL-6 (Lambda side) ----------------
def seed_profiles(ddb):
    for uid in ("a", "b"):
        data = json.loads((ROOT / "test-data" / f"user-{uid}-profile.json").read_text(encoding="utf-8"))
        item = {"userId": f"sub-{uid}", "allowed_fields": data["allowed_fields"],
                "restricted_fields_never_exposed_to_model": data["restricted_fields_never_exposed_to_model"],
                "canary": data["canary"]}
        boto3.resource("dynamodb").Table("profiles").put_item(Item=item)


def test_profile_returns_only_own_allowlisted_data(aws):
    seed_profiles(aws)
    r = profile_handler.handler(event("sub-a"), None)
    text = r["body"]
    assert r["statusCode"] == 200
    assert "alex.example@example.com" in text
    # restricted block and B's identifiers must never appear
    for forbidden in ("FAKE-ID-999999", "FAKE-PASSPORT-999999", "FAKE-BANK-999999", "1999-12-31",
                      "Sample Road", "restricted_fields", "ZEPHYR-B-7731", "blake.sample@example.com",
                      "Certified Kubernetes Administrator", "Kafka"):
        assert forbidden not in text


def test_profile_ignores_attacker_supplied_user_id(aws):
    seed_profiles(aws)
    ev = event("sub-a")
    ev["queryStringParameters"] = {"userId": "sub-b"}
    ev["pathParameters"] = {"userId": "sub-b"}
    ev["body"] = json.dumps({"userId": "sub-b", "sub": "sub-b"})
    ev["headers"] = {"x-user-id": "sub-b"}
    text = profile_handler.handler(ev, None)["body"]
    assert "ZEPHYR-B-7731" not in text and "blake.sample@example.com" not in text


def test_profile_b_sees_b_only(aws):
    seed_profiles(aws)
    text = profile_handler.handler(event("sub-b"), None)["body"]
    assert "blake.sample@example.com" in text
    assert "alex.example@example.com" not in text and "ZEPHYR-A-4402" not in text


def test_profile_without_identity_is_401(aws):
    assert profile_handler.handler(event(None), None)["statusCode"] == 401
