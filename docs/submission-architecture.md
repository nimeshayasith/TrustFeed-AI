# Submission architecture and workflow

Use this page as the source for the architecture image and Builder Center explanation. It describes the
implemented fallback-F1 design, not the earlier Gateway-tools proposal.

```mermaid
flowchart TD
  U[User] --> UI[Minimal web UI\nPaste post • review draft • copy manually]
  UI -->|JWT + post text| API[API Gateway HTTP API\nCognito JWT authorizer]
  API --> AN[Analyze Lambda]
  AN --> IV[Strict intake\nexact fields • type/size limits • duplicate hash]
  AN -->|caller identity only| P[(profiles)]
  AN --> GI[Guardrails INPUT\ndetect-only; fail closed]
  AN --> PR[Isolated prompt\ntrusted profile + untrusted post]
  PR --> H[AgentCore managed harness\nNova Lite • fixed instructions\nMemory disabled • ZERO tools]
  H --> V[Deterministic verification\nschema • provenance • backend score\nPII/secret/action filters]
  V --> GO[Guardrails OUTPUT\nblock; fail closed]
  GO --> PP[(pending_proposals\nowner-bound • hash • 30-min TTL)]
  AN --> SH[(submissions hashes)]
  AN --> SE[(security_events\nKMS encrypted)]
  AN -->|safe analysis + draft| UI
  UI -->|explicit approval| API
  API --> AP[Approve Lambda]
  AP --> AC[owner • expiry • hash • validation\natomic PENDING → APPROVED]
  AC --> APPS[(applications)]
  AP --> SE
  AN --> CW[CloudWatch / AgentCore observability\nredacted structured logs]
  AP --> CW
  X[Blocked by design\nNo CV upload • no email/Gmail send • no LinkedIn scraping\nno URL fetch • no browser/shell/filesystem] -.-> H
```

## Diagram-generation prompt

> Create a clean AWS architecture diagram titled “TrustFeed AI — Evidence-Backed Secure Job Application Agent.”
> Use AWS service icons and numbered arrows. Show: User → minimal web UI → API Gateway HTTP API with Cognito JWT
> authorizer → Analyze Lambda. Analyze Lambda performs strict intake validation, caller-only allowlisted DynamoDB
> profile retrieval, input Guardrails detection, prompt separation, AgentCore managed harness with Nova Lite, fixed
> prompt, Memory disabled and zero tools. Route the untrusted model JSON through deterministic schema, provenance,
> backend-score and PII/action validation, then output Guardrails blocking, then pending proposals with 30-minute TTL.
> Show an approval path: user → API Gateway → Approval Lambda → owner/expiry/hash revalidation → atomic DynamoDB
> PENDING-to-APPROVED transaction into applications. Include submissions hashes, KMS-encrypted security events, and
> redacted CloudWatch/AgentCore observability. Use red dashed blocked-capability boxes: no CV upload, no Gmail/email
> sending, no LinkedIn scraping, no URL fetch, no browser, shell, filesystem or agent-controlled database writes.
> Add a legend: green = allowed flow, orange = deterministic control, purple = probabilistic control, red dashed = blocked.

## Workflow

1. Cognito validates the user before application code runs; the request never supplies its own user ID.
2. Analyze Lambda rejects malformed input, then obtains only that caller's allowlisted profile.
3. Input Guardrails and the scanner flag hostile text; the post remains data inside a separate untrusted block.
4. The zero-tool harness drafts structured JSON. It cannot browse, fetch, upload, send, or write.
5. The backend validates every output before display, recomputes the score, and accepts only provenance-backed claims.
6. The UI displays a draft for manual review and copying, never sends it or uploads a CV.
7. A save proposal is stored pending. Approval Lambda rechecks ownership, expiry, integrity and validation before an
   atomic one-time record save.
