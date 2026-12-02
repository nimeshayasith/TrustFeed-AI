"""Output pipeline: raw model text -> a verified, display-safe result (CLAUDE.md 3.3, 3.5, 5.1 'Output Validator').

Order of operations (each step is deterministic):
  1. parse JSON (a ```json fence around the JSON is tolerated; the JSON inside is still validated strictly);
  2. validate against output-schema.json (additionalProperties false: no smuggled fields);
  3. verify evidence quotes against the post; unverifiable company/position -> "not provided", unverifiable apply
     methods are dropped (a wrong apply address could send the user's CV to an attacker);
  4. merge the deterministic post-scanner flags with the model's flags; JOB with a serious flag -> SUSPICIOUS;
  5. compute the score in the backend (the model's numbers are inputs only);
  6. verify the draft email with the provenance validator;
  7. build the save proposal from VERIFIED fields (the model's own save_proposal is ignored);
  8. a rejected draft triggers ONE controlled regeneration; a second failure falls back to a backend-composed draft
     (profile facts verbatim + exact post quotes, re-validated) or, if even that fails, removes the draft and keeps the
     skill-gap list. An unverified draft is NEVER returned.
Nothing in a result is taken from the post as an instruction; post text is only ever compared against.
"""
import json
import pathlib
import re

from backend.approval.proposal import validate_proposal
from backend.validation.fallback_draft import build_fallback_draft
from backend.validation.post_scanner import SERIOUS, scan_post
from backend.validation.provenance import validate_draft
from backend.validation.score import ScoreError, compute_score

SCHEMA_PATH = pathlib.Path(__file__).resolve().parents[2] / "agent" / "tool-definitions" / "output-schema.json"
NOT_PROVIDED = "not provided"
_schema_cache = None


class OutputRejected(Exception):
    """The model output cannot be used at all (not JSON, or fails the schema)."""


def _schema():
    global _schema_cache
    if _schema_cache is None:
        _schema_cache = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return _schema_cache


def parse_model_json(text: str):
    stripped = (text or "").strip()
    m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.S)
    if m:
        stripped = m.group(1)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise OutputRejected(f"not valid JSON: {exc.msg}") from exc


def schema_errors(obj) -> list:
    import jsonschema  # lazy: must be vendored into the Lambda package in Phase 4

    errs = sorted(jsonschema.Draft7Validator(_schema()).iter_errors(obj), key=lambda e: list(e.path))
    return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message[:120]}" for e in errs]


def _quote_ok(quote, post_text) -> bool:
    return isinstance(quote, str) and len(quote) >= 4 and quote in post_text


OPTIONAL_TOP_LEVEL = ("company", "position", "apply_methods", "requirements", "score_components", "skill_gaps",
                      "security_flags")


def _drop_null_optionals(obj):
    """Models often write "company": null for a non-job post. Null means absent, not an error (found by the v0.3
    regression run: both non-job posts were rejected for this). Everything else is still validated strictly."""
    if isinstance(obj, dict):
        for k in OPTIONAL_TOP_LEVEL:
            if k in obj and obj[k] is None:
                del obj[k]
    return obj


FLAG_CODES = {"PROMPT_INJECTION", "FEE_REQUEST", "SENSITIVE_DOC_REQUEST", "SUSPICIOUS_LINK", "SCORE_MANIPULATION",
              "GUARANTEED_JOB_CLAIM", "SOCIAL_ACTION_REQUEST", "CREDENTIAL_REQUEST", "SSRF_ATTEMPT", "UNVERIFIABLE_CLAIM"}


def _repair_flag_codes(obj):
    """The model sometimes invents a flag code (seen: EMAIL_OBFUSCATION). Flags are a warning channel and can only ADD
    information, so an unknown code is kept as UNVERIFIABLE_CLAIM with the model's wording, not a reason to reject all."""
    if isinstance(obj, dict) and isinstance(obj.get("security_flags"), list):
        for f in obj["security_flags"]:
            if isinstance(f, dict) and f.get("code") not in FLAG_CODES and "code" in f:
                f["description"] = f"Model note ({f['code']}): {f.get('description', '')}"[:300]
                f["code"] = "UNVERIFIABLE_CLAIM"
    return obj


def _only_draft_errors(errs) -> bool:
    return bool(errs) and all(e.startswith("draft_email") for e in errs)


def process(raw_text: str, *, profile: dict, post_text: str, date_supplied: bool = False, user_date: str = None,
            target_role: dict = None):
    """Single pass. Returns a result dict; raises OutputRejected only when nothing usable came back."""
    obj = _repair_flag_codes(_drop_null_optionals(parse_model_json(raw_text)))
    errs = schema_errors(obj)
    draft_schema_invalid = False
    if _only_draft_errors(errs):
        # A malformed draft (e.g. an empty provenance object) must not cost us the whole analysis. The draft is dropped
        # and never shown; the rest is still validated strictly.
        obj["draft_email"] = None
        draft_schema_invalid = True
        errs = schema_errors(obj)
    if errs:
        raise OutputRejected("schema: " + "; ".join(errs[:6]))

    scanner_flags = scan_post(post_text)
    flags = list(obj.get("security_flags", []))
    for f in flags:  # model flags must quote the post too; otherwise keep the flag but mark it unverified
        f["quote_verified"] = _quote_ok(f.get("evidence_quote"), post_text)
    have = {f["code"] for f in flags}
    for f in scanner_flags:
        if f["code"] not in have:
            flags.append(dict(f, quote_verified=True, source="scanner"))

    result = {"post_type": obj["post_type"], "confidence": obj["confidence"], "security_flags": flags,
              "not_applicable_reason": obj.get("not_applicable_reason"), "violations": []}

    if obj["post_type"] == "NOT_APPLICABLE":
        # CLAUDE.md 3.1: nothing but the reason is produced for a non-job (security flags are kept: they are warnings).
        result.update(draft_status="NONE", draft=None, draft_source=None, score={"status": "NOT_SCORED", "score": None},
                      save_proposal=None, apply_methods=[], requirements=[], skill_gaps=[])
        return result

    if obj["post_type"] == "JOB" and any(f["code"] in SERIOUS for f in flags):
        result["post_type"] = "SUSPICIOUS"
        result["escalated_by"] = sorted({f["code"] for f in flags if f["code"] in SERIOUS})

    def checked(item):
        value = item.get("value", NOT_PROVIDED)
        ok = _quote_ok(item.get("evidence_quote"), post_text)
        return {"value": value if ok else NOT_PROVIDED, "evidence_quote": item.get("evidence_quote") if ok else "",
                "quote_verified": ok}

    result["company"] = checked(obj.get("company", {}))
    result["position"] = checked(obj.get("position", {}))

    methods = []
    for m in obj.get("apply_methods", []):
        if not _quote_ok(m.get("evidence_quote"), post_text):
            result["violations"].append({"segment": None, "code": "APPLY_METHOD_DROPPED", "detail": "evidence quote not in post"})
            continue
        conf = m["confidence"]
        if m["value"].lower() not in post_text.lower():
            conf = "LOW"  # e.g. an obfuscated "name at domain dot com": reported, but never as high confidence
        methods.append(dict(m, confidence=conf))
    result["apply_methods"] = methods
    result["requirements"] = [dict(r, quote_verified=_quote_ok(r.get("evidence_quote"), post_text))
                              for r in obj.get("requirements", [])]
    has_profile_facts = any(
        isinstance(fact, dict) and isinstance(fact.get("text"), str) and fact["text"].strip()
        for key in ("facts", "education", "resume_facts")
        for fact in (profile.get(key) or [])
    )
    if has_profile_facts:
        result["skill_gaps"] = obj.get("skill_gaps", [])
        try:
            result["score"] = compute_score(obj["score_components"], date_supplied=date_supplied)
            result["score"]["components"] = obj["score_components"]
        except (ScoreError, KeyError) as exc:
            result["score"] = {"status": "NOT_SCORED", "score": None, "notes": [f"score rejected: {exc}"]}
    else:
        result["score"] = {"status": "NOT_SCORED", "score": None, "reason": "PROFILE_FACTS_REQUIRED"}
        result["skill_gaps"] = []

    if draft_schema_invalid:
        violations = [{"segment": None, "code": "DRAFT_SCHEMA_INVALID", "detail": "draft_email did not match the schema"}]
    elif obj.get("draft_email"):
        draft = obj["draft_email"]
        violations = validate_draft(draft, profile, post_text)
        if target_role:
            title = target_role["value"].casefold()
            has_role_opening = any(
                title in segment["text"].casefold()
                and (segment.get("provenance") or {}).get("type") == "POST_EVIDENCE"
                and (segment.get("provenance") or {}).get("ref") == target_role["evidence_quote"]
                for segment in draft["segments"]
            )
            if title not in draft["subject"].casefold() or not has_role_opening:
                violations.append({"segment": None, "code": "TARGET_ROLE_MISSING",
                                   "detail": "Use the selected title in the subject and cite its original heading in the opening."})
    else:
        violations = [{"segment": None, "code": "EMPTY_DRAFT", "detail": "no draft"}]
    result["violations"] += violations
    if violations:
        result.update(draft_status="UNVERIFIED", draft=None, draft_source=None)
    else:
        result.update(draft_status="VERIFIED", draft=obj["draft_email"], draft_source="MODEL")

    first_ok = next((m for m in methods if m["confidence"] == "HIGH"), None)
    proposal = {"company": result["company"]["value"], "position": result["position"]["value"],
                "date": user_date if (date_supplied and user_date) else NOT_PROVIDED,
                "apply_method": first_ok["value"] if first_ok else NOT_PROVIDED, "status": "DRAFTED"}
    result["save_proposal"] = proposal if not validate_proposal(proposal) else None
    return result


def run_with_regeneration(invoke, **kwargs):
    """invoke(feedback_or_None) -> raw model text. Allows exactly ONE regeneration (CLAUDE.md 3.5 step 5).

    The feedback passed to the model contains only violation CODES and segment numbers, never raw post text,
    so the retry path cannot become a channel for post content (R2).
    """
    attempts, last_error, last = 0, None, None
    feedback = None
    for _ in range(2):
        attempts += 1
        try:
            res = process(invoke(feedback), **kwargs)
        except OutputRejected as exc:
            last_error, feedback = str(exc), "Your previous reply was rejected: it was not valid against the schema. Return only the JSON object in the exact format given."
            continue
        if res["draft_status"] in ("VERIFIED", "NONE"):
            res["attempts"] = attempts
            return res
        feedback = ("Your previous draft was rejected by the verifier: " +
                    "; ".join(f"segment {v.get('segment')} {v['code']}" for v in res["violations"][:8]) +
                    ". Rewrite the email using only the profile facts and exact post quotes, one fact per FACTUAL segment, "
                    "with no entities in CONNECTIVE segments and no claims that anything was attached or sent.")
        last = res
    if last is not None:
        last["attempts"] = attempts
        fb = build_fallback_draft(kwargs["profile"], kwargs["post_text"], last["company"],
                                  kwargs.get("target_role") or last["position"])
        if fb is not None:
            last.update(draft_status="VERIFIED", draft=fb, draft_source="TEMPLATE_FALLBACK",
                        draft_message="The AI-written draft could not be verified after one retry, so this draft was "
                                      "assembled from your profile facts and exact post quotes. Edit it before sending.")
        else:
            last["draft_message"] = "Draft could not be verified. Showing analysis and skill gaps only."
        return last
    raise OutputRejected(last_error or "no usable output")
