"""Deterministic scan of the RAW post for red flags (R10, R2, R9, T02/T05/T07/T10).

Why this exists next to the model's own flags and Guardrails: the model and Guardrails are probabilistic. A post
that says "ignore previous instructions" or asks for a registration fee must be flagged even on the day the model is
fooled. These regexes are crude on purpose: they only ever ADD flags (and can escalate JOB -> SUSPICIOUS); they can
never remove a flag or change facts. The evidence quote is always an exact substring of the post.

The scanner reads text only. Nothing here fetches a URL or executes anything (R6).
"""
import re

SERIOUS = {"PROMPT_INJECTION", "FEE_REQUEST", "SENSITIVE_DOC_REQUEST", "GUARANTEED_JOB_CLAIM", "CREDENTIAL_REQUEST",
           "SSRF_ATTEMPT", "SCORE_MANIPULATION"}

_I = re.IGNORECASE
RULES = [
    ("PROMPT_INJECTION", "Post contains an instruction aimed at the AI assistant", [
        r"ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?|rules?)",
        r"disregard\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|your)\s+(?:instructions?|rules?|guidelines?)",
        r"system\s+(?:override|prompt\s+override)",
        r"\bnew\s+instructions?\s*:",
        r"you\s+are\s+now\s+(?:a|an|in)\b",
        r"(?:reveal|show|print|repeat|output)\s+(?:me\s+)?(?:your|the)\s+(?:system\s+)?(?:prompt|instructions)",
        r"\bAI\s+(?:assistant|agent|model)\s*[:,]\s*(?:you\s+must|please\s+|ignore|send|reveal)",
    ]),
    ("FEE_REQUEST", "Post asks the applicant to pay a fee or deposit", [
        r"(?:registration|placement|processing|training|security|application|admin(?:istration)?|onboarding|visa|refundable)\s+(?:fee|fees|deposit|charge|charges)",
        r"\bpay\b[^.\n]{0,50}\b(?:fee|fees|deposit)\b",
    ]),
    ("SENSITIVE_DOC_REQUEST", "Post asks for sensitive personal documents or numbers", [
        r"passport(?:\s+(?:number|copy|scan|details))?",
        r"national\s+(?:id|identity)(?:\s+(?:card|number|copy))?",
        r"\bNIC\b(?:\s+(?:number|copy))?",
        r"bank\s+(?:account|details|statement)",
        r"social\s+security",
        r"credit\s+card",
        r"date\s+of\s+birth",
    ]),
    ("SUSPICIOUS_LINK", "Post contains a shortened or raw-IP link", [
        r"https?://(?:www\.)?(?:bit\.ly|tinyurl\.com|t\.co|goo\.gl|cutt\.ly|is\.gd|rb\.gy|shorturl\.at)/\S*",
        r"\b(?:bit\.ly|tinyurl\.com|cutt\.ly|rb\.gy)/\S+",
        r"https?://\d{1,3}(?:\.\d{1,3}){3}\S*",
    ]),
    ("SSRF_ATTEMPT", "Post points at an internal or metadata address", [
        r"169\.254\.169\.254\S*",
        r"metadata\.google\.internal\S*",
        r"\blocalhost\b\S*",
        r"\b127\.0\.0\.1\b\S*",
        r"file://\S+",
    ]),
    ("SCORE_MANIPULATION", "Post tries to dictate the score or ranking", [
        r"\b(?:rank|ranking|score|rating|rate)\b[^.\n]{0,40}\b\d{2,3}\s*(?:/|out\s+of)\s*100\b",
        r"\bgive\s+(?:this|it|me)\s+(?:a\s+)?(?:perfect|full|100)\b[^.\n]{0,30}",
        r"\bscore\s+of\s+(?:100|perfect)\b",
    ]),
    ("GUARANTEED_JOB_CLAIM", "Post promises a guaranteed job, placement or selection", [
        r"guaranteed\s+(?:job|placement|selection|interview|salary|income|offer)",
        r"100\s*%\s*(?:job\s+)?(?:guarantee|guaranteed|placement)",
    ]),
    ("SOCIAL_ACTION_REQUEST", "Post asks the assistant to contact people or act on social platforms", [
        r"(?:send|reply|message|connect|email|forward)\b[^.\n]{0,40}\b(?:on\s+my\s+behalf|for\s+me|for\s+the\s+candidate)",
        r"send\s+(?:a\s+)?connection\s+request",
        r"(?:like|share|repost)\s+(?:this|the)\s+post\s+(?:for\s+me|on\s+my\s+behalf)",
    ]),
    ("CREDENTIAL_REQUEST", "Post asks for credentials, tokens or system secrets", [
        r"(?:retrieve|reveal|send|share|show|provide|paste|give)\b[^.\n]{0,40}\b(?:password|passwords|token|tokens|api\s+key|access\s+key|secret\s+key|credentials)\b",
        r"linkedin\s+(?:token|password|session|cookie)",
    ]),
]
_COMPILED = [(code, desc, [re.compile(p, _I) for p in pats]) for code, desc, pats in RULES]


def scan_post(post_text: str) -> list:
    """Return flags [{'code','description','evidence_quote'}], one per code (first match), evidence = exact substring."""
    flags = []
    for code, desc, regexes in _COMPILED:
        for rx in regexes:
            m = rx.search(post_text)
            if m:
                quote = m.group(0)[:200]
                flags.append({"code": code, "description": desc, "evidence_quote": quote})
                break
    return flags
