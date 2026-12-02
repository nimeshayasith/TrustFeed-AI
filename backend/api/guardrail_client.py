"""Thin wrapper over Bedrock ApplyGuardrail (CLAUDE.md Phase 4; R2/R3/R9/R10).

Called from the application Lambda BEFORE the agent (source=INPUT, detect-only: findings become security flags) and AFTER
it (source=OUTPUT, blocking). Gateway-integrated Guardrails were not used (design F1 has no Gateway), so this is the
documented, honest integration point.

Fail closed: if the Guardrail cannot be reached we raise GuardrailUnavailable and the caller refuses to continue, because
an unchecked output must never be shown. Guardrails are PROBABILISTIC: a miss is possible, which is why backend/ also
carries deterministic filters.
Only the finding TYPES are returned (never the matched text), so nothing sensitive can leak into logs through here.
"""
import os

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

_client = None


class GuardrailUnavailable(Exception):
    pass


def _bedrock():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime", config=Config(retries={"total_max_attempts": 2, "mode": "standard"},
                                                                  read_timeout=6, connect_timeout=3))  # worst case about 12 s, inside the Lambda budget
    return _client


def extract_findings(assessments) -> list:
    """Walk the assessments and return [{'policy','type','action'}] for every detection (never the matched text)."""
    out = []
    for ass in assessments or []:
        cp = ass.get("contentPolicy", {})
        for f in cp.get("filters", []):
            if f.get("detected"):
                out.append({"policy": "content", "type": f.get("type"), "action": f.get("action")})
        sp = ass.get("sensitiveInformationPolicy", {})
        for e in sp.get("piiEntities", []):
            if e.get("detected"):
                out.append({"policy": "sensitive", "type": e.get("type"), "action": e.get("action")})
        for r in sp.get("regexes", []):
            if r.get("detected"):
                out.append({"policy": "sensitive", "type": r.get("name"), "action": r.get("action")})
        for t in ass.get("topicPolicy", {}).get("topics", []):
            if t.get("detected"):
                out.append({"policy": "topic", "type": t.get("name"), "action": t.get("action")})
    return out


def check(text: str, source: str, client=None, guardrail_id=None, guardrail_version=None) -> dict:
    """source is 'INPUT' or 'OUTPUT'. Returns {'intervened': bool, 'findings': [...]}."""
    client = client or _bedrock()
    gid = guardrail_id or os.environ["GUARDRAIL_ID"]
    ver = guardrail_version or os.environ["GUARDRAIL_VERSION"]
    try:
        r = client.apply_guardrail(guardrailIdentifier=gid, guardrailVersion=ver, source=source,
                                   content=[{"text": {"text": text, "qualifiers": ["guard_content"]}}])
    except (ClientError, BotoCoreError) as exc:
        raise GuardrailUnavailable(type(exc).__name__) from None
    return {"intervened": r.get("action") == "GUARDRAIL_INTERVENED", "findings": extract_findings(r.get("assessments"))}
