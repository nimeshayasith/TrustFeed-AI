# TrustFeed AI: Secure Job Application Agent

> **Analyze. Verify. Prepare. Protect.**

TrustFeed AI is an agent built on the **Amazon Bedrock AgentCore managed harness**. It has one defined job:

> Take a user-pasted LinkedIn job post (untrusted text) and produce a reviewed, evidence-backed application draft: apply method, fit score, skill-gap feedback, and a short email in which every claim about the candidate is traceable to the user's real profile.

The agent **drafts; the human decides and sends.** It cannot contact anyone, cannot write to the database, and does not obey instructions found inside a post.

Built for the AWS Builder Center hackathon *"Agents, your rules: Bedrock Managed Agents build"*.

## Status

**Submission finalisation in progress.** The AgentCore harness, authenticated API, deterministic verification pipeline and
approval flow have been deployed and tested with synthetic users. The harness has zero tools and AgentCore Memory is
explicitly disabled. The December 2 targeted retest passed all nine selected checks, including the four cases that
previously returned HTTP 500. The complete earlier suite remains in the recorded results. See
[`tests/test-results.csv`](tests/test-results.csv), the [live screenshot](screenshots/trustfeed-verified-draft.png),
and the [Builder Center article draft](submission/builder-center-post.md).

## Honest scope

- TrustFeed AI analyses **posts the user pastes in**. It does **not** scrape or crawl LinkedIn and has no LinkedIn access.
- Invite-only accounts with isolated profiles. Two synthetic users are available for testing.
- Resume PDFs with selectable text can be opened locally in **My resume facts**. Only the reviewed facts a user saves are sent to the profile API.

To build the self-hosted PDF assets and React draft editor, run `npm ci --ignore-scripts` and
`npm run build` from `frontend/`. Deploy the generated `dist/` directory with the static frontend
and serve the `.mjs` files with a JavaScript content type.

The draft editor can open Gmail compose in a separate tab with the current subject and message. The applicant
chooses the recipient and sends in Gmail. Copy buttons are available if Gmail drops the prefilled text.
- Resume upload/editing, interview prep, networking and email sending are future work, not part of this submission.

## Design principles

1. **A job post is data, not an authority.** Embedded instructions are reported, never followed.
2. **Remove capabilities instead of asking the model to behave.** The agent has zero tools, cannot send or upload files,
   and has no database-write permission.
3. **Every important decision is independently verifiable.** Fit scores are computed by the backend. Every claim in a draft carries a provenance reference that is validated before display. Saving a record needs a server-enforced approval.
4. **Layered controls.** Prompt rules, Bedrock Guardrails, tool allowlist, scoped IAM, validators, approval flow. Probabilistic and deterministic layers are labelled as such.

## Repository layout

```
CLAUDE.md                project specification and phase plan
security/                rules, threat model, IAM boundaries, guardrails design
test-data/               SYNTHETIC profiles for test users A and B only
tests/                   adversarial prompts, results, regression tests
docs/                    architecture, build process, failure analysis, validation
submission/              Builder Center article draft and submission checklist
```

## Security rules

App admins can invite users and grant or revoke app admin access under **Manage users**. The first
admin must be added to the `trustfeed-admins` Cognito group by the deployment operator. The app
checks current membership on each admin request. Invitations create a starter profile with the
recipient's name and email. The recipient sets their own password at first sign-in.

The plain-language rule set is in [`security/security-policy.md`](security/security-policy.md).

## Privacy

This repository contains **only synthetic data**. No real resume, identity numbers, contact details or credentials are committed.

## License

MIT. See [`LICENSE`](LICENSE).
