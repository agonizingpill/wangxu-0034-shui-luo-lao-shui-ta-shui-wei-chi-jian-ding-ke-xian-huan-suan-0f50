"""Unit tests for the paper-tape reconstruction solver (no database needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.tape_solver import (  # noqa: E402
    Candidate,
    Infeasible,
    MAX_RATE_MM_PER_MIN,
    Stroke,
    find_conflicts,
    solve,
)


def cand(id, seq, pass_ref, tick, conf):
    return Candidate(id=id, seq=seq, pass_ref=pass_ref, tick=tick, confidence=conf, mm=tick)


def test_clearest_path_wins_when_feasible():
    strokes = [Stroke(1, 0.0), Stroke(2, 1.0), Stroke(3, 2.0)]
    candidates = {
        1: [cand(1, 1, "a", 1000, 0.95)],
        2: [cand(2, 2, "a", 1005, 0.90), cand(3, 2, "b", 1200, 0.70)],
        3: [cand(4, 3, "a", 1010, 0.90)],
    }
    plan = solve(strokes, candidates)
    assert [c.candidate.tick for c in plan.choices] == [1000, 1005, 1010]
    assert plan.choices[1].gave_up_clearest is False
    assert plan.choices[1].abandoned[0].tick == 1200


def test_rate_limit_forces_a_lower_confidence_neighbour():
    # The clearest stroke 3 is a short spike 120 mm above the trend; no 10mm/min
    # trace can reach it and come back, so the trace drops the spike.
    strokes = [Stroke(1, 0.0), Stroke(2, 1.0), Stroke(3, 2.0), Stroke(4, 3.0)]
    candidates = {
        1: [cand(1, 1, "a", 1000, 0.95)],
        2: [cand(2, 2, "a", 1005, 0.90)],
        3: [cand(3, 3, "a", 1010, 0.85), cand(4, 3, "b", 1190, 0.99)],
        4: [cand(5, 4, "a", 1015, 0.80), cand(6, 4, "b", 1050, 0.97)],
    }
    plan = solve(strokes, candidates)
    assert [c.candidate.tick for c in plan.choices] == [1000, 1005, 1010, 1015]
    assert plan.choices[2].gave_up_clearest is True
    assert plan.choices[2].reason == "rate_limit_at_neighbour"
    for transition in plan.transitions:
        assert transition.rate_mm_per_min <= MAX_RATE_MM_PER_MIN + 1e-9


def test_short_peak_kept_when_reachable():
    # A real short peak sampled a full minute apart can still fit the rate.
    strokes = [Stroke(1, 0.0), Stroke(2, 1.0), Stroke(3, 2.0)]
    candidates = {
        1: [cand(1, 1, "a", 1000, 0.9)],
        2: [cand(2, 2, "a", 1008, 0.9)],
        3: [cand(3, 3, "a", 1016, 0.9)],
    }
    plan = solve(strokes, candidates)
    assert [c.candidate.tick for c in plan.choices] == [1000, 1008, 1016]


def test_half_minute_gap_halves_the_budget():
    # 10 mm/min over 30 s allows only 5 mm; the 8 mm "peak" must be dropped.
    strokes = [Stroke(1, 0.0), Stroke(2, 0.5), Stroke(3, 1.0)]
    candidates = {
        1: [cand(1, 1, "a", 1000, 0.9)],
        2: [cand(2, 2, "a", 1008, 0.99), cand(3, 2, "a", 1004, 0.7)],
        3: [cand(4, 3, "a", 1008, 0.9)],
    }
    plan = solve(strokes, candidates)
    assert [c.candidate.tick for c in plan.choices] == [1000, 1004, 1008]
    assert plan.choices[1].reason == "rate_limit_at_neighbour"


def test_conflict_only_when_both_passes_cover_the_stroke():
    candidates = {
        2: [cand(1, 2, "a", 1005, 0.9), cand(2, 2, "b", 1005, 0.8)],
        3: [cand(3, 3, "a", 1010, 0.9), cand(4, 3, "b", 1015, 0.9)],
        4: [cand(5, 4, "a", 1020, 0.9)],
    }
    conflicts = find_conflicts(candidates)
    assert [row["seq"] for row in conflicts] == [3]
    assert conflicts[0]["ticks"] == {"a": [1010], "b": [1015]}


def test_unsyncable_roll_is_infeasible():
    strokes = [Stroke(1, 0.0), Stroke(2, 1.0)]
    try:
        solve(strokes, {1: [cand(1, 1, "a", 1000, 0.9)], 2: []})
    except Infeasible as exc:
        assert "no readable candidate" in exc.detail
    else:
        raise AssertionError("missing candidates must not be guessed")


def test_repeated_stroke_time_is_infeasible():
    strokes = [Stroke(1, 0.0), Stroke(2, 0.0)]
    try:
        solve(strokes, {1: [cand(1, 1, "a", 1000, 0.9)], 2: [cand(2, 2, "a", 1001, 0.9)]})
    except Infeasible as exc:
        assert "share or reverse" in exc.detail
    else:
        raise AssertionError("two strokes at one time have no valid gap")
