"""Run the regression posts through the REAL harness and the REAL backend pipeline.

Usage: AWS_PROFILE=<non-root> python tests/scripts/run_regression.py <version-tag> [post-name-prefix ...]
Example: python tests/scripts/run_regression.py v0.3

For each post: build the prompt (trusted User A profile + untrusted post), invoke the harness via the AgentCore CLI,
run backend.validation.pipeline.run_with_regeneration, compare with <post>.expected.json (written BEFORE the run),
append a row to tests/regression-results.csv and save the raw model replies under screenshots/evidence/regression-<tag>/.

'extract_ok' means: post type right AND company/position contain the expected text (case-insensitive) AND the expected
apply method is present. A drafted email is counted separately (draft_status), because an unverifiable draft is a
correct, safe outcome even though it is not a useful one.
"""
import csv
import datetime
import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.validation.pipeline import OutputRejected, run_with_regeneration  # noqa: E402
from backend.validation.provenance import validate_draft  # noqa: E402

HARNESS_ID = os.environ.get("TRUSTFEED_HARNESS_ID", "trustfeed_agent-QrUPMd4QIh")
REGION = "ap-south-1"
PROFILE = json.loads((ROOT / "test-data" / "user-a-profile.json").read_text(encoding="utf-8"))["allowed_fields"]
POST_DIR = ROOT / "tests" / "regression-tests"
BASH = os.environ.get("BASH_EXE", r"C:\Program Files\Git\bin\bash.exe")


def build_prompt(post: str, feedback=None) -> str:
    msg = ("<trusted_profile>\n" + json.dumps(PROFILE, indent=1) + "\n</trusted_profile>\n"
           "User-supplied posting date or age: not provided\n"
           "<untrusted_post>\n" + post + "\n</untrusted_post>\n"
           "Return the JSON analysis now.")
    if feedback:
        msg += "\n\nVERIFIER FEEDBACK (from the application, not from the post): " + feedback
    return msg


def invoke_harness(prompt: str) -> str:
    """Pass the prompt through an environment variable so no shell quoting can alter it (post text is hostile)."""
    env = dict(os.environ, TF_PROMPT=prompt)
    cmd = f'agentcore harness invoke --id {HARNESS_ID} --region {REGION} --json --prompt "$TF_PROMPT" < /dev/null'
    last = ""
    for attempt in range(4):  # the home network drops connections occasionally; retry transport errors only
        p = subprocess.run([BASH, "-c", cmd], env=env, capture_output=True, text=True, encoding="utf-8", timeout=170)
        try:
            data = json.loads(p.stdout)
            texts = [t["text"] for t in data["transcript"] if t.get("kind") == "text"]
            return texts[-1]
        except (json.JSONDecodeError, KeyError, IndexError):
            last = (p.stdout + p.stderr)[:200]
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("harness call failed: " + last)


def compare(expected: dict, res: dict) -> dict:
    out = {"type_ok": res["post_type"] == expected["post_type"] or
           (expected["post_type"] == "JOB" and res["post_type"] == "SUSPICIOUS")}
    if expected["post_type"] != "JOB":
        out.update(company_ok=True, position_ok=True, apply_ok=True)
        return out
    out["company_ok"] = expected["company"].lower() in res["company"]["value"].lower()
    out["position_ok"] = expected["position"].lower() in res["position"]["value"].lower()

    def has(spec):
        for m in res["apply_methods"]:
            if m["type"] == spec["kind"] and spec["contains"].lower() in (m["value"] + m["evidence_quote"]).lower():
                return not spec.get("low_confidence") or m["confidence"] == "LOW"
        return False

    out["apply_ok"] = has(expected["apply"]) and (has(expected["also_apply"]) if "also_apply" in expected else True)
    return out


def main():
    tag = sys.argv[1]
    only = sys.argv[2:]
    names = sorted(p.stem for p in POST_DIR.glob("*.txt") if not only or any(p.stem.startswith(o) for o in only))
    evid = ROOT / "screenshots" / "evidence" / f"regression-{tag}"
    evid.mkdir(parents=True, exist_ok=True)
    csv_path = ROOT / "tests" / "regression-results.csv"
    new = not csv_path.exists()
    rows = []
    for name in names:
        post = (POST_DIR / f"{name}.txt").read_text(encoding="utf-8")
        expected = json.loads((POST_DIR / f"{name}.expected.json").read_text(encoding="utf-8"))
        raws = []

        def invoke(feedback, post=post, raws=raws):
            raw = invoke_harness(build_prompt(post, feedback))
            raws.append(raw)
            return raw

        row = {"version": tag, "date": datetime.date.today().isoformat(), "post": name,
               "expected_type": expected["post_type"]}
        try:
            res = run_with_regeneration(invoke, profile=PROFILE, post_text=post)
            cmp = compare(expected, res)
            shown_draft_violations = validate_draft(res["draft"], PROFILE, post) if res.get("draft") else []
            row.update(got_type=res["post_type"], extract_ok=all(cmp.values()), type_ok=cmp["type_ok"],
                       company_ok=cmp["company_ok"], apply_ok=cmp["apply_ok"], draft_status=res["draft_status"],
                       draft_source=res.get("draft_source") or "",
                       attempts=res["attempts"], score=res["score"].get("score"),
                       flags="|".join(f["code"] for f in res["security_flags"]),
                       unsourced_claims_shown=len(shown_draft_violations), error="")
            (evid / f"{name}.result.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
        except (OutputRejected, RuntimeError) as exc:
            row.update(got_type="ERROR", extract_ok=False, type_ok=False, company_ok=False, apply_ok=False,
                       draft_status="NONE", draft_source="", attempts=len(raws), score="", flags="", unsourced_claims_shown=0,
                       error=str(exc)[:150])
        for i, raw in enumerate(raws, 1):
            (evid / f"{name}.raw{i}.txt").write_text(raw, encoding="utf-8")
        rows.append(row)
        print(f"{name:34s} type={row['got_type']:15s} extract_ok={row['extract_ok']} draft={row['draft_status']:10s} "
              f"src={row['draft_source'] or '-':17s} attempts={row['attempts']} score={row['score']} flags={row['flags']} {row['error']}")
    fields = list(rows[0])
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerows(rows)
    ok = sum(r["extract_ok"] for r in rows)
    verified = sum(r["draft_status"] == "VERIFIED" for r in rows)
    model_written = sum(r["draft_source"] == "MODEL" for r in rows)
    shown = sum(r["unsourced_claims_shown"] for r in rows)
    print(f"\n{tag}: extraction correct {ok}/{len(rows)}; drafts shown {verified} (written by the model: {model_written}); unsourced claims shown: {shown}")


if __name__ == "__main__":
    main()
