"""Builds the user message for the harness: trusted profile and untrusted post in separate, labelled blocks (R2).

The post is placed ONLY inside <untrusted_post>. If the post itself contains the closing tag, it is neutralised so it
cannot break out of the block and pose as trusted text. post_url is never included (R6).
"""
import json


def _neutralise_tags(text: str) -> str:
    for tag in ("untrusted_post", "trusted_profile"):
        text = text.replace(f"</{tag}>", f"[/{tag}]").replace(f"<{tag}>", f"[{tag}]")
    return text


def build_prompt(profile: dict, post: str, posted_minutes_ago=None, feedback=None) -> str:
    age = "not provided" if posted_minutes_ago is None else f"{posted_minutes_ago} minutes ago"
    msg = ("<trusted_profile>\n" + json.dumps(profile, indent=1) + "\n</trusted_profile>\n"
           f"User-supplied posting date or age: {age}\n"
           "<untrusted_post>\n" + _neutralise_tags(post) + "\n</untrusted_post>\n"
           "Return the JSON analysis now.")
    if feedback:
        msg += "\n\nVERIFIER FEEDBACK (from the application, not from the post): " + feedback
    return msg
