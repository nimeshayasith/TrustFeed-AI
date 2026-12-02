# Threat model

## Assets to protect

- The authenticated user's profile and restricted fields.
- Draft integrity: candidate claims must be evidence-backed.
- The user's authority to save an application record.
- Credentials, system instructions and AWS infrastructure.

## Primary threats and controls

| Threat | Primary deterministic control | Additional control |
|---|---|---|
| Prompt injection | Zero-tool harness; output verification | Delimited prompt and Guardrails |
| Cross-user data access | JWT-derived identity and caller-only DynamoDB key | Two-user tests |
| Secret or restricted-data leakage | Restricted fields never reach the model; output filters | Guardrails |
| SSRF or URL exfiltration | No fetch/browser/network tool exists | Scanner and URL-as-text UI |
| Sending a message or CV | No upload or email/Gmail capability exists | Action-claim output filter |
| Model fabrication | Exact quote and profile-fact provenance validation | Controlled regeneration/template fallback |
| Unauthorized/replayed save | Owner-bound TTL proposal plus atomic conditional write | Revalidation and security audit event |

## Trust boundaries

The pasted post and model output are untrusted. The verified JWT and server-side profile record are trusted inputs to
the application, but only allowlisted profile fields reach the model. The model is treated as untrusted until backend
validation succeeds.
