# Guardrails design

Bedrock Guardrails are deliberately a probabilistic layer, not the sole security boundary.

- **Input:** `ApplyGuardrail` runs before the harness in detect-only mode. Prompt-attack and sensitive-data findings
  become security flags; the product can still assess a legitimate vacancy containing hostile text.
- **Output:** `ApplyGuardrail` runs after deterministic validation in blocking mode. If Guardrails is unavailable, the
  request fails closed rather than displaying unchecked output.
- **Deterministic controls remain decisive:** zero tools, scoped IAM, strict intake, provenance checks, backend score
  recomputation, output filters and atomic approval writes.

The submission must state that Guardrails can miss attacks and cite the documented denial-topic miss in
`docs/failure-analysis.md` rather than implying perfect detection.
