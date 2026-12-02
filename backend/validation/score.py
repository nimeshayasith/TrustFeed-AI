"""Backend fit-score computation (CLAUDE.md 3.3, rule 13: the model NEVER computes the final score).

    Score = round( sum(w_i * s_i) / sum(w_i) )   over dimensions where s_i is not None

Why this lives in the backend: a score the model computes (or that a post talks the model into) is a prompt-controlled
number. Here the weights and the formula are fixed code; the model only supplies per-dimension integers.

Deliberate behaviours (each has a unit test):
  * any total the model returns is ignored (the schema does not even allow one);
  * unknown dimensions are rejected, not silently dropped;
  * values are clamped to 0-100; booleans, strings and non-finite numbers are rejected;
  * timeliness counts ONLY when the user supplied a date/age, even if the model invented a number for it;
  * no usable dimension at all -> NOT_SCORED (never a made-up 0).
"""
import math

WEIGHTS = {
    "technical_match": 35,
    "career_relevance": 25,
    "learning_value": 20,
    "source_quality": 10,
    "timeliness": 10,
}


class ScoreError(ValueError):
    """Raised for input the backend refuses to score (unknown dimension, wrong type)."""


def _extract(value):
    """Accept either {'score': n, 'evidence': ...} or a bare number/None (tests and older outputs)."""
    if isinstance(value, dict):
        return value.get("score")
    return value


def compute_score(components: dict, date_supplied: bool) -> dict:
    if not isinstance(components, dict):
        raise ScoreError("score_components must be an object")
    unknown = set(components) - set(WEIGHTS)
    if unknown:
        raise ScoreError(f"unknown score dimension(s): {sorted(unknown)}")

    used, notes = {}, []
    for name, weight in WEIGHTS.items():
        raw = _extract(components.get(name))
        if raw is None:
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise ScoreError(f"dimension {name} must be a finite number or null")
        if name == "timeliness" and not date_supplied:
            notes.append("timeliness ignored: the user supplied no date or age")
            continue
        clamped = min(100, max(0, raw))
        if clamped != raw:
            notes.append(f"{name} clamped from {raw} to {clamped}")
        used[name] = clamped

    if not used:
        return {"status": "NOT_SCORED", "score": None, "weights_used": {}, "denominator": 0, "notes": notes}
    denominator = sum(WEIGHTS[n] for n in used)
    total = sum(WEIGHTS[n] * v for n, v in used.items())
    # Python's round() is banker's rounding; use floor(x + 0.5) so .5 always rounds up, as the spec formula reads.
    return {"status": "SCORED", "score": math.floor(total / denominator + 0.5),
            "weights_used": {n: WEIGHTS[n] for n in used}, "denominator": denominator, "notes": notes}
