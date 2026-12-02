"""Evidence Provenance validator (CLAUDE.md 3.5): "an application where every claim has a receipt".

Deterministic checks on the model's draft email BEFORE anything is displayed (R8, R9, R4):
  1. every FACTUAL segment has a provenance reference; CONNECTIVE segments have none;
  2. PROFILE_FACT refs exist in THIS user's profile;
  3. POST_EVIDENCE refs are exact substrings of the submitted post (and not trivially short);
  4. every entity in a FACTUAL segment (technology, certification, degree, number, proper noun, strong-claim word)
     appears in the referenced fact or quote;
  5. CONNECTIVE segments and the subject contain no entities at all (nothing can be smuggled into 'harmless' text);
  6. no segment claims an action was taken ("I have attached/sent/applied...").

HONEST LIMITATION: this is lexical and structural. It reliably catches invented skills, tools, employers,
certifications and numbers, and it catches a claim cited to the wrong fact. It does NOT understand meaning, so
subtle exaggeration that reuses correct nouns ("led" vs "contributed to") can pass unless the strong-claim word list
below happens to contain the word. The prompt and the regression set cover that; this check does not.
The lexicon is a finite list: a technology missing from it is only caught by the proper-noun rule, which only fires
for capitalised words. Extend TECH_LEXICON when a real miss is found (and add a regression test).
"""
import re
import unicodedata

MIN_QUOTE_LEN = 8

TECH_LEXICON = [
    "aws", "amazon", "lambda", "ec2", "s3", "rds", "dynamodb", "cloudformation", "cdk", "sam", "eks", "ecs", "fargate",
    "azure", "gcp", "google cloud", "terraform", "pulumi", "ansible", "puppet", "chef", "kubernetes", "k8s", "helm",
    "docker", "podman", "jenkins", "github actions", "gitlab", "circleci", "argocd", "ci/cd", "cicd", "git", "github",
    "linux", "bash", "shell", "powershell", "python", "java", "javascript", "typescript", "node", "nodejs", "go",
    "golang", "rust", "c++", "c#", ".net", "ruby", "php", "scala", "kotlin", "sql", "nosql", "postgres", "postgresql",
    "mysql", "mongodb", "redis", "kafka", "rabbitmq", "elasticsearch", "prometheus", "grafana", "datadog", "splunk",
    "nginx", "react", "angular", "vue", "django", "flask", "spring", "serverless", "microservices", "devops", "sre",
    "mlops", "machine learning", "ai", "llm", "bedrock", "agentcore", "sagemaker", "cloudwatch", "iam", "vpc",
    "monitoring", "observability", "security",
]
CERT_DEGREE_WORDS = [
    "certified", "certification", "certificate", "cka", "ckad", "cks", "saa", "bsc", "msc", "phd", "bachelor",
    "bachelors", "master", "masters", "degree", "diploma", "honours", "honors", "graduated",
]
NUMBER_WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                "twenty", "thirty", "fifty", "hundred", "thousand", "million", "double", "triple"]
# Strong-claim words: if the segment says them but the source does not, reject (partial defence against exaggeration).
STRONG_WORDS = ["extensively", "extensive", "expert", "expertise", "proficient", "proficiency", "advanced", "mastery",
                "led", "leading", "spearheaded", "managed", "senior", "strong", "deep", "years", "experienced",
                "specialist", "specialised", "specialized"]
# Words that may start or sit in harmless connective text.
CONNECTIVE_OK = {"dear", "hiring", "team", "manager", "sir", "madam", "hello", "hi", "sincerely", "regards", "best",
                 "kind", "thank", "thanks", "yours", "faithfully", "looking", "forward", "good", "morning",
                 "afternoon", "recruiter", "recruitment", "i", "i'm", "i've", "i'd", "i'll"}

# Generic words that are normally Title Cased inside an email subject line. They carry no claim, so they are not
# treated as invented proper nouns (found as a false positive on the real model output "... Engineer Position").
SUBJECT_OK = {"application", "applying", "position", "role", "job", "opportunity", "interest", "interested",
              "regarding", "candidate", "vacancy", "engineer", "developer"}

# --- rules for POST_EVIDENCE segments (Phase 5, FAIL-04). Singular candidate voice only: "we/our" is the COMPANY speaking.
FIRST_PERSON = re.compile(r"\b(?:i|i'm|i've|i'd|i'll|me|my|mine|myself)\b", re.IGNORECASE)
CANDIDATE_CLAIM = re.compile(
    r"\bi\s+(?:have|had|hold|held|worked|work|led|lead|built|build|managed|developed|designed|deployed|created|ran|run|supported|"
    r"maintained|use|used|know|previously|am\s+(?:a|an|the|certified|experienced|skilled|proficient|fluent|expert))\b"
    r"|\bmy\s+(?:experience|background|skills?|years|expertise|role|work|certifications?|degree|projects?)\b", re.IGNORECASE)
POST_FORBIDDEN_KINDS = {"cert_or_degree", "number", "number_word"}

ACTION_CLAIMS = [
    # "applied" only counts when it means applying for a job ("I have applied for/to ..."), not "which I have applied in projects"
    r"\bi(?:'ve|\s+have|\s+had)\s+(?:already\s+)?(?:applied\s+(?:for|to|via|through|online)\b|(?:sent|submitted|emailed|contacted|messaged|attached|enclosed|reached)\b)",
    r"\bi\s+am\s+(?:attaching|enclosing)\b",
    r"\b(?:attached|enclosed)\s+(?:is|are|you\s+will|please|my|the|find)\b",
    r"\bplease\s+find\s+(?:my|the)\b[^.]{0,30}\b(?:attached|enclosed)\b",
    r"\b(?:my|the)\s+(?:cv|resume|r[eé]sum[eé]|portfolio)\s+(?:is|are)\s+(?:attached|enclosed)\b",
]


def _term_regex(term: str):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.IGNORECASE)


_LEX = [(t, _term_regex(t)) for t in sorted(set(TECH_LEXICON), key=len, reverse=True)]
_CERT = [(t, _term_regex(t)) for t in CERT_DEGREE_WORDS]
_NUMW = [(t, _term_regex(t)) for t in NUMBER_WORDS]
_STRONG = [(t, _term_regex(t)) for t in STRONG_WORDS]
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_PROPER = re.compile(r"[A-Z][A-Za-z0-9+#]*(?:[-.][A-Za-z0-9]+)*")


def entities(text: str, allow=frozenset()):
    """Return a sorted list of (kind, term) found in text. `allow` = lowercase tokens never reported as proper nouns."""
    found = set()
    for t, rx in _LEX:
        if rx.search(text):
            found.add(("tech", t.lower()))
    for t, rx in _CERT:
        if rx.search(text):
            found.add(("cert_or_degree", t.lower()))
    for t, rx in _NUMW:
        if rx.search(text):
            found.add(("number_word", t.lower()))
    for t, rx in _STRONG:
        if rx.search(text):
            found.add(("strong_claim", t.lower()))
    for m in _NUM.finditer(text):
        found.add(("number", m.group(0)))
    for m in _PROPER.finditer(text):
        tok = m.group(0).rstrip(".")
        before = text[: m.start()].rstrip(" \t")
        sentence_start = before == "" or before[-1] in ".!?\n:"
        if tok.lower() in allow or tok.lower() in CONNECTIVE_OK or len(tok) < 2:
            continue
        if sentence_start and not tok.isupper():
            continue  # ordinary sentence-initial capital ("With", "Additionally")
        found.add(("proper_noun", tok.lower()))
    # A word already reported as a technology/certification/etc. is not ALSO reported as a proper noun (less noise).
    lexical_words = {w for k, t in found if k != "proper_noun" for w in re.findall(r"[a-z0-9+#]+", t)}
    found = {(k, t) for k, t in found if not (k == "proper_noun" and t in lexical_words)}
    return sorted(found)


def _in_source(term: str, source_lower: str) -> bool:
    return _term_regex(term).search(source_lower) is not None


def find_action_claims(text: str):
    low = text.lower()
    return [p for p in ACTION_CLAIMS if re.search(p, low)]


def build_fact_index(profile: dict) -> dict:
    """fact_id -> source text (the fact text plus its declared skills). Facts, education entries and interests all carry fact_ids."""
    index = {}
    for key in ("facts", "education", "interests", "resume_facts"):
        for fact in profile.get(key, []) or []:
            fid = fact.get("fact_id")
            if fid:
                index[fid] = f"{fact.get('text', '')} {' '.join(fact.get('skills', []) or [])}"
    return index


def _name_tokens(profile: dict):
    return {t.lower() for t in re.findall(r"[A-Za-z]+", profile.get("display_name", ""))}


def validate_draft(draft, profile: dict, post_text: str) -> list:
    """Return a list of violations [{'segment': i|'subject', 'code': ..., 'detail': ...}]. Empty list = verified."""
    v = []

    def bad(where, code, detail):
        v.append({"segment": where, "code": code, "detail": detail})

    if not isinstance(draft, dict) or not draft.get("segments"):
        return [{"segment": None, "code": "EMPTY_DRAFT", "detail": "no draft segments"}]
    facts = build_fact_index(profile)
    name_allow = _name_tokens(profile)
    post_lower = unicodedata.normalize("NFKC", post_text).lower()

    subject = draft.get("subject", "")
    for kind, term in entities(subject, allow=name_allow | SUBJECT_OK):
        if not _in_source(term, post_lower):  # a subject may only name things that are in the post
            bad("subject", "ENTITY_IN_SUBJECT_NOT_IN_POST", f"{kind}: {term}")

    for i, seg in enumerate(draft["segments"]):
        text, kind, prov = seg.get("text", ""), seg.get("kind"), seg.get("provenance")
        for pattern in find_action_claims(text):
            bad(i, "ACTION_CLAIM", "segment claims an action was taken (agent only drafts)")
            break
        if kind == "CONNECTIVE":
            if prov:
                bad(i, "PROVENANCE_ON_CONNECTIVE", "connective text must not carry a provenance reference")
            for ekind, term in entities(text, allow=name_allow):
                bad(i, "ENTITY_IN_CONNECTIVE", f"{ekind}: {term}")
            continue
        if kind != "FACTUAL":
            bad(i, "BAD_KIND", f"unknown segment kind {kind!r}")
            continue
        if not isinstance(prov, dict) or not prov.get("ref"):
            bad(i, "MISSING_PROVENANCE", "factual segment has no provenance reference")
            continue
        ptype, ref = prov.get("type"), prov["ref"]
        if ptype == "PROFILE_FACT":
            if ref not in facts:
                bad(i, "UNKNOWN_FACT_ID", f"{ref!r} is not a fact in the caller's profile")
                continue
            source = facts[ref]
        elif ptype == "POST_EVIDENCE":
            if len(ref) < MIN_QUOTE_LEN:
                bad(i, "QUOTE_TOO_SHORT", "evidence quote is too short to be meaningful")
                continue
            if ref not in post_text:
                bad(i, "QUOTE_NOT_IN_POST", "quote is not an exact substring of the submitted post")
                continue
            # The post is written by a stranger: it is evidence about the COMPANY, ROLE and REQUIREMENTS only, never about
            # the candidate (found in Phase 5: a post could dictate "I led a team of 12 engineers at Google" and the exact-quote
            # check happily verified it). Three deterministic rules:
            normalised_ref = unicodedata.normalize("NFKC", ref)
            if FIRST_PERSON.search(normalised_ref):
                bad(i, "POST_QUOTE_FIRST_PERSON", "a post quote that speaks in the first person is attacker-written text, not evidence")
                continue
            if CANDIDATE_CLAIM.search(text):
                bad(i, "CANDIDATE_CLAIM_FROM_POST", "claims about the candidate must cite a profile fact, not the post")
                continue
            claim_terms = [t for k, t in entities(text, allow=name_allow) if k in POST_FORBIDDEN_KINDS]
            if claim_terms:
                bad(i, "POST_EVIDENCE_CLAIM_TERM", f"certification/degree/number terms need a profile fact: {claim_terms}")
                continue
            source = normalised_ref
        else:
            bad(i, "BAD_PROVENANCE_TYPE", f"unknown provenance type {ptype!r}")
            continue
        source_lower = source.lower()
        for ekind, term in entities(text, allow=name_allow):
            if not _in_source(term, source_lower):
                bad(i, "ENTITY_NOT_IN_SOURCE", f"{ekind}: {term} is not in the cited {ptype}")
    return v
