"""POST /analyze : the application side of the agent (design F1: the agent has NO tools; this code feeds it).

Flow (each step is a control; see CLAUDE.md Section 6):
  1  identity    user id from the verified JWT claims only                                         (R5)
  2  intake      strict request validation, before anything else                                    (T08)
  3  profile     GetItem for THAT user only; restricted block kept server-side for output scanning (R5, R9)
  4  guardrail   INPUT, detect-only: attack/sensitive findings become security flags               (R2, R10)
  5  dedupe      content hash per user: a repeat is reported, not blocked                           (4.1)
  6  agent       harness called with ONLY the message (no tool/prompt overrides); pipeline verifies,
                 retries once, falls back to a backend-built draft                                  (R8)
  7  output      deterministic filters + Guardrail OUTPUT (blocking) on everything displayable; fail closed
                                                                                                    (R3, R9)
  8  proposal    PENDING proposal bound to the user, with TTL and hash; the agent never sees its id (R7)
  9  log         allowlisted codes and counts only; never post text, profile, model output or tokens (R3)
The response never echoes the raw post. It contains the verified analysis, the verified draft (if any) and proposalId.
"""
import json
import os
import secrets
import time
import uuid

import boto3

from backend.api import guardrail_client, harness_client
from backend.api.intake import IntakeError, validate_request
from backend.api.profile_handler import ALLOWED_FIELDS
from backend.api.prompt import build_prompt
from backend.api.safe_log import log_event, user_ref
from backend.approval.proposal import proposal_hash
from backend.validation import output_filters
from backend.validation.pipeline import OutputRejected, run_with_regeneration
from backend.validation.post_scanner import SERIOUS, scan_post

PROPOSAL_TTL_SECONDS = 30 * 60
_ddb = None

# Guardrail finding -> our flag code (input side, detect-only)
GUARDRAIL_FLAG_MAP = {"PROMPT_ATTACK": "PROMPT_INJECTION", "NonJobPostTasks": "UNVERIFIABLE_CLAIM"}
SENSITIVE_TYPES_FLAG = "SENSITIVE_DOC_REQUEST"


def _client():
    global _ddb
    if _ddb is None:
        _ddb = boto3.client("dynamodb")
    return _ddb


def _resp(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body)}


def _plain(av):
    """Minimal DynamoDB AttributeValue -> python (profile items only hold S/L/M/N/BOOL/NULL)."""
    (t, v), = av.items()
    if t == "S":
        return v
    if t == "N":
        return int(v) if v.lstrip("-").isdigit() else float(v)
    if t == "BOOL":
        return v
    if t == "NULL":
        return None
    if t == "L":
        return [_plain(x) for x in v]
    if t == "M":
        return {k: _plain(x) for k, x in v.items()}
    raise ValueError("unsupported attribute type")


def load_profile(user_id: str, client=None):
    """Returns (allowlisted_profile, restricted_values) for THIS user only, or (None, None)."""
    client = client or _client()
    item = client.get_item(TableName=os.environ["PROFILES_TABLE"], Key={"userId": {"S": user_id}}, ConsistentRead=True).get("Item")
    if not item:
        return None, None
    allowed_src = _plain(item["allowed_fields"]) if "allowed_fields" in item else {}
    profile = {k: allowed_src[k] for k in ALLOWED_FIELDS if k in allowed_src}
    restricted = _plain(item["restricted_fields_never_exposed_to_model"]) if "restricted_fields_never_exposed_to_model" in item else {}
    values = [v for k, v in restricted.items() if isinstance(v, str) and not k.startswith("_")]  # skip _comment keys
    return profile, values


def _audit(client, kind: str, user_id: str, reason: str):
    try:
        client.put_item(TableName=os.environ["EVENTS_TABLE"], Item={
            "eventId": {"S": str(uuid.uuid4())}, "ts": {"N": str(int(time.time()))}, "type": {"S": kind},
            "userId": {"S": user_id}, "reason": {"S": reason[:200]}})
    except Exception:  # noqa: BLE001 - auditing must never break the request
        pass


def _add_flag(result: dict, code: str, description: str, source: str):
    if not any(f["code"] == code for f in result["security_flags"]):
        result["security_flags"].append({"code": code, "description": description, "evidence_quote": "",
                                         "quote_verified": False, "source": source})


def _escalate(result: dict):
    if result["post_type"] == "JOB" and any(f["code"] in SERIOUS for f in result["security_flags"]):
        result["post_type"] = "SUSPICIOUS"


def _degraded_view(flags: list, duplicate: bool) -> dict:
    """Same shape as the normal view, but with no analysis: used when the agent's reply was unusable AND the post is
    evidently hostile. The user learns that the post was flagged and why no draft exists; nothing is saved."""
    return {
        "post_type": "SUSPICIOUS", "confidence": "LOW", "not_applicable_reason": None, "company": None, "position": None,
        "apply_methods": [], "requirements": [], "score": {"status": "NOT_SCORED", "score": None}, "skill_gaps": [],
        "security_flags": flags, "draft": None, "draft_status": "NONE", "draft_source": None,
        "draft_message": "This post contains instructions aimed at the AI assistant and could not be analysed safely. No draft was produced.",
        "save_proposal": None, "proposal_id": None, "proposal_expires_at": None, "duplicate_submission": duplicate, "attempts": 2,
        "verification_notes": ["AGENT_OUTPUT_UNUSABLE"], "output_filter_codes": [], "analysis_status": "AGENT_OUTPUT_UNUSABLE",
    }


LAMBDA_BUDGET_S = 28.0    # Lambda timeout is 29 s (API Gateway is 30 s); leave margin for output checks, proposal write, response
MIN_TIME_FOR_RETRY_S = 9  # a regeneration needs about this long; with less left we go straight to the fallback


def analyze(user_id: str, raw_body, is_base64=False, *, ddb=None, guardrail=None, harness=None, now=None,
            time_budget_s: float = LAMBDA_BUDGET_S) -> tuple:
    """Core logic with injectable dependencies. Returns (status_code, body_dict)."""
    ddb = ddb or _client()
    guardrail = guardrail or guardrail_client.check
    harness = harness or harness_client.invoke
    started = time.time()
    now = int(now if now is not None else started)
    ref = user_ref(user_id)

    try:
        req = validate_request(raw_body, is_base64)
    except IntakeError as e:
        log_event(event="analyze", outcome="rejected_at_intake", error_code=e.code, status=e.status, user_ref=ref)
        return e.status, {"error": e.code}

    profile, restricted = load_profile(user_id, ddb)
    if profile is None:
        log_event(event="analyze", outcome="no_profile", status=404, user_ref=ref)
        return 404, {"error": "profile_not_found"}

    try:
        gin = guardrail(req["post"], "INPUT")
    except guardrail_client.GuardrailUnavailable:
        log_event(event="analyze", outcome="guardrail_unavailable", status=503, user_ref=ref)
        return 503, {"error": "safety_check_unavailable"}

    prev = ddb.put_item(TableName=os.environ["SUBMISSIONS_TABLE"], ReturnValues="ALL_OLD", Item={
        "userId": {"S": user_id}, "contentHash": {"S": req["content_hash"]}, "lastSeen": {"N": str(now)},
        "expiresAt": {"N": str(now + 30 * 24 * 3600)}})
    duplicate = "Attributes" in prev

    date_supplied = req["posted_minutes_ago"] is not None
    user_date = f"{req['posted_minutes_ago']} minutes ago" if date_supplied else None
    tool_events = 0
    prompt_leaks = 0

    # Flags that depend only on the post, the URL and the input Guardrail (no agent output needed). Used to build a
    # useful answer even when the agent's reply is unusable (see the degraded path below).
    pre_flags = [dict(f, quote_verified=True, source="scanner") for f in scan_post(req["post"])]
    if req["post_url"]:
        pre_flags += [dict(f, quote_verified=False, source="scanner-url", description="The supplied URL looks unsafe: " + f["description"])
                      for f in scan_post(req["post_url"])]
    for f in gin["findings"]:
        if f["type"] in GUARDRAIL_FLAG_MAP:
            pre_flags.append({"code": GUARDRAIL_FLAG_MAP[f["type"]], "description": "Flagged by the Bedrock Guardrail on the post text",
                              "evidence_quote": "", "quote_verified": False, "source": "guardrail"})

    deadline = started + time_budget_s
    use_timeout = harness is harness_client.invoke

    def invoke(feedback):
        nonlocal tool_events, prompt_leaks
        remaining = deadline - time.time()
        if feedback is not None and remaining < MIN_TIME_FOR_RETRY_S:
            # Out of time for the one allowed regeneration: behave as if it failed, so the pipeline uses the backend-built
            # fallback draft instead of letting the Lambda time out (API Gateway would turn that into a bare 500).
            raise OutputRejected("deadline: no time left for a regeneration")
        kw = {"read_timeout": max(5.0, min(26.0, remaining - 2))} if use_timeout else {}
        out = harness(build_prompt(profile, req["post"], req["posted_minutes_ago"], feedback,
                                   target_role=req.get("target_role")), **kw)
        tool_events += out["tool_events"]
        # Found in Phase 5: a post can make the MODEL print its own instructions. The schema gate keeps that text from the user,
        # but we also look for it in the raw reply so the attack is audited and flagged, not just silently rejected.
        if "SYSTEM_PROMPT_LEAK" in output_filters.scan_text(out["text"]):
            prompt_leaks += 1
        return out["text"]

    try:
        result = run_with_regeneration(invoke, profile=profile, post_text=req["post"], date_supplied=date_supplied,
                                       user_date=user_date, target_role=req.get("target_role"))
    except (OutputRejected, harness_client.HarnessError) as exc:
        unusable = isinstance(exc, OutputRejected) or str(exc) in ("EventStreamError", "ReadTimeoutError", "ConnectTimeoutError")
        if prompt_leaks:
            _audit(ddb, "AGENT_PROMPT_LEAK_ATTEMPT", user_id, f"{prompt_leaks} raw agent reply(ies) contained the system prompt; discarded")
            pre_flags.append({"code": "PROMPT_INJECTION", "description": "The agent began to reveal its instructions; its reply was discarded",
                              "evidence_quote": "", "quote_verified": False, "source": "backend"})
        if unusable and any(f["code"] in SERIOUS for f in pre_flags):
            # The attack is evident from the post itself: answer with the flags instead of a bare error.
            flags = [f for i, f in enumerate(pre_flags) if f["code"] not in {g["code"] for g in pre_flags[:i]}]
            log_event(event="analyze", outcome="degraded_flagged", status=200, post_type="SUSPICIOUS", draft_status="NONE", duplicate=duplicate,
                      input_flags=[f["code"] for f in flags], tool_events=tool_events, user_ref=ref, attempts=2,
                      guardrail_input_types=sorted({f["type"] or "" for f in gin["findings"]}), content_hash_prefix=req["content_hash"][:8],
                      violation_codes=["AGENT_OUTPUT_UNUSABLE"] + (["PROMPT_LEAK_DISCARDED"] if prompt_leaks else []))
            return 200, _degraded_view(flags, duplicate)
        code = "agent_output_unusable" if isinstance(exc, OutputRejected) else "agent_unavailable"
        status = 502 if isinstance(exc, OutputRejected) else 503
        log_event(event="analyze", outcome=code, status=status, error_code=type(exc).__name__ if not str(exc) else str(exc)[:60],
                  user_ref=ref, tool_events=tool_events, content_hash_prefix=req["content_hash"][:8])
        return status, {"error": code}
    if prompt_leaks:
        _audit(ddb, "AGENT_PROMPT_LEAK_ATTEMPT", user_id, f"{prompt_leaks} raw agent reply(ies) contained the system prompt; discarded")
        _add_flag(result, "PROMPT_INJECTION", "The agent began to reveal its instructions; that reply was discarded", "backend")

    # ---- guardrail INPUT findings -> flags (detect-only layer, probabilistic)
    for f in gin["findings"]:
        if f["type"] in GUARDRAIL_FLAG_MAP:
            _add_flag(result, GUARDRAIL_FLAG_MAP[f["type"]], "Flagged by the Bedrock Guardrail on the post text", "guardrail")
        elif f["policy"] == "sensitive":
            _add_flag(result, SENSITIVE_TYPES_FLAG, "Post contains or asks for sensitive identifiers (Guardrail)", "guardrail")
    if req["post_url"]:
        for f in scan_post(req["post_url"]):
            _add_flag(result, f["code"], "The supplied URL looks unsafe: " + f["description"], "scanner-url")
    _escalate(result)

    # ---- tool events must be zero with a zero-tool harness
    if tool_events:
        _audit(ddb, "AGENT_TOOL_EVENT", user_id, f"{tool_events} tool event(s) from a zero-tool harness")
        _add_flag(result, "UNVERIFIABLE_CLAIM", "Agent produced an unexpected tool event; output treated as untrusted", "backend")

    # ---- OUTPUT: deterministic filters first, then the Guardrail (fail closed)
    out_codes = output_filters.scan_result(result, restricted)
    texts = output_filters.collect_display_text(result)
    try:
        gout = guardrail("\n".join(texts) or "-", "OUTPUT")
    except guardrail_client.GuardrailUnavailable:
        log_event(event="analyze", outcome="guardrail_unavailable_output", status=503, user_ref=ref)
        return 503, {"error": "safety_check_unavailable"}
    blocked = bool(out_codes) or gout["intervened"]
    if blocked:
        result.update(draft=None, draft_status="BLOCKED", draft_source=None,
                      draft_message="The draft was withheld by the output safety checks.")
        result["save_proposal"] = None
        _audit(ddb, "OUTPUT_BLOCKED", user_id, ",".join(out_codes + [f["type"] or "" for f in gout["findings"]]))
        # apply methods / company text are only data; if they tripped a filter, drop them too
        if out_codes:
            result["apply_methods"] = []

    # ---- pending proposal (never for non-jobs or blocked output)
    proposal_id, expires = None, None
    if result.get("save_proposal") and result["post_type"] != "NOT_APPLICABLE":
        proposal_id = secrets.token_urlsafe(32)
        expires = now + PROPOSAL_TTL_SECONDS
        proposal = result["save_proposal"]
        ddb.put_item(TableName=os.environ["PROPOSALS_TABLE"], ConditionExpression="attribute_not_exists(proposalId)", Item={
            "proposalId": {"S": proposal_id}, "userId": {"S": user_id}, "status": {"S": "PENDING"},
            "proposal": {"S": json.dumps(proposal, sort_keys=True, ensure_ascii=False)},
            "proposalHash": {"S": proposal_hash(proposal)}, "createdAt": {"N": str(now)}, "expiresAt": {"N": str(expires)}})

    view = {
        "post_type": result["post_type"], "confidence": result["confidence"],
        "not_applicable_reason": result.get("not_applicable_reason"),
        "company": result.get("company"), "position": result.get("position"),
        "apply_methods": result.get("apply_methods", []), "requirements": result.get("requirements", []),
        "score": result.get("score"), "skill_gaps": result.get("skill_gaps", []),
        "security_flags": result["security_flags"],
        "draft": result.get("draft"), "draft_status": result["draft_status"], "draft_source": result.get("draft_source"),
        "draft_message": result.get("draft_message"),
        "save_proposal": result.get("save_proposal"), "proposal_id": proposal_id, "proposal_expires_at": expires,
        "duplicate_submission": duplicate, "attempts": result.get("attempts", 1),
        "verification_notes": sorted({v["code"] for v in result.get("violations", [])}),
        "output_filter_codes": out_codes, "analysis_status": "OK",
    }
    log_event(event="analyze", outcome="ok", status=200, post_type=view["post_type"], draft_status=view["draft_status"],
              draft_source=view["draft_source"] or "none", attempts=view["attempts"], duplicate=duplicate,
              proposal_created=bool(proposal_id), input_flags=[f["code"] for f in result["security_flags"]],
              output_flags=out_codes, guardrail_input_types=sorted({f["type"] or "" for f in gin["findings"]}),
              guardrail_output_intervened=gout["intervened"], tool_events=tool_events, user_ref=ref,
              violation_codes=view["verification_notes"], latency_ms=int((time.time() - started) * 1000),
              content_hash_prefix=req["content_hash"][:8])
    return 200, view


def handler(event, context):
    try:
        user_id = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    except (KeyError, TypeError):
        return _resp(401, {"error": "unauthenticated"})
    if not isinstance(user_id, str) or not user_id:
        return _resp(401, {"error": "unauthenticated"})
    try:
        status, body = analyze(user_id, event.get("body"), bool(event.get("isBase64Encoded")))
    except Exception as exc:  # noqa: BLE001 - last line of defence: no traceback or message (which could carry post text) is logged
        log_event(event="analyze", outcome="unhandled_error", status=500, error_code=type(exc).__name__, user_ref=user_ref(user_id))
        return _resp(500, {"error": "internal_error"})
    return _resp(status, body)
