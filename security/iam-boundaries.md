# IAM boundaries (as built, Phase 2)

One role per component, resource-scoped ARNs, no `*` actions. Verified by the IAM policy simulator
(`screenshots/evidence/phase2-live-results.txt`, `phase2-agent-role-simulation.txt`). A simulation is evidence of what
the policies say; it is not a live call, and the docs say so wherever it is cited.

| Principal | Allowed | Everything else |
|---|---|---|
| **Harness role** `trustfeed-harness-exec` (the agent) | `bedrock:InvokeModel*` on Nova Lite only; write logs to the AgentCore runtime log groups | **Implicit deny**, simulated: all DynamoDB actions on all 4 tables, `InvokeGateway`, Browser, Code Interpreter, `InvokeAgentRuntimeCommand`, `lambda:InvokeFunction`, `s3:PutObject`, Secrets Manager, and other models (Nova Pro) |
| **Profile Lambda** role | `dynamodb:GetItem` on `ProfilesTable` | Put/Update/Delete/Scan/Query denied (simulated) |
| **Approve Lambda** role | `GetItem` + `UpdateItem` on `ProposalsTable`; `PutItem` on `ApplicationsTable`; `PutItem` on `SecurityEventsTable`; KMS use on the events key, only via DynamoDB | no Delete, no Scan, no Query, no read of profiles |
| **Analyze Lambda** role | `GetItem` on profiles; `PutItem` only on proposals, submissions and security_events; KMS use on the events key via DynamoDB; `bedrock:ApplyGuardrail` on the one guardrail; `bedrock-agentcore:InvokeHarness` + `InvokeAgentRuntime` on the one harness | no Scan/Query/Update/Delete, no `InvokeAgentRuntimeCommand`, no other harness or guardrail, no model invocation (the harness role does that) |
| **Cognito users** | Call `GET /profile` and `POST /approve` with their own ID token | no AWS credentials at all |
| **Admin (you)** | `TrustFeed_Admin` IAM user, for building and seeding test data only | never used by the running system |

## Deliberate wildcards (CLAUDE.md rule 9: each must be justified)
- `arn:aws:bedrock:*::foundation-model/amazon.nova-lite-v1:0` in the harness role: the APAC inference profile may route
  the call to any APAC region, so the model ARN needs a wildcard **region** (the model is still exactly one).
- `Resource: "*"` inside the KMS key policy is how key policies say "this key" (AWS requirement).

## Why the agent role has no DynamoDB access at all (R5, R7)
Under fallback F1 the agent receives its profile as trusted prompt text built by server code from the verified JWT.
There is no tool through which it could read any table, and IAM would also deny it. Two independent layers, one of
them deterministic.

## Known limits (honest)
- Role-to-service trust: `trustfeed-harness-exec` trusts `bedrock-agentcore.amazonaws.com` only with `aws:SourceAccount` = this account and
  `aws:SourceArn` = AgentCore resources in this account and region (`infrastructure/iam/harness-exec-trust.template.json`, evidence
  `screenshots/evidence/phase4-harness-trust-policy.json` shows the earlier exact-ARN attempt that was reverted; see FINDING-11). Pinning it to the single harness ARN was tried and broke invocation.
- `ALLOW_USER_PASSWORD_AUTH` on the Cognito client exists so the test script can log in the two synthetic users.
  A real deployment would use SRP or hosted UI.
