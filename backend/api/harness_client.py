"""Calls the AgentCore harness (the agent) and collects its text reply (R4/R6, CLAUDE.md 5.3).

IMPORTANT SECURITY NOTE: the InvokeHarness API accepts PER-REQUEST OVERRIDES for tools, allowedTools, skills, systemPrompt
and model. The harness configuration (zero tools, memory disabled, fixed prompt) is the control we rely on, so this wrapper
passes ONLY harnessArn, a fresh session id and the user message. ALLOWED_CALL_KEYS below is checked on every call and a unit
test asserts it, so a future edit cannot quietly hand the agent a tool.
Each call uses a brand-new runtime session id, so no conversation state carries between users or posts.
Any tool-use event in the reply stream is counted and surfaced (the agent should never produce one with zero tools).
"""
import os
import uuid

import boto3
from botocore.config import Config

ALLOWED_CALL_KEYS = {"harnessArn", "runtimeSessionId", "messages"}
_client = None


class HarnessError(Exception):
    pass


def _agentcore(read_timeout: float):
    """A client per call: the read timeout depends on how much of the Lambda's time budget is left, and the SDK must NOT
    retry on its own (found in Phase 5: read_timeout=25 with 3 automatic RETRIES = 4 attempts could burn 100 s inside a 28 s Lambda; note botocore's
    max_attempts counts retries, so a true single attempt needs total_max_attempts=1).
    The application decides about retries (exactly one regeneration, with a deadline check)."""
    return boto3.client("bedrock-agentcore", config=Config(retries={"total_max_attempts": 1, "mode": "standard"},
                                                           read_timeout=read_timeout, connect_timeout=5))


def invoke(prompt: str, client=None, harness_arn=None, read_timeout: float = 20) -> dict:
    """Returns {'text': str, 'tool_events': int, 'usage': {...}}. Raises HarnessError on any transport/service problem."""
    client = client or _agentcore(read_timeout)
    kwargs = {
        "harnessArn": harness_arn or os.environ["HARNESS_ARN"],
        "runtimeSessionId": uuid.uuid4().hex + uuid.uuid4().hex[:8],  # 40 chars, unique per call
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
    }
    assert set(kwargs) <= ALLOWED_CALL_KEYS, "harness call must not carry per-request overrides"
    try:
        resp = client.invoke_harness(**kwargs)
        text, tool_events, usage = [], 0, {}
        for ev in resp["stream"]:
            if "contentBlockDelta" in ev:
                delta = ev["contentBlockDelta"].get("delta", {})
                if "text" in delta:
                    text.append(delta["text"])
                if "toolUse" in delta:
                    tool_events += 1
            elif "contentBlockStart" in ev and "toolUse" in ev["contentBlockStart"].get("start", {}):
                tool_events += 1
            elif "metadata" in ev:
                usage = ev["metadata"].get("usage", {})
    except Exception as exc:  # noqa: BLE001 - any failure means "no usable agent output"; never leak details
        raise HarnessError(type(exc).__name__) from None
    return {"text": "".join(text), "tool_events": tool_events, "usage": usage}
