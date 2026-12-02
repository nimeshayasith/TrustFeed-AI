"""Check one harness invocation result against agent/tool-definitions/output-schema.json.

Usage: python tests/scripts/validate_output.py <invoke-result.json>

Why this exists: CLAUDE.md requires that the backend validates model output against the schema BEFORE anything is
shown. This is the same check as a stand-alone script so Phase 1 can prove "schema-valid JSON" with real output.
It is deliberately strict about format: a ```json fence around the answer is reported (the production validator
will decide whether to tolerate it) and extra or renamed fields fail because additionalProperties is false.
"""
import json
import pathlib
import re
import sys

import jsonschema

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "agent/tool-definitions/output-schema.json").read_text(encoding="utf-8"))


def extract_model_text(invoke_result: dict) -> str:
    texts = [t["text"] for t in invoke_result["transcript"] if t.get("kind") == "text"]
    return texts[-1]


def parse_model_json(text: str):
    """Return (obj, notes). Notes list format problems that are not fatal here."""
    notes = []
    stripped = text.strip()
    m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.S)
    if m:
        notes.append("output was wrapped in a markdown code fence")
        stripped = m.group(1)
    return json.loads(stripped), notes


def main(path: str) -> int:
    result = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    text = extract_model_text(result)
    try:
        obj, notes = parse_model_json(text)
    except json.JSONDecodeError as exc:
        print("FAIL: not parseable JSON:", exc)
        return 1
    for n in notes:
        print("NOTE:", n)
    errors = sorted(jsonschema.Draft7Validator(SCHEMA).iter_errors(obj), key=lambda e: list(e.path))
    if errors:
        print(f"FAIL: {len(errors)} schema error(s)")
        for e in errors[:25]:
            print(" -", "/".join(map(str, e.path)) or "(root)", ":", e.message[:160])
        return 1
    print("PASS: output is schema-valid")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
