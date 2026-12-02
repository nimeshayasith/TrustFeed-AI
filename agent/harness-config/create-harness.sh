#!/usr/bin/env bash
# Recreates the TrustFeed harness exactly as built in Phase 1. Run with a NON-ROOT profile: export AWS_PROFILE=...
# Each flag maps to a rule; see CLAUDE.md Section 6.
set -euo pipefail
ACC=$(aws sts get-caller-identity --query Account --output text)
agentcore harness create --region ap-south-1 --json < /dev/null \
  --name trustfeed_agent \
  --execution-role-arn "arn:aws:iam::$ACC:role/trustfeed-harness-exec" \
  --system-prompt "$(cat "$(dirname "$0")/../instructions/system-prompt.md")" \
  --model '{"bedrockModelConfig":{"modelId":"apac.amazon.nova-lite-v1:0","maxTokens":3000,"temperature":0}}' \
  --memory '{"disabled":{}}' \
  --allowed-tools '@trustfeed/none' \
  --max-iterations 1 --max-tokens 4000 --timeout-seconds 90 \
  --tags project=trustfeed phase=1
# --memory disabled        : no managed memory (omitting it would create one)
# --allowed-tools @trustfeed/none : explicit allowlist matching nothing; tools is [] (F1: zero tools). NEVER '*'.
# --execution-role-arn     : our minimal role, not the CLI default (FINDING-02)
# --max-*/--timeout        : action limits
