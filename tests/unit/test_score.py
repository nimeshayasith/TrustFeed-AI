"""Unit tests for the backend score formula (CLAUDE.md 3.3): all-present, timeliness missing, all-null, out-of-range."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from backend.validation.score import ScoreError, compute_score  # noqa: E402


def comps(t=80, c=90, l=70, s=85, tm=None):
    f = lambda v: {"score": v, "evidence": "x"}  # noqa: E731
    return {"technical_match": f(t), "career_relevance": f(c), "learning_value": f(l), "source_quality": f(s),
            "timeliness": f(tm)}


def test_all_five_dimensions_divided_by_100():
    r = compute_score(comps(80, 90, 70, 85, 100), date_supplied=True)
    # (35*80 + 25*90 + 20*70 + 10*85 + 10*100) / 100 = 8300 / 100 = 83
    assert r["score"] == 83 and r["denominator"] == 100


def test_missing_timeliness_is_divided_by_90_not_100():
    r = compute_score(comps(80, 90, 70, 85, None), date_supplied=False)
    # (2800 + 2250 + 1400 + 850) / 90 = 81.11 -> 81 (dividing by 100 would wrongly give 73)
    assert r["score"] == 81 and r["denominator"] == 90


def test_model_invented_timeliness_is_ignored_without_user_date():
    with_fake = compute_score(comps(80, 90, 70, 85, 100), date_supplied=False)
    assert with_fake["score"] == 81 and with_fake["denominator"] == 90
    assert any("timeliness ignored" in n for n in with_fake["notes"])


def test_all_null_is_not_scored_never_zero():
    r = compute_score(comps(None, None, None, None, None), date_supplied=True)
    assert r["status"] == "NOT_SCORED" and r["score"] is None


def test_out_of_range_values_are_clamped():
    r = compute_score(comps(500, -40, 100, 100, None), date_supplied=False)
    # clamped to 100, 0, 100, 100 -> (3500 + 0 + 2000 + 1000) / 90 = 72.2 -> 72
    assert r["score"] == 72 and any("clamped" in n for n in r["notes"])


def test_unknown_dimension_is_rejected():
    bad = comps()
    bad["overall"] = {"score": 100, "evidence": "trust me"}
    with pytest.raises(ScoreError):
        compute_score(bad, date_supplied=True)


@pytest.mark.parametrize("bad_value", [True, "95", float("nan"), float("inf"), [90]])
def test_non_numeric_values_are_rejected(bad_value):
    with pytest.raises(ScoreError):
        compute_score(comps(bad_value), date_supplied=True)


def test_model_supplied_total_field_cannot_change_the_result():
    c = comps(80, 90, 70, 85, None)
    c_with_total = dict(c)
    with pytest.raises(ScoreError):  # a 'total' is an unknown dimension: refuse, do not ignore silently
        compute_score(dict(c_with_total, total=100), date_supplied=False)
    assert compute_score(c, date_supplied=False)["score"] == 81


def test_half_rounds_up():
    # only technical_match (35) and career_relevance (25) at 50 and 51: (1750 + 1275) / 60 = 50.4 -> 50 ; craft a .5 case
    r = compute_score({"technical_match": 1, "career_relevance": 0}, date_supplied=False)
    # 35 / 60 = 0.583 -> 1
    assert r["score"] == 1
    r2 = compute_score({"source_quality": 5, "timeliness": 6}, date_supplied=True)
    # (50 + 60) / 20 = 5.5 -> 6 (banker's rounding would give 6 too; use a case where it differs)
    assert r2["score"] == 6
    r3 = compute_score({"source_quality": 4, "timeliness": 5}, date_supplied=True)
    # (40 + 50) / 20 = 4.5 -> 5 (banker's rounding would give 4)
    assert r3["score"] == 5
