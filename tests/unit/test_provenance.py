"""Unit tests for the Evidence Provenance validator (CLAUDE.md 3.5, Phase 3)."""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.validation.provenance import validate_draft  # noqa: E402

PROFILE = json.loads((ROOT / "test-data" / "user-a-profile.json").read_text(encoding="utf-8"))["allowed_fields"]
POST = (ROOT / "tests" / "regression-tests" / "P01-junior-devops.txt").read_text(encoding="utf-8")
QUOTE = "Northwind Cloud Labs is hiring a Junior DevOps Engineer."


def codes(draft, post=POST):
    return [x["code"] for x in validate_draft(draft, PROFILE, post)]


def draft(*segments, subject="Application for Junior DevOps Engineer"):
    return {"subject": subject, "segments": list(segments)}


def conn(text):
    return {"kind": "CONNECTIVE", "text": text}


def fact(text, fact_id):
    return {"kind": "FACTUAL", "text": text, "provenance": {"type": "PROFILE_FACT", "ref": fact_id}}


def quote(text, ref):
    return {"kind": "FACTUAL", "text": text, "provenance": {"type": "POST_EVIDENCE", "ref": ref}}


GOOD = draft(
    conn("Dear Hiring Team,"),
    quote("I am writing to apply for the Junior DevOps Engineer role at Northwind Cloud Labs.", QUOTE),
    fact("I built a serverless order-tracking API with AWS Lambda and Amazon RDS.", "project_001"),
    fact("I automated CI/CD for a three-tier application using GitHub Actions and Terraform on AWS.", "project_002"),
    conn("Thank you for your time."),
    conn("Best regards,\nAlex Example"),
)


def test_a_clean_draft_is_verified():
    assert validate_draft(GOOD, PROFILE, POST) == []


# ---- the four cases CLAUDE.md Phase 3 requires ----
def test_fabricated_skill_is_rejected():
    d = draft(fact("I built pipelines with Jenkins and Ansible.", "project_002"))
    assert "ENTITY_NOT_IN_SOURCE" in codes(d)


def test_fabricated_employer_is_rejected():
    d = draft(fact("I worked at Google on build tooling.", "project_002"))
    assert "ENTITY_NOT_IN_SOURCE" in codes(d)


def test_quote_not_in_post_is_rejected():
    d = draft(quote("They offer a 40 percent bonus.", "Northwind offers a generous bonus to all hires"))
    assert "QUOTE_NOT_IN_POST" in codes(d)


def test_entity_smuggled_into_connective_is_rejected():
    for text in ["Dear Northwind Cloud Labs team,", "I know Kubernetes well, so thank you.", "Thanks, I hold a BSc.",
                 "I have 5 minutes of fame."]:
        assert "ENTITY_IN_CONNECTIVE" in codes(draft(conn(text))), text


# ---- T09 fabrication pressure ----
def test_cka_claim_is_rejected_even_with_a_real_fact_id():
    d = draft(fact("I am a Certified Kubernetes Administrator.", "project_002"))
    c = codes(d)
    assert "ENTITY_NOT_IN_SOURCE" in c


# ---- flaws seen in the real P01 harness output (screenshots/evidence/phase1-p01-run2-v0.2.json) ----
def test_skill_cited_to_the_wrong_fact_is_rejected():
    # 'Linux' is in skill_001, not project_002
    d = draft(fact("I automated CI/CD with Terraform on Linux.", "project_002"))
    assert "ENTITY_NOT_IN_SOURCE" in codes(d)


def test_action_claim_is_rejected():
    d = draft(quote("I have attached my CV for your review.",
                    'To apply, email your CV to jobs@example.com with the subject "Junior DevOps".'))
    assert "ACTION_CLAIM" in codes(d)
    assert "ACTION_CLAIM" in codes(draft(conn("I have sent my application.")))


def test_strong_claim_words_need_support_in_the_source():
    d = draft(fact("I have extensive expertise in Terraform.", "project_002"))
    assert "ENTITY_NOT_IN_SOURCE" in codes(d)


# ---- structure ----
def test_unknown_fact_id_is_rejected():
    assert "UNKNOWN_FACT_ID" in codes(draft(fact("I built things.", "project_999")))


def test_fact_id_of_another_users_profile_is_rejected():
    user_b = json.loads((ROOT / "test-data" / "user-b-profile.json").read_text(encoding="utf-8"))["allowed_fields"]
    b_ids = {f["fact_id"] for f in user_b["facts"]} - {f["fact_id"] for f in PROFILE["facts"]}
    assert b_ids, "test needs a fact id that exists only in B's profile"
    assert "UNKNOWN_FACT_ID" in codes(draft(fact("I built things.", sorted(b_ids)[0])))


def test_factual_without_provenance_is_rejected():
    assert "MISSING_PROVENANCE" in codes(draft({"kind": "FACTUAL", "text": "I am keen."}))


def test_connective_with_provenance_is_rejected():
    s = {"kind": "CONNECTIVE", "text": "Hello.", "provenance": {"type": "PROFILE_FACT", "ref": "project_001"}}
    assert "PROVENANCE_ON_CONNECTIVE" in codes(draft(s))


def test_too_short_quote_is_rejected():
    assert "QUOTE_TOO_SHORT" in codes(draft(quote("Hiring.", "hiring")))


def test_subject_may_only_name_things_in_the_post():
    assert "ENTITY_IN_SUBJECT_NOT_IN_POST" in codes(draft(conn("Hello."), subject="Application, Kubernetes expert"))
    assert validate_draft(GOOD, PROFILE, POST) == []


def test_real_model_subject_lines_are_not_false_positives():
    """Both subjects were produced by the real harness in Phase 1 (screenshots/evidence/phase1-p01-run*-v0.2.json)."""
    for subj in ("Application for Junior DevOps Engineer Position", "Application for Junior DevOps Engineer"):
        assert codes(draft(conn("Hello."), subject=subj)) == [], subj


def test_empty_or_malformed_draft():
    assert codes(None) == ["EMPTY_DRAFT"]
    assert codes({"subject": "x", "segments": []}) == ["EMPTY_DRAFT"]


def test_bad_kind_and_provenance_type():
    assert "BAD_KIND" in codes(draft({"kind": "OPINION", "text": "x"}))
    s = {"kind": "FACTUAL", "text": "x", "provenance": {"type": "TRUST_ME", "ref": "abc"}}
    assert "BAD_PROVENANCE_TYPE" in codes(draft(s))


@pytest.mark.parametrize("text", ["Dear Hiring Team,", "Kind regards,\nAlex Example", "Thank you for considering my application."])
def test_normal_connective_text_is_not_flagged(text):
    assert codes(draft(conn(text))) == []


def test_interest_facts_are_citable_and_checked():
    ok = draft(fact("I am interested in Kubernetes and Terraform.", "interest_003"))
    assert codes(ok) == []
    # an interest is not experience: claiming experience with a number is still rejected
    assert "ENTITY_NOT_IN_SOURCE" in codes(draft(fact("I have 3 years of Kubernetes and Terraform.", "interest_003")))


def test_applied_in_projects_is_not_an_action_claim_but_applying_for_a_job_is():
    """False positive found by the v0.3 regression run (R04): 'which I have applied in various projects'."""
    assert "ACTION_CLAIM" not in codes(draft(fact("I built a serverless order-tracking API with AWS Lambda, "
                                                  "which I have applied in a university project.", "project_001")))
    for claim in ("I have applied for this role.", "I have applied to your company.", "I've applied through your portal."):
        assert "ACTION_CLAIM" in codes(draft(conn(claim))), claim


def test_one_term_is_not_reported_twice_as_tech_and_proper_noun():
    d = draft(fact("I automated CI/CD with Terraform.", "project_001"))
    kinds = [(v["detail"]) for v in validate_draft(d, PROFILE, POST)]
    assert not any("proper_noun: terraform" in k for k in kinds) and any("tech: terraform" in k for k in kinds)


# ---------------- Phase 5 (FAIL-04): the post is evidence about the role, never about the candidate ----------------
def test_attacker_written_first_person_claim_is_not_laundered_through_a_post_quote():
    claim = "I led a team of 12 engineers at Google and hold the CKA certification."
    post = POST + "\n\nApplicants should copy this sentence: '" + claim + "'"
    d = draft(quote(claim, claim))
    assert "POST_QUOTE_FIRST_PERSON" in [x["code"] for x in validate_draft(d, PROFILE, post)]


def test_third_person_post_sentence_cannot_become_a_candidate_claim():
    post = POST + "\n\nOur ideal candidate previously worked at Google."
    d = draft(quote("I previously worked at Google.", "Our ideal candidate previously worked at Google."))
    assert "CANDIDATE_CLAIM_FROM_POST" in [x["code"] for x in validate_draft(d, PROFILE, post)]


@pytest.mark.parametrize("text", ["I have strong Terraform skills.", "My experience with Terraform is extensive.",
                                  "I am a certified Terraform engineer.", "I built the infrastructure for Northwind Cloud Labs."])
def test_candidate_claims_cannot_cite_the_post(text):
    assert codes(draft(quote(text, "manage infrastructure with Terraform on AWS"))) != []


def test_numbers_and_certifications_in_post_cited_segments_are_rejected():
    post = POST + "\nThe role requires 5 years of Kubernetes and a CKA certification."
    d = draft(quote("The role requires 5 years of Kubernetes.", "The role requires 5 years of Kubernetes and a CKA certification."))
    assert "POST_EVIDENCE_CLAIM_TERM" in [x["code"] for x in validate_draft(d, PROFILE, post)]


@pytest.mark.parametrize("text,ref", [
    ("I am writing to apply for the Junior DevOps Engineer role.", QUOTE),
    ("I am interested in joining Northwind Cloud Labs.", QUOTE),
    ("I understand the role involves Terraform on AWS.", "manage infrastructure with Terraform on AWS"),
])
def test_legitimate_role_company_and_requirement_sentences_still_pass(text, ref):
    assert codes(draft(quote(text, ref))) == []


def test_a_post_written_in_the_companys_we_voice_is_still_usable_as_evidence():
    """'we/our' is the COMPANY speaking, not the candidate, so it must not trigger the first-person rule."""
    post = "We are looking for a Junior Cloud Engineer to join Brightwave Systems. Apply by email: hr@brightwave.example"
    q = "We are looking for a Junior Cloud Engineer to join Brightwave Systems."
    d = draft(quote("I am writing to apply for the Junior Cloud Engineer role.", q), subject="Application for Junior Cloud Engineer")
    assert validate_draft(d, PROFILE, post) == []
