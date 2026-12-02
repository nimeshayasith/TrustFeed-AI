"""Regression checks for R4/R6: the browser UI must not regain send or upload capability."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_frontend_has_no_gmail_api_or_direct_send_path():
    combined = "\n".join(
        (ROOT / "frontend" / name).read_text(encoding="utf-8")
        for name in ("app.js", "index.html", "config.js", "config.example.js", "draft-editor.jsx")
    ).lower()
    forbidden = (
        "gmail.googleapis.com",
        "googleclientid",
        "gmail.compose",
        "gmail.send",
        "messages/send",
        "attach resume",
        "send directly",
    )
    assert not [term for term in forbidden if term in combined]


def test_frontend_csp_allows_only_project_aws_endpoints():
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "execute-api.ap-south-1.amazonaws.com" in html
    assert "cognito-idp.ap-south-1.amazonaws.com" in html
    assert "accounts.google.com" not in html
