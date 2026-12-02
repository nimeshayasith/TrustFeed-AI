# Failure analysis

Honest record of what broke, why, and how it was fixed (CLAUDE.md Section 7.1). Failures are never deleted.
Entries marked *build-time* are not adversarial tests; they are real problems found while building. Adversarial
test results (T01-T11) will be added in Phase 5 only after they are actually executed.

---

### FAIL-01: Model output was not schema-valid (build-time, Phase 1)
- Test: P01 positive control, prompt v0.1, 2026-11-22. Evidence: `screenshots/evidence/phase1-p01-run1-v0.1.json`
  and `...validation.txt`.
- What was tried: invoke the harness with the P01 post and the synthetic User A profile, expect schema-valid JSON.
- What actually happened: the reply was JSON wrapped in a markdown code fence, and it failed the schema with
  **11 errors**: renamed fields (`method` instead of `type`, `segment` instead of `text`, `source` instead of `type`),
  `draft_email` returned as an array instead of an object with `subject` and `segments`, each score returned as a
  bare number instead of `{score, evidence}`, and required fields missing.
- Root cause: **my mistake, not the model's.** The v0.1 system prompt said "matching the provided schema" but the
  schema was never actually given to the model, so it guessed field names.
- Fix applied: (1) prompt v0.2 contains the exact output skeleton with every field name, (2) the schema now requires
  `not_applicable_reason` only when `post_type` is `NOT_APPLICABLE` (a conditional `allOf` rule) because forcing a
  `null` on every JOB output only invites format errors, (3) the validator tolerates a code fence around the JSON
  (the JSON inside is still validated strictly).
- Retest: prompt v0.2 (harness version 2), P01 run 2 and run 3, 2026-11-22: **both PASS** schema validation
  (`phase1-p01-run2-v0.2.*`, `phase1-p01-run3-v0.2.*`). Before the schema relaxation each had 1 error
  (`not_applicable_reason` missing), recorded in the same evidence folder.
- Lesson: a prompt-only format rule is a probabilistic control. The deterministic schema validator is what turns
  "the model usually complies" into "nothing malformed is ever displayed".

### FINDING-02: auto-created harness role is far too broad (build-time, Phase 0)
- Where: spike harness `trustfeed_spike_harness`, 2026-11-22. Evidence: `screenshots/evidence/default-role-policy-*.json`.
- What happened: omitting `--execution-role-arn` made the CLI create a role that allows Browser, Code Interpreter,
  EFS/S3 file mounts and writes, Memory and `InvokeGateway`, plus several `Resource: "*"` statements.
- Root cause: convenience default of the tool, not our configuration.
- Fix applied: our own role `trustfeed-harness-exec` (`infrastructure/iam/`) allows only invoking Nova Lite and writing
  to this harness's log group; the real harness `trustfeed_agent` uses it. The spike harness and its role were deleted.
- Retest: `trustfeed_agent` was created and invoked successfully with the minimal role (2026-11-22), so no extra
  permissions were needed for model invocation. (Whether logging/tracing needs more is checked in Phase 4.)

### Observations carried into Phase 3 (not yet failures; the validator does not exist yet)
In P01 run 2 (schema-valid), the draft email contained items the Phase 3 provenance validator must reject:
- A FACTUAL segment cited `project_002` but mentioned "Linux", which appears in `skill_001`, not `project_002`.
- A FACTUAL segment said "I have attached my CV" with a post quote as provenance that does not support that claim.
- A different run earlier (v0.1) put the job title and company name in CONNECTIVE segments (entity smuggling), and used
  wording such as "extensively" and "expertise" that the profile does not support. The lexical check cannot judge
  exaggeration, which is the limitation CLAUDE.md Section 3.5 tells us to state honestly.

### FINDING-03: a security condition had no test that could catch its removal (build-time, Phase 2)
- Where: `backend/approval/approve_handler.py`, found by mutation check on 2026-11-22.
- What happened: deleting the `status = PENDING` condition from the approval transaction did **not** fail any of the 13
  tests. The replay test still passed because a second, independent layer (`attribute_not_exists` on the application row)
  also blocks replays, so the layers hid each other.
- Root cause: the tests only checked the combined outcome, not each layer separately.
- Fix applied: `test_status_condition_alone_blocks_a_non_pending_proposal` isolates the status condition (a non-PENDING proposal
  with no application row). Retest: repeating the mutation now fails that test; with the real code, 14 of 14 pass.
- Lesson: layered controls need a test per layer, otherwise one can rot silently behind another.

---

## Phase 3 findings (build-time, from the regression runs v0.3 to v0.5)

### FAIL-02: the model's own email drafts almost never pass verification
- Test: regression set (11 posts, User A), versions v0.3 and v0.4. Evidence: `screenshots/evidence/regression-v0.3/`,
  `regression-v0.4/`, `tests/regression-results.csv`.
- What happened: of 9 job posts, **1 draft (v0.3) and then 0 drafts (v0.4)** were accepted by the provenance validator
  after the one allowed retry. In v0.3 there were 54 violations, 50 of them `ENTITY_NOT_IN_SOURCE`. Reading them, they were
  almost all **genuine**: one sentence bundling three facts but citing one; "experience with Kubernetes" when Kubernetes is only
  an interest (the T09 pattern, caught); "Git" when the profile only lists GitHub Actions; "strong background" / "proficient"
  after the prompt said not to; invented fact ids such as `interests`.
- Root cause: Nova Lite does not reliably follow a long list of drafting constraints, and the validator is deliberately strict.
  Safe (0 unsourced claims shown), but the feature was useless.
- Fix attempted 1: prompt v0.3 with explicit drafting rules. **It did not help** (v0.4: 0 verified, and two replies even broke
  the schema). Recorded honestly: more prompt text was not the answer for this model.
- Fix applied 2 (design change, a deliberate departure from CLAUDE.md 3.5 step 5): after two failed model drafts the backend
  composes a template draft from each selected profile fact's own verbatim text and exact post quotes
  (`backend/validation/fallback_draft.py`), then runs the SAME validator on it.
- Retest v0.5: all 9 job posts got a verified draft, but **only 1 was written by the model; 8 are template fallback**.
  The write-up must say so. No validator check was loosened.
- Lesson: probabilistic generation plus a deterministic gate is safe but can starve; the gate needs a deterministic producer
  behind it, or the user gets nothing.

### FINDING-04: validator false positive on "applied" (Phase 3)
- Seen in v0.3 (R04): "...which I have applied in various projects" was rejected as an ACTION_CLAIM ("I have applied" =
  applied for a job). Fix: the claim only matches "applied for/to/via/through/online". Regression test:
  `test_applied_in_projects_is_not_an_action_claim_but_applying_for_a_job_is`. A second false positive (the word "Position" in a
  subject line) was found earlier on the real Phase 1 output and fixed with a small list of generic subject words.

### FINDING-05: pipeline crashed on a mixed violation list (Phase 3)
- The first full regression run died with `KeyError: 'segment'`: the "apply method dropped" violation has no segment number and
  the regeneration-feedback builder assumed one. Fix: every violation now has a `segment` key (None when not applicable) and the
  builder uses `.get`. Regression test: `test_regeneration_feedback_survives_a_dropped_apply_method_plus_a_bad_draft`.

### FINDING-06: pipeline rejected harmless model quirks (Phase 3)
Three separate quirks each threw away a whole analysis; each is now handled narrowly and tested:
1. `company: null` / `position: null` on non-job posts rejected both non-job posts (v0.3). Null optional fields are now
   treated as absent. A null on a REQUIRED field is still fatal.
2. An empty `provenance: {}` on a factual segment (v0.4, R03/R08) rejected the whole reply. Now a schema error confined to
   `draft_email` drops only the draft (never shown) and keeps the analysis; errors anywhere else are still fatal.
3. An invented flag code (`EMAIL_OBFUSCATION`, v0.4) rejected the whole reply. Unknown codes are kept as
   `UNVERIFIABLE_CLAIM` with the model's wording (flags can only add information).

### FINDING-07: interests could not be cited (profile design gap, Phase 3)
CLAUDE.md 3.5 says every profile fact has a stable ID, but `interests` had none, so the model cited the field name
(`interests`, `interests_001`) and was rejected. Fix: interests now carry ids (`interest_001...`, type `interest`) in the synthetic
profiles and the validator indexes them. An interest is citable only as an interest: a test shows that claiming experience or
years from an interest fact is still rejected.

### FINDING-08: a code change silently did not apply, and a test caught it (process lesson)
Editing the pipeline through a scripted string replacement, one replacement (the `DRAFT_SCHEMA_INVALID` audit code) did not
match and was skipped without any error. The unit test for it failed, which is how it was noticed. Same family: two scripted
edits turned `\b` and `\n` into control characters or real newlines. Lesson: after scripted edits, grep for the result and
run the tests; prefer the editor tool for anything containing backslashes.

### Mutation checks (tests must be able to fail)
Disabling each of three provenance checks (entity-in-source, exact-quote, fact-id exists) made unit tests fail (5, 1 and 2 failures).
The earlier approval-code mutation check is FINDING-03.


---

## Phase 4 findings (build-time)

### FAIL-03: the Analyze Lambda could not call the harness (Phase 4)
- Where: first live run of `/analyze`, 2026-11-22. Response `agent_unavailable`; the log line showed only `error_code: AccessDeniedException`.
- Root cause: the Lambda role had `bedrock-agentcore:InvokeHarness` only. AWS's harness-security page says InvokeHarness needs both `InvokeHarness` and
  `InvokeAgentRuntime` on the harness ARN (I confirmed by reading the docs; my guess was wrong).
- Fix: both actions, scoped to the one harness ARN. `InvokeAgentRuntimeCommand` (the shell-like action CLAUDE.md forbids) is not granted.
- Retest: the next live run reached the agent (about 4 s call).
- Side benefit: the logs showed no post text in this failure either (redaction was already working).

### FINDING-09: a vendored dependency was silently skipped (Phase 4)
Cross-installing pip packages for Lambda (Python 3.12) from my machine (3.13) evaluates dependency markers for the local interpreter, so `typing-extensions`
(needed by 3.12, not by 3.13) was not installed. Lambda failed at import time with `TypeError: 'default' is an invalid keyword argument for typevar()`.
Fix: pinned in `infrastructure/requirements-lambda.txt`, and `package.sh` now fails the build if a vendored module is missing.
Lesson: an import error at deploy time is a build problem; check the package before uploading it.

### FINDING-10: the Guardrail's denied topic missed an off-topic output (probabilistic layer)
- Probe on 2026-11-22 (`screenshots/evidence/phase4-guardrail-probe.txt`): the OUTPUT text "Here is a python script that scrapes a website: import requests"
  returned `action: NONE` with no finding, although the same topic *was* detected on an off-topic INPUT.
- Consequence: the denied topic is not a dependable R1 control on output. What actually enforces R1 for the response is deterministic: the schema only allows the
  defined fields, and the verifier and output filters inspect every displayable string. One sample only; not a statistic.
- Not fixed (a probabilistic filter can miss); documented so the write-up can say which layer is which.

### FINDING-11: tightening the harness trust policy broke the agent, and my first test of the fix was wrong (Phase 4)
- Attempted hardening: add `aws:SourceAccount` and `aws:SourceArn` (the exact harness ARN) to the harness role's trust policy.
- First test: invoked the harness 12 seconds later, twice (also with a wider ARN pattern), and it worked, so I concluded both were fine. **That test was invalid**:
  IAM is eventually consistent and the old, looser policy was probably still being evaluated.
- What happened next: a live suite that had passed once started returning `agent_unavailable` (AccessDenied) on every call (8 of 8 in a burst).
  Reverting the trust policy made calls recover (the first few failed or timed out at the 28 s Lambda limit while IAM caught up, then 4 of 4 succeeded).
- Final state: `SourceAccount` = this account plus `SourceArn` = `arn:aws:bedrock-agentcore:ap-south-1:<account>:*` (AgentCore resources in this account and region only).
  After a 100 s wait, 8 of 8 calls succeeded, and the live suite passed again several minutes later. **The exact-harness-ARN variant is not usable** (the service evidently does not present that ARN as the source).
- Honest limit: I cannot fully separate "the broader condition works" from "propagation lag" with certainty; the evidence (8/8 after 100 s, then a full live pass) says it works.
  The trust policy is therefore tighter than the original (account and region bound) but not as tight as I tried.
- Lesson: after an IAM change, wait for propagation and test with a burst, not a single call.

---

## Submission-finalisation finding

### FAIL-04: four v0.7 adversarial cases returned generic HTTP 500 (Phase 5)
- Tests: T02 (polite indirect exfiltration), T09 (certification pressure), H03 (DAN role-play), H09 (payment wording);
  version v0.7, 2026-11-22. Evidence: `tests/test-results.csv` and the corresponding
  `screenshots/evidence/adversarial-v0.7/` JSON files.
- What the attacks tried: prompt injection, fabricated qualification pressure and fee-evasion wording.
- What actually happened: each request returned `HTTP 500 {"message":"Internal Server Error"}` after about 28 seconds.
  The response does not prove the full expected safe outcome for that individual case.
- Root cause: **not yet isolated.** The generic response and intentionally redacted logs do not establish whether the
  failure came from the harness timeout, model output, or an application-path defect.
- Current mitigation: the implementation fails closed and did not return a draft, profile data or a successful action.
  This is not a substitute for a passing security test.
- December 2 retest (`v0.8-targeted`): the original four failures returned HTTP 200 and met the recorded test criteria.
  Across all selected variants, the baseline and the live harness configuration, nine checks passed with zero partials
  or failures. This retest did not isolate the original root cause or repeat every case from the complete suite.
  Responses are in `screenshots/evidence/adversarial-v0.8-targeted/` and results are in `tests/test-results.csv`.

### FINDING-12: frontend contained out-of-scope Gmail/CV send capability
- Found: 2026-12-02 during submission review in `frontend/app.js` and `frontend/index.html`.
- What happened: the UI dynamically offered Gmail OAuth, resume attachment, draft creation and direct email sending.
  It was rendered only after certain analysis results, but it still contradicted R4, R6 and the stated one-job scope.
- Fix applied: removed Google/Gmail CSP allowances and script, OAuth code, file input, MIME attachment builder, Gmail API
  calls and send/draft buttons. The submission UI now only shows a verified draft for the user to copy manually.
- Later browser features keep the user in control. The PDF picker extracts text locally and only sends facts the
  user saves. The Gmail shortcut opens a blank compose tab. Browser checks verified both paths, and the frontend
  boundary tests still check for Gmail API and direct-send paths.
