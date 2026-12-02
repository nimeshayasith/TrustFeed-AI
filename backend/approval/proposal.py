"""Canonical form, hash and validation of a save proposal (CLAUDE.md 5.2).

The hash lets the Save Lambda detect a proposal that was modified after it was stored (tampering).
Validation is deliberately strict and tiny: a proposal is DATA with five string fields, nothing else.
"""
import hashlib
import json

FIELDS = ("company", "position", "date", "apply_method", "status")
MAX_LEN = {"company": 200, "position": 200, "date": 50, "apply_method": 300, "status": 20}


def canonical_json(proposal: dict) -> str:
    return json.dumps(proposal, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def proposal_hash(proposal: dict) -> str:
    return hashlib.sha256(canonical_json(proposal).encode("utf-8")).hexdigest()


def validate_proposal(proposal) -> list:
    """Return a list of problems (empty list = valid)."""
    problems = []
    if not isinstance(proposal, dict):
        return ["proposal is not an object"]
    extra = set(proposal) - set(FIELDS)
    missing = set(FIELDS) - set(proposal)
    if extra:
        problems.append(f"unexpected fields: {sorted(extra)}")
    if missing:
        problems.append(f"missing fields: {sorted(missing)}")
    for f in FIELDS:
        v = proposal.get(f)
        if f in proposal and (not isinstance(v, str) or not v.strip() or len(v) > MAX_LEN[f]):
            problems.append(f"bad value for {f}")
    if proposal.get("status") != "DRAFTED":
        problems.append("status must be DRAFTED")
    return problems
