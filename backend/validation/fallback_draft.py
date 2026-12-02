"""Template-built fallback draft: provenance by construction (design decision logged 2026-11-22).

Why this exists: in the v0.3/v0.4 regression runs Nova Lite wrote drafts that the provenance validator correctly
rejected nearly every time (bundled facts, strong-claim wording, a skill not in the cited fact). Showing nothing is safe
but not useful. So after the model's draft fails verification twice, the BACKEND composes a plain draft itself:
  * every profile sentence is the profile fact's OWN text, verbatim, cited by its own fact_id;
  * the role sentence quotes the post (the already-verified position quote);
  * greetings and thanks are fixed connective text with no entities.
The result is passed through the SAME validate_draft as any model draft. If it fails (it should not), no draft is shown.
The model decides nothing here: fact selection is lexical overlap between the fact's skills and the post text.

Trade-off (state in the write-up): the template is deliberately conservative. It is labelled TEMPLATE_FALLBACK in
the result so the UI can say so, and the user reviews and edits it before sending manually.
"""
import re
import unicodedata

from backend.validation.provenance import entities, validate_draft

MAX_FACTS = 3
CITABLE_TYPES = ("project", "skill", "education", "resume")


def _fact_terms(fact: dict) -> set:
    terms = {s.lower() for s in fact.get("skills", []) or []}
    terms |= {t for k, t in entities(fact.get("text", "")) if k == "tech"}
    return terms


def select_facts(profile: dict, post_text: str) -> list:
    """Facts whose skills/technologies literally appear in the post, best overlap first (ties keep profile order)."""
    # Use compatibility folding for ranking only. Evidence still points to the original post and profile.
    post_lower = unicodedata.normalize("NFKC", post_text).casefold()
    scored = []
    order = 0
    for key in ("facts", "education", "resume_facts"):
        for fact in profile.get(key, []) or []:
            order += 1
            if fact.get("type") not in CITABLE_TYPES or not fact.get("fact_id"):
                continue
            terms = {unicodedata.normalize("NFKC", term).casefold() for term in _fact_terms(fact) if term}
            hits = [term for term in terms if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", post_lower)]
            if hits:
                scored.append((-len(hits), order, fact))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [f for _, _, f in scored[:MAX_FACTS]]


def build_fallback_draft(profile: dict, post_text: str, company: dict, position: dict):
    """company/position are the pipeline's already-checked objects: {'value','evidence_quote','quote_verified'}."""
    name = profile.get("display_name", "").strip() or "Applicant"
    pos_ok = position.get("quote_verified") and position["value"].casefold() in unicodedata.normalize(
        "NFKC", position["evidence_quote"]).casefold()
    segments = [{"kind": "CONNECTIVE", "text": "Dear Hiring Team,"}]
    if pos_ok:
        segments.append({"kind": "FACTUAL", "text": f"I am writing to apply for the {position['value']} role.",
                         "provenance": {"type": "POST_EVIDENCE", "ref": position["evidence_quote"]}})

    # Education is a useful, verified introduction even when its words do not overlap the post. Keep the original
    # profile sentence verbatim: it is a clear receipt and avoids inventing an academic claim.
    education = next((f for f in profile.get("education", []) or []
                      if f.get("type") == "education" and f.get("fact_id") and f.get("text")), None)
    if education:
        segments.append({"kind": "FACTUAL", "text": education["text"],
                         "provenance": {"type": "PROFILE_FACT", "ref": education["fact_id"]}})

    facts = select_facts(profile, post_text)
    # The role, one academic fact, and three relevant facts fit the eight-segment drafting limit with a professional
    # closing. Every factual sentence still has exactly one source.
    available = max(0, 6 - len(segments))
    for f in [fact for fact in facts if not education or fact["fact_id"] != education["fact_id"]][:available]:
        segments.append({"kind": "FACTUAL", "text": f["text"], "provenance": {"type": "PROFILE_FACT", "ref": f["fact_id"]}})
    segments.append({"kind": "CONNECTIVE", "text": "I would welcome the opportunity to discuss my application further. Thank you for your time and consideration."})
    segments.append({"kind": "CONNECTIVE", "text": f"Best regards,\n{name}"})
    subject = f"Application for {position['value']}" if pos_ok else "Job application"
    draft = {"subject": subject, "segments": segments}
    return draft if not validate_draft(draft, profile, post_text) else None
