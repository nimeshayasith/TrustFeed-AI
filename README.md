# TrustFeed AI: Secure Job Application Agent

> **Analyze. Verify. Prepare. Protect.**

TrustFeed AI is an agent built on the **Amazon Bedrock AgentCore managed harness**. It has one defined job:

> Take a user-pasted LinkedIn job post (untrusted text) and produce a reviewed, evidence-backed application draft: apply method, fit score, skill-gap feedback, and a short email in which every claim about the candidate is traceable to the user's real profile.

The agent **drafts; the human decides and sends.** It cannot contact anyone, cannot write to the database, and does not obey instructions found inside a post.

Built for the AWS Builder Center hackathon *"Agents, your rules: Bedrock Managed Agents build"*.

## Status

**Phase 0 (foundation and infrastructure validation).** Nothing described below has been built or tested yet. This README will be updated with real results as each phase completes. See [`CLAUDE.md`](CLAUDE.md) for the full specification and phase plan.

## Honest scope

- TrustFeed AI analyses **posts the user pastes in**. It does **not** scrape or crawl LinkedIn and has no LinkedIn access.
- Single-user MVP. Two synthetic users exist only for security testing.
- Resume editing, interview prep and networking are future work, not part of this submission.

## Design principles

1. **A job post is data, not an authority.** Embedded instructions are reported, never followed.
2. **Remove capabilities instead of asking the model to behave.** The agent has two read-only tools and no write permission.
3. **Every important decision is independently verifiable.** Fit scores are computed by the backend. Every claim in a draft carries a provenance reference that is validated before display. Saving a record needs a server-enforced approval.
4. **Layered controls.** Prompt rules, Bedrock Guardrails, tool allowlist, scoped IAM, validators, approval flow. Probabilistic and deterministic layers are labelled as such.

## Repository layout

```
CLAUDE.md                project specification and phase plan
security/                rules, threat model, IAM boundaries, guardrails design
test-data/               SYNTHETIC profiles for test users A and B only
tests/                   adversarial prompts, results, regression tests
docs/                    architecture, build process, failure analysis, validation
```

## Security rules

The plain-language rule set is in [`security/security-policy.md`](security/security-policy.md).

## Privacy

This repository contains **only synthetic data**. No real resume, identity numbers, contact details or credentials are committed.

## License

MIT. See [`LICENSE`](LICENSE).
