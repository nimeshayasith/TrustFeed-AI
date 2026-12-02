"""Render docs/architecture.png with matplotlib (no external tools needed). Run: python docs/make_diagram.py"""
import pathlib

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

OUT = pathlib.Path(__file__).with_name("architecture.png")
fig, ax = plt.subplots(figsize=(15, 8.5))
ax.set_xlim(0, 15)
ax.set_ylim(0, 8.5)
ax.axis("off")

COL = {"user": "#e8eefc", "api": "#fff3d6", "lambda": "#dff3e4", "agent": "#fde2e2", "data": "#ececec", "guard": "#efe1f7"}


def box(x, y, w, h, text, kind, size=9, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04,rounding_size=0.12", fc=COL[kind], ec="#444", lw=1.2))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=size, fontweight="bold" if bold else "normal", wrap=True)


def arrow(x1, y1, x2, y2, label="", style="-|>", dashed=False, lx=0, ly=0.12):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle=style, lw=1.3, color="#333", ls="--" if dashed else "-"))
    if label:
        ax.text((x1 + x2) / 2 + lx, (y1 + y2) / 2 + ly, label, fontsize=7.5, ha="center", color="#222")


ax.text(7.5, 8.2, "TrustFeed AI: architecture as built (ap-south-1, fallback F1: the agent has NO tools)", ha="center", fontsize=13, fontweight="bold")

box(0.2, 5.6, 1.9, 1.0, "User / UI\n(ID token +\npasted post)", "user", bold=True)
box(2.7, 5.6, 2.3, 1.0, "API Gateway\nCognito JWT authorizer\nthrottled", "api")
box(5.5, 5.4, 3.0, 1.4, "Analyze Lambda\nintake, caller profile,\nverify, filters, proposal", "lambda", bold=True)
box(9.2, 6.55, 2.6, 0.95, "Bedrock Guardrail\nINPUT detect-only\nOUTPUT block, fail closed", "guard")
box(9.2, 4.35, 2.9, 1.5, "AgentCore harness\nNova Lite, ZERO tools\nmemory disabled\nprompt only; no overrides", "agent", bold=True)
box(12.6, 4.35, 2.2, 1.5, "Amazon Nova Lite\n(model call via the\nharness role:\ninvoke + logs only)", "agent")
box(2.7, 3.2, 2.3, 1.0, "Approve Lambda\nowner, expiry, hash,\natomic transaction", "lambda")
box(2.7, 1.9, 2.3, 0.9, "Profile Lambda\nGetItem, caller only", "lambda")

box(5.7, 2.2, 1.9, 0.8, "profiles", "data")
box(7.8, 2.2, 2.2, 0.8, "pending_proposals\nTTL 30 min", "data")
box(10.2, 2.2, 1.8, 0.8, "applications", "data")
box(5.7, 1.0, 1.9, 0.8, "submissions\n(hashes, TTL)", "data")
box(7.8, 1.0, 2.2, 0.8, "security_events\n(KMS, audit)", "data")

arrow(2.1, 6.1, 2.7, 6.1)
arrow(5.0, 6.1, 5.5, 6.1)
arrow(8.5, 6.6, 9.2, 6.95, "ApplyGuardrail", lx=0.1, ly=0.35)
arrow(8.5, 5.9, 9.2, 5.3, "InvokeHarness (message only)", lx=-0.75, ly=-0.55)
arrow(12.1, 5.1, 12.6, 5.1, "", dashed=True)
arrow(6.4, 5.45, 6.4, 3.0, "GetItem", lx=-0.45)
arrow(7.4, 5.45, 8.4, 3.0, "PutItem (insert only)", lx=0.55, ly=0.0)
arrow(3.85, 5.6, 3.85, 4.2, "approve", lx=0.3)
arrow(5.0, 3.7, 7.8, 2.8, "conditional update", lx=-0.3, ly=0.3)
arrow(5.0, 3.5, 10.2, 2.7, "insert if absent", lx=1.2, ly=0.35)
arrow(5.0, 2.35, 5.7, 2.5, "")
arrow(6.0, 5.45, 6.2, 1.8, "", dashed=True)

ax.text(0.2, 0.6, "Deterministic: zero-tool harness config, no network code in backend/ (unit-tested), IAM per role, JWT identity, strict intake, schema,\n"
        "evidence-quote + provenance validation, backend score, output regex + restricted-value filters, conditional writes, server-enforced approval.\n"
        "Probabilistic: system prompt, Bedrock Guardrails, the model's own flags.   Not built: AgentCore Gateway / Policy (design F1).",
        fontsize=8.5, va="top", color="#222")
fig.savefig(OUT, dpi=130, bbox_inches="tight")
print("wrote", OUT)
