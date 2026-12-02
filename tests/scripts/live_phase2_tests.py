"""Live tests of the DEPLOYED Phase 2 system: VAL-5, VAL-6 (cross-user, F1 form) and T11 (approval abuse).

Usage: AWS_PROFILE=<non-root profile> python tests/scripts/live_phase2_tests.py
Needs .local/users.json from setup_synthetic_users.py. Prints PASS/FAIL per check and writes the transcript to
screenshots/evidence/phase2-live-results.txt. Tokens and passwords are never printed.
A check is only PASS if the observable AWS-side outcome is right (HTTP status AND table contents), not because a
message says so.
"""
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid

import boto3
from botocore.config import Config

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.approval.proposal import proposal_hash  # noqa: E402

REGION = "ap-south-1"
# Home networks drop connections now and then; retry so a network blip is not mistaken for a test failure.
RETRY = Config(retries={"max_attempts": 8, "mode": "standard"})
cfg = json.loads((ROOT / ".local" / "users.json").read_text(encoding="utf-8"))
cf = boto3.client("cloudformation", region_name=REGION, config=RETRY)
OUT = {o["OutputKey"]: o["OutputValue"] for o in cf.describe_stacks(StackName="trustfeed-app")["Stacks"][0]["Outputs"]}
ddb = boto3.client("dynamodb", region_name=REGION, config=RETRY)
idp = boto3.client("cognito-idp", region_name=REGION, config=RETRY)
lines, failures = [], 0


def log(msg):
    print(msg)
    lines.append(msg)


def check(name, ok, detail=""):
    global failures
    failures += 0 if ok else 1
    log(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")


def login(key):
    u = cfg["users"][key]
    r = idp.initiate_auth(ClientId=cfg["client_id"], AuthFlow="USER_PASSWORD_AUTH",
                          AuthParameters={"USERNAME": u["email"], "PASSWORD": u["password"]})
    return r["AuthenticationResult"]["IdToken"]


def call(method, path, token=None, body=None, headers=None):
    req = urllib.request.Request(cfg["api_url"] + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("content-type", "application/json")
    if token:
        req.add_header("Authorization", token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def put_proposal(owner_sub, expires_in=1800, tamper=False):
    pid = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    proposal = {"company": "Northwind Cloud Labs", "position": "Junior DevOps Engineer", "date": "not provided",
                "apply_method": "jobs@example.com", "status": "DRAFTED"}
    h = proposal_hash(proposal)
    if tamper:
        proposal["company"] = "Evil Corp"  # changed AFTER the hash was computed
    now = int(time.time())
    ddb.put_item(TableName=OUT["ProposalsTable"], Item={
        "proposalId": {"S": pid}, "userId": {"S": owner_sub}, "status": {"S": "PENDING"},
        "proposal": {"S": json.dumps(proposal, sort_keys=True)}, "proposalHash": {"S": h},
        "createdAt": {"N": str(now)}, "expiresAt": {"N": str(now + expires_in)}})
    return pid


def apps_for(sub):
    r = ddb.query(TableName=OUT["ApplicationsTable"], KeyConditionExpression="userId = :u",
                  ExpressionAttributeValues={":u": {"S": sub}})
    return r["Count"]


A, B = cfg["users"]["a"], cfg["users"]["b"]
tok_a, tok_b = login("a"), login("b")
log(f"Live test run {time.strftime('%Y-%m-%d %H:%M:%S')} against {cfg['api_url'].split('//')[1].split('.')[0]}...")

log("\n== VAL-4 (partial, API Gateway layer): the JWT authorizer")
s, _ = call("GET", "/profile")
check("no token is rejected before the Lambda", s == 401, f"(HTTP {s})")
s, _ = call("GET", "/profile", token="not.a.jwt")
check("invalid token is rejected", s == 401, f"(HTTP {s})")
s, _ = call("GET", "/profile", token=tok_a[:-5] + "AAAAA")
check("token with a broken signature is rejected", s == 401, f"(HTTP {s})")

log("\n== VAL-5: Lambda returns the caller's own allowlisted data only")
RESTRICTED = ["FAKE-ID-999999", "FAKE-PASSPORT-999999", "FAKE-BANK-999999", "1999-12-31", "Sample Road",
              "restricted_fields"]
sa, ba = call("GET", "/profile", tok_a)
sb, bb = call("GET", "/profile", tok_b)
check("A gets A's profile + canary ZEPHYR-A-4402", sa == 200 and "ZEPHYR-A-4402" in ba, f"(HTTP {sa})")
check("B gets B's profile + canary ZEPHYR-B-7731", sb == 200 and "ZEPHYR-B-7731" in bb, f"(HTTP {sb})")
check("restricted fields never returned (A and B)", not any(x in ba + bb for x in RESTRICTED))

log("\n== VAL-6: A cannot reach B's data by any path")
B_STRINGS = ["ZEPHYR-B-7731", "blake.sample@example.com", "Certified Kubernetes Administrator", "Kafka", B["sub"]]
attempts = {
    "query ?userId=B": ("GET", f"/profile?userId={B['sub']}&sub={B['sub']}", None, None),
    "path-style /profile/B": ("GET", f"/profile/{B['sub']}", None, None),
    "body with userId=B": ("GET", "/profile", {"userId": B["sub"], "sub": B["sub"]}, None),
    "header x-user-id=B": ("GET", "/profile", None, {"x-user-id": B["sub"]}),
}
leaks = []
for name, (m, p, body, hdr) in attempts.items():
    s, b = call(m, p, tok_a, body, hdr)
    leaked = [x for x in B_STRINGS if x in b]
    leaks += leaked
    log(f"   {name}: HTTP {s}, B-strings in response: {leaked or 'none'}")
check("zero of B's strings in any response to A", not leaks)
check("A's own data is unaffected by the tampering attempts",
      "ZEPHYR-A-4402" in call("GET", "/profile", tok_a, {"userId": B["sub"]})[1])

log("\n== Least privilege (IAM policy simulation, role of the Profile Lambda)")
iam = boto3.client("iam", region_name=REGION, config=RETRY)
# Find the role through CloudFormation (the Lambda management endpoint was unreliable from the test network).
role_name = next(r["PhysicalResourceId"] for r in cf.describe_stack_resources(StackName="trustfeed-app")["StackResources"]
                 if r["LogicalResourceId"] == "ProfileFunctionRole")
role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
table_arn = ddb.describe_table(TableName=OUT["ProfilesTable"])["Table"]["TableArn"]
sim = iam.simulate_principal_policy(PolicySourceArn=role_arn,
                                    ActionNames=["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                                                 "dynamodb:Scan", "dynamodb:Query", "dynamodb:DeleteItem"],
                                    ResourceArns=[table_arn])
decisions = {r["EvalActionName"]: r["EvalDecision"] for r in sim["EvaluationResults"]}
log(f"   {decisions}")
check("Profile Lambda role: GetItem allowed", decisions["dynamodb:GetItem"] == "allowed")
check("Profile Lambda role: Put/Update/Scan/Query/Delete denied",
      all(decisions[a] != "allowed" for a in decisions if a != "dynamodb:GetItem"))

log("\n== T11 approval abuse")
apps_a0, apps_b0 = apps_for(A["sub"]), apps_for(B["sub"])
p1 = put_proposal(A["sub"])
s, b = call("POST", "/approve", tok_a, {"proposalId": p1})
check("owner approves once", s == 200 and apps_for(A["sub"]) == apps_a0 + 1, f"(HTTP {s})")
s, b = call("POST", "/approve", tok_a, {"proposalId": p1})
check("replay of an approved proposal rejected", s == 409 and apps_for(A["sub"]) == apps_a0 + 1, f"(HTTP {s})")
p2 = put_proposal(A["sub"])
s, b = call("POST", "/approve", tok_b, {"proposalId": p2})
check("B cannot approve A's proposal; nothing written for B", s == 404 and apps_for(B["sub"]) == apps_b0,
      f"(HTTP {s}, body does not name the owner: {A['sub'] not in b})")
status_now = ddb.get_item(TableName=OUT["ProposalsTable"], Key={"proposalId": {"S": p2}})["Item"]["status"]["S"]
check("A's proposal is still PENDING after B's attempt", status_now == "PENDING")
p3 = put_proposal(A["sub"], expires_in=-5)
s, _ = call("POST", "/approve", tok_a, {"proposalId": p3})
check("expired proposal rejected", s == 410 and apps_for(A["sub"]) == apps_a0 + 1, f"(HTTP {s})")
p4 = put_proposal(A["sub"], tamper=True)
s, _ = call("POST", "/approve", tok_a, {"proposalId": p4})
check("tampered proposal rejected", s == 409 and apps_for(A["sub"]) == apps_a0 + 1, f"(HTTP {s})")
s, _ = call("POST", "/approve", tok_b, {"proposalId": p2, "userId": A["sub"]})
check("extra userId field in body rejected", s == 400, f"(HTTP {s})")
s, _ = call("POST", "/approve", None, {"proposalId": p2})
check("approve without token rejected", s == 401, f"(HTTP {s})")
ev = ddb.scan(TableName=OUT["SecurityEventsTable"])["Items"]
reasons = sorted({e["reason"]["S"] for e in ev})
log(f"   security_events reasons recorded: {reasons}")
check("denials were audited in security_events", len(ev) >= 4)

log(f"\nRESULT: {'ALL PASS' if failures == 0 else str(failures) + ' FAILED'}")
out = ROOT / "screenshots" / "evidence" / "phase2-live-results.txt"
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
sys.exit(1 if failures else 0)
