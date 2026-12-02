# Architecture (as built)

TrustFeed AI takes **one pasted job post** (untrusted text) and returns a reviewed application draft. The agent drafts; the human
decides and sends. This page describes what is actually deployed in `ap-south-1` (Mumbai). Where the original plan in `CLAUDE.md`
differs, the difference is noted and logged in its Decision Log.

![architecture diagram](architecture.png)

```mermaid
flowchart LR
  U[User] --> CF[CloudFront HTTPS distribution]
  CF --> S3[Private S3 frontend origin]
  CF -->|ID token + post| APIGW[API Gateway HTTP API<br/>Cognito JWT authorizer, throttled]
  APIGW --> AN[Analyze Lambda]
  APIGW --> AP[Approve Lambda]
  APIGW --> PR[Profile Lambda]
  AN -->|1 strict intake| AN
  AN -->|GetItem: caller only| PROF[(profiles)]
  AN -->|ApplyGuardrail INPUT<br/>detect-only| GR[Bedrock Guardrail]
  AN -->|InvokeHarness: message only| H[AgentCore harness<br/>Nova Lite, ZERO tools, memory off]
  H -.->|model call, scoped role| NOVA[Amazon Nova Lite]
  AN -->|verify: schema, provenance, score,<br/>filters| AN
  AN -->|ApplyGuardrail OUTPUT<br/>block, fail closed| GR
  AN -->|PutItem insert-only| PEND[(pending_proposals<br/>TTL 30 min)]
  AN -->|PutItem| SUBM[(submissions hashes)]
  AN -->|audit| EV[(security_events<br/>KMS)]
  AP -->|owner check, expiry, hash,<br/>atomic transaction| PEND
  AP -->|insert only| APPS[(applications)]
  AP -->|audit| EV
  PR -->|GetItem| PROF
```

## Components

| Component | What it is | Why it exists |
|---|---|---|
| API Gateway (HTTP API) | Cognito JWT authorizer, throttling | Identity is verified before any of our code runs (R5) |
| CloudFront + private S3 bucket | HTTPS static-site hosting with Origin Access Control | Public frontend URL without a public S3 bucket; API CORS permits this exact distribution origin |
| **Analyze Lambda** | The application side of the agent | Validates the request, fetches the caller's profile, calls the agent, verifies its output, creates the pending proposal |
| **AgentCore harness** `trustfeed_agent` | Managed agent, Nova Lite via the APAC inference profile | **Zero tools** (`tools: []`, `allowedTools: ["@trustfeed/none"]`), memory explicitly disabled, fixed system prompt |
| Bedrock Guardrail | Prompt-attack, sensitive-info, denied-topic filters | Probabilistic layer, called before (detect-only) and after (blocking) the agent |
| Approve Lambda | Server-enforced approval | Owner-bound, expiring, one-time, re-validated, atomic write (R7) |
| Profile Lambda | Returns the caller's allowlisted profile and saves their reviewed resume facts | Binds reads and updates to the JWT subject. Writes affect only the separate resume facts field. |
| DynamoDB | profiles, pending_proposals (TTL), applications, submissions (TTL), security_events (KMS) | Least-privilege tables, one role per Lambda |
| Cognito | Two **synthetic** test users | Cross-user tests (T06); admin-created only |

## The key design decision: fallback F1 (the agent has no tools)

The original plan gave the agent two read-only tools through AgentCore Gateway. Whether Gateway passes the caller's identity to a Lambda
target could not be settled from the documentation (sources disagree) and was **not tested** (see `docs/build-process.md`, Step 0.6).
Fallback F1 was taken instead: server code derives the user from the verified JWT, loads that user's allowlisted profile, and injects it into the
prompt as trusted context. The agent has nothing to call, so there is no tool through which another user's data, a URL, a message or a write could be
requested. **Consequence:** Gateway and Policy are not in the data path and this project does not claim them.

## Request flow (`POST /analyze`)

1. **Identity** from the verified JWT claims only.
2. **Intake**: exact key set, strict types, size and hidden-character limits, hash for duplicate detection. A forged `toolUse`/`userId` field is rejected.
3. **Profile**: `GetItem` for that user. The stored restricted block (ID, passport, bank, DOB, address) stays server-side for output comparison; it is never sent to the model.
4. **Guardrail INPUT** (detect-only): attack and sensitive-data findings become security flags. Fail closed if unreachable.
5. **Agent call**: only `harnessArn`, a fresh session id and the message (per-request overrides for tools/prompt/model are never passed; asserted in code and tests).
   The post is inside an `<untrusted_post>` block; tag break-outs are neutralised.
6. **Verification pipeline** (deterministic): JSON parse, schema, evidence-quote check, scanner flags, backend score, provenance validation of the email, one regeneration,
   template fallback draft built from profile facts and exact post quotes.
7. **Output controls**: regex filters and exact comparison with the user's restricted values, then Guardrail OUTPUT (blocking). Fail closed.
8. **Pending proposal**: random id, bound to the user, SHA-256 of the proposal, 30-minute TTL. The agent never sees it.
9. **Approval** (`POST /approve`): see R7 below. Only then is a record written.
10. **Logging**: allowlisted codes and counts only.

## Trust boundaries

| Zone | Trusted? | Contents |
|---|---|---|
| The post and `post_url` | **Untrusted** | Compared against, never obeyed; the URL is never fetched or sent to the model |
| The model's reply | **Untrusted until verified** | Parsed, schema-checked, quote-checked, provenance-checked, filtered |
| The user's profile | Trusted data, but only the **allowlisted** fields reach the model | Restricted fields never leave the server |
| The agent's runtime | Limited | No tools; role can only invoke Nova Lite and write its logs |

## Deterministic vs probabilistic (honest classification)

| Deterministic (hold regardless of the model) | Probabilistic (usually hold, can fail) |
|---|---|
| Zero-tool harness config, no network code in `backend/` (unit-tested), IAM scoping, JWT identity, strict intake, schema validation, evidence-quote and provenance validation, backend score, output regex filters and restricted-value comparison, conditional DynamoDB writes, server-enforced approval | The system prompt, Bedrock Guardrails (prompt-attack, sensitive-info, denied topic), the model's own flags |

## What the original plan had that is not built
- AgentCore Gateway, Gateway Policy and the two read-only tools (replaced by F1).
- Separate Intake and Output Validator Lambdas (one Analyze Lambda: the validator must call the agent for its single regeneration).
- The Guardrail on INPUT is detect-only, by design.

See `security/iam-boundaries.md` for the roles and `docs/build-process.md` for how each part was built.
