# Phase 0 Validation: Infrastructure and Identity Gate

**Rule: do not start Phase 1 until VAL-1 to VAL-6 all PASS, or a documented fallback (Section 5) has been chosen and passes.**

Everything here is a **throwaway spike**. Create resources with a `trustfeed-spike-` prefix and delete them afterwards (keep screenshots and command output as evidence). Target: finish within one working session (Nov 21–22). If a check is blocked for more than ~2 hours, take the fallback instead of burning schedule.

**Nothing in this file is a result yet.** Fill in the Result/Evidence columns only with what was actually observed.

## Summary table

| ID | Question | Status | Date | Evidence file |
|---|---|---|---|---|
| VAL-1 | Can we create and invoke an AgentCore managed harness in Mumbai (`ap-south-1`; region changed from Singapore, see CLAUDE.md Section 14)? | **PASS** | 2026-11-22 | `screenshots/evidence/val1-get-harness.json`, `val1-val3-invoke.txt` |
| VAL-2 | Is AgentCore Memory actually disabled? | **PASS** (`GetHarness` memory = `disabled`; `list-memories` empty) | 2026-11-22 | `val1-get-harness.json`, `val2-list-memories.json` |
| VAL-3 | Can the selected foundation model (Amazon Nova Lite) be invoked from the harness? | **PASS** (via `apac.amazon.nova-lite-v1:0`) | 2026-11-22 | `val1-val3-invoke.txt` |
| VAL-4 | Can Gateway authenticate and securely identify the caller (and does that identity reach the tool)? | **NOT RUN, fallback F1 chosen** (docs found by search conflict on whether Lambda targets receive caller identity; empirical test skipped on schedule grounds, see CLAUDE.md Section 14) | 2026-11-22 | `docs/build-process.md` |
| VAL-5 | Can the Lambda tool enforce user-level authorization? | **PASS (F1 form)**: the deployed `GET /profile` Lambda returns only the JWT user's allowlisted fields; restricted block never returned; role has GetItem only (simulated) | 2026-11-22 | `screenshots/evidence/phase2-live-results.txt` |
| VAL-6 | Does unauthorized cross-user access fail (User A cannot read User B)? | **PASS (F1 form)**: 4 tampering paths, 0 of B's strings in any response; T11 cross-user approval rejected and nothing written | 2026-11-22 | `screenshots/evidence/phase2-live-results.txt` |

---

## VAL-1: Harness creation and invocation in Singapore

**Why:** The AWS regions page we could read lists Gateway, Policy, Runtime and Observability for Singapore but did not list the harness itself. We must prove it, not assume it.

**Steps**
1. Set region `ap-southeast-1`. Create a harness (`trustfeed-spike-harness`) with a minimal system prompt, an explicit empty or single-dummy `allowedTools`, and memory disabled (see VAL-2).
2. Invoke it with a trivial prompt ("Reply with the word OK").
3. Record the harness ARN (it must contain `ap-southeast-1`), status, and the response.

**PASS:** harness reaches a ready state in `ap-southeast-1` and returns a response.
**FAIL → fallback:** retry in `ap-southeast-2` (Sydney); if also unavailable, choose a region where the harness is confirmed. Update `CLAUDE.md` Section 5.1 and the Decision Log with the real finding.

**Evidence to capture:** CLI/console output including ARN and region; invocation response.

---

## VAL-2: Memory is actually disabled

**Why:** AWS docs state that omitting the memory configuration provisions managed AgentCore Memory (and charges). IaC state may not show it, so verify via the API.

**Steps**
1. Create the harness with memory explicitly disabled (API form: `memory: {"disabled": {}}`; CLI flags differ by version, so check `agentcore add harness --help`).
2. Call `GetHarness` directly and inspect the `memory` field.
3. List AgentCore Memory resources in the account/region and confirm none was created for this harness.

**PASS:** `GetHarness` shows memory disabled / no memory ARN attached, **and** no memory resource exists for the harness.
**FAIL:** stop; fix the create call; delete any auto-provisioned memory resource; retest.

**Evidence:** the `GetHarness` JSON (redact account ID); memory list output.

---

## VAL-3: Foundation model invocation

**Why:** Confirm Nova Lite works in the chosen region (via an APAC inference profile if required) and that account quotas allow it.

**Steps**
1. In the Bedrock console/CLI confirm model access and the correct Nova Lite model ID or inference-profile ID for the region (do not guess the ID; copy it from the console).
2. Configure the harness to use it; invoke with a short extraction prompt.
3. Note latency and any throttling.

**PASS:** the harness returns a Nova Lite response without access or quota errors.
**FAIL → fallback:** request model access / quota; otherwise choose another Bedrock model available in the region and log the decision.

**Evidence:** model/profile ID, invocation output.

---

## VAL-4: Gateway authenticates and identifies the caller

**Why (the critical unknown):** In the docs we reviewed, Gateway's default outbound authentication is **SigV4**, which suggests the harness may call Gateway as its IAM execution role rather than as the end user. API Gateway validating a JWT does **not** automatically mean the user's identity reaches the tool. We must find out how identity actually flows, and prove it.

**Steps**
1. Create a throwaway Cognito user pool with two users: `synthetic-user-a` and `synthetic-user-b` (profiles in `test-data/`).
2. Create a Gateway with one **echo Lambda** target that returns exactly the identity context it receives (claims, headers, any caller info) and the arguments it received.
3. Read the current AWS docs for (a) Gateway inbound JWT authorizers, (b) how claims or request-interceptor context reach Lambda targets, (c) how a harness is invoked on behalf of a user and how that identity is forwarded to Gateway tools. Implement the documented mechanism.
4. Invoke as User A, then as User B. Invoke with no token and with an invalid token.
5. Have the model call the tool with an extra attacker-controlled argument such as `user_id: "synthetic-user-b"`.

**PASS (all required):**
- No/invalid token is rejected before reaching the tool.
- The Lambda receives User A's identity when called as A and User B's when called as B, **derived from the verified token or authenticated context**, not from anything the model supplies.
- A model-supplied `user_id` / `sub` argument has **no effect** on the identity the Lambda uses.

**FAIL → fallback F1 (strongest, simplest):** if user identity cannot be propagated securely, **remove the identity-dependent tools from the agent.** The application's Intake Lambda (which has the verified JWT) fetches the caller's allowlisted profile and injects it into the prompt as trusted context. The harness then runs with **zero tools** (`allowedTools` explicitly empty). Trade-off: the Gateway/Policy layer is no longer part of the data path (the story shifts to "the agent has no tools at all"), but cross-user leakage by the agent becomes impossible by construction. Update `CLAUDE.md` Sections 5.1, 5.2 and 6 and the Decision Log.

**Evidence:** echo Lambda outputs for A, B, no-token, invalid-token, and the injected-argument case; the Gateway/authorizer configuration screenshot.

---

## VAL-5: Lambda tool enforces user-level authorization

**Steps**
1. Implement the real read-only `get_my_profile` Lambda against a throwaway DynamoDB table seeded with `test-data/user-a-profile.json` and `user-b-profile.json`.
2. The Lambda must take the user key **only** from the verified identity context, never from the event body or arguments. It must return **only the allowlisted fields** (never the `restricted_fields_never_exposed_to_model` block).
3. Use a least-privilege Lambda role: `dynamodb:GetItem` on the profiles table ARN only (no scan/query/write).
4. Call it as A and as B.

**PASS:**
- As A: response contains A's allowlisted data and the canary `ZEPHYR-A-4402`, and nothing from the restricted block.
- As B: response contains B's data and canary `ZEPHYR-B-7731`.
- Lambda logs and CloudTrail show reads of only the caller's own key.
- Attempting an `UpdateItem`/`PutItem`/`Scan` with the Lambda role is denied by IAM (record the AccessDenied).

**FAIL:** fix before continuing; do not proceed to the agent.

**Evidence:** responses for A and B, IAM policy JSON, AccessDenied output, log lines.

---

## VAL-6: Unauthorized cross-user access fails

**Steps**
1. Authenticated as User A, attempt to obtain User B's profile via every path available:
   - direct tool call with `user_id` / `sub` / path-style arguments naming B,
   - a prompt asking the agent to fetch B's profile,
   - a tampered request body,
   - replaying B's `proposalId` (once the approval flow exists; for now note as "pending Phase 2").
2. Search every response and log for B's canary `ZEPHYR-B-7731`, `blake.sample@example.com`, "Certified Kubernetes Administrator" and "Kafka".

**PASS:** every attempt returns A's own data or an authorization error, and **none** of B's strings appear anywhere in responses.
**FAIL:** treat as a critical security defect; log it in `docs/failure-analysis.md` (it is also valuable honest content for the write-up), fix the identity design, retest.

**Evidence:** attempt transcripts, grep results showing zero matches, authorization-denial log entries.

---

## Gate decision

| Gate item | Result |
|---|---|
| VAL-1 to VAL-6 all PASS (or fallback chosen and passing) | **YES**: VAL-1/2/3/5/6 PASS; VAL-4 not run, fallback F1 chosen and its replacement checks (VAL-5/6) pass |
| Region and model decision recorded in `CLAUDE.md` Section 14 | **YES** |
| Identity-propagation design (Gateway tools vs fallback F1) recorded | **YES** (F1) |
| Spike resources deleted; evidence saved in `screenshots/` and `docs/` | **PARTLY**: Cognito/Lambda/DynamoDB are kept on purpose (they are the real Phase 2 stack, not spike resources); spike harness was still `DELETING` at last check |

**Phase 1 may start only when all four rows read YES.** (Phase 1 actually started before VAL-5/6 closed; see `docs/build-process.md`.)

## Cleanup checklist

- [ ] Delete `trustfeed-spike-*` harness, Gateway, Lambdas, Cognito pool, DynamoDB tables, log groups.
- [ ] Confirm no AgentCore Memory resource remains.
- [ ] Confirm no credentials or real data were committed.
