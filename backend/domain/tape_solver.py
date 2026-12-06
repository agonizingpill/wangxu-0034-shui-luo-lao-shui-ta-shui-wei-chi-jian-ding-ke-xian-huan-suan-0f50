"""Reconstruct one physical paper-tape trace from ambiguous handwriting.

Each stroke on the tape is one observation: a time, a set of candidate
graduations and a confidence for every candidate.  Two readers transcribe the
same tape independently (offline), so one stroke may carry candidates from
more than one pass.

The reconstruction picks exactly one candidate per stroke and must respect the
physical rate limit of the reservoir: the level may change by at most ten
millimetres per minute between two consecutive strokes.  A per-stroke
"clearest character" choice can zig-zag faster than that limit; smoothing the
result would hide real short peaks.  Instead the chosen trace is the
maximum-confidence path through all strokes that never exceeds the rate limit,
so no value is filtered or averaged: any lower-confidence reading is only
dropped where the clearer one cannot be reached from its neighbours.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

MAX_RATE_MM_PER_MIN = 10.0
RATE_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Candidate:
    id: int
    seq: int
    pass_ref: str
    tick: float
    confidence: float
    mm: float


@dataclass(frozen=True)
class Stroke:
    seq: int
    minutes: float


@dataclass
class EntryChoice:
    candidate: Candidate
    abandoned: list[Candidate] = field(default_factory=list)
    gave_up_clearest: bool = False
    reason: str = "clearest"


@dataclass
class Transition:
    from_seq: int
    to_seq: int
    change_mm: float
    minutes: float

    @property
    def rate_mm_per_min(self) -> float:
        return abs(self.change_mm) / self.minutes


@dataclass
class Plan:
    choices: list[EntryChoice]
    transitions: list[Transition]
    total_confidence: float

    @property
    def level_by_seq(self):
        return {choice.candidate.seq: choice.candidate.mm for choice in self.choices}


class Infeasible(Exception):
    """No single level trace can be drawn through every stroke."""

    def __init__(self, detail: str, spans: list[list[int]] | None = None):
        super().__init__(detail)
        self.detail = detail
        self.spans = spans or []


def _best_key(state):
    return (round(state[0], 9), round(-state[1], 9))


def solve(strokes: Iterable[Stroke], candidates: dict[int, list[Candidate]]) -> Plan:
    """Return the highest-confidence rate-feasible path through every stroke.

    Ties are broken lexicographically: first the summed confidence, then the
    smallest peak rate, then the earliest candidate ids, so the same tape and
    the same passes always yield the same trace.
    """
    ordered = sorted(strokes, key=lambda stroke: stroke.minutes)
    for earlier, later in zip(ordered, ordered[1:]):
        if later.minutes <= earlier.minutes:
            raise Infeasible(
                f"Strokes {earlier.seq} and {later.seq} share or reverse their reading time"
            )
    if not ordered:
        raise Infeasible("The roll has no strokes to reconstruct")

    widths: list[list[Candidate]] = []
    for stroke in ordered:
        options = sorted(candidates.get(stroke.seq, []), key=lambda option: option.id)
        if not options:
            raise Infeasible(
                f"Stroke {stroke.seq} has no readable candidate from a synced pass",
                [[stroke.seq, stroke.seq]],
            )
        widths.append(options)

    # states[i][j]: (best summed confidence, smallest peak rate, predecessor j')
    states: list[list[tuple[float, float, int | None] | None]] = []
    for index, stroke in enumerate(ordered):
        options = widths[index]
        if index == 0:
            states.append([(option.confidence, 0.0, None) for option in options])
            continue
        gap = stroke.minutes - ordered[index - 1].minutes
        limit = MAX_RATE_MM_PER_MIN * gap + RATE_TOLERANCE
        row: list[tuple[float, float, int | None] | None] = []
        for option in options:
            best = None
            best_key = None
            for prior_index, prior in enumerate(widths[index - 1]):
                prior_state = states[index - 1][prior_index]
                if prior_state is None or abs(option.mm - prior.mm) > limit:
                    continue
                rate = abs(option.mm - prior.mm) / gap
                state = (prior_state[0] + option.confidence,
                         max(prior_state[1], rate), prior_index)
                key = _best_key(state)
                if best_key is None or key > best_key:
                    best, best_key = state, key
            row.append(best)
        if all(state is None for state in row):
            earlier = ordered[index - 1]
            raise Infeasible(
                f"Strokes {earlier.seq} and {stroke.seq} cannot be joined within "
                f"{MAX_RATE_MM_PER_MIN:g} mm/min",
                [[earlier.seq, stroke.seq]],
            )
        states.append(row)

    finals = [(index, state) for index, state in enumerate(states[-1]) if state is not None]
    if not finals:
        raise Infeasible("No rate-feasible trace spans the whole roll")
    cursor = max(finals, key=lambda item: _best_key(item[1]))[0]

    path: list[int] = []
    for index in range(len(ordered) - 1, -1, -1):
        path.append(cursor)
        cursor = states[index][cursor][2]
    path.reverse()

    choices: list[EntryChoice] = []
    for index, option_index in enumerate(path):
        options = widths[index]
        chosen = options[option_index]
        clearest = max(option.confidence for option in options)
        abandoned = [option for option in options if option.tick != chosen.tick]
        gave_up = chosen.confidence < clearest - 1e-12
        reason = "clearest"
        if gave_up:
            reason = _give_up_reason(index, widths, path, ordered)
        choices.append(EntryChoice(chosen, abandoned, gave_up, reason))

    transitions: list[Transition] = []
    for index in range(1, len(ordered)):
        current = choices[index].candidate
        prior = choices[index - 1].candidate
        gap = ordered[index].minutes - ordered[index - 1].minutes
        transitions.append(Transition(prior.seq, current.seq, current.mm - prior.mm, gap))

    return Plan(choices, transitions, sum(choice.candidate.confidence for choice in choices))


def _give_up_reason(index, widths, path, ordered) -> str:
    """Why the most confident character on this stroke was not used."""
    options = widths[index]
    chosen = options[path[index]]
    clearest = max(option.confidence for option in options)
    alternatives = [option for option in options
                    if option.confidence >= clearest - 1e-12 and option.mm != chosen.mm]
    if not alternatives:
        return "rate_limit"
    neighbours: list[tuple[float, float]] = []
    if index > 0:
        neighbours.append((ordered[index].minutes - ordered[index - 1].minutes,
                           widths[index - 1][path[index - 1]].mm))
    if index + 1 < len(ordered):
        neighbours.append((ordered[index + 1].minutes - ordered[index].minutes,
                           widths[index + 1][path[index + 1]].mm))
    for alternative in alternatives:
        blocked = any(
            abs(alternative.mm - mm) > MAX_RATE_MM_PER_MIN * gap + RATE_TOLERANCE
            for gap, mm in neighbours
        )
        if blocked:
            return "rate_limit_at_neighbour"
    # The clearest reading fits both neighbours, but keeping it would force a
    # less confident choice somewhere else in the chain.
    return "chain_balance"


def find_conflicts(candidates: dict[int, list[Candidate]]) -> list[dict]:
    """Find strokes where two synced passes propose no common graduation.

    A conflict is only raised when both readers actually transcribed the stroke
    and their candidate sets are disjoint: if one pass missed the stroke there
    is nothing to contradict.
    """
    conflicts: list[dict] = []
    for seq in sorted(candidates):
        by_pass: dict[str, set[float]] = {}
        for option in candidates[seq]:
            by_pass.setdefault(option.pass_ref, set()).add(option.tick)
        passes = sorted(by_pass)
        for first_index, first in enumerate(passes):
            for second in passes[first_index + 1:]:
                if by_pass[first].isdisjoint(by_pass[second]):
                    conflicts.append({
                        "seq": seq,
                        "passes": [first, second],
                        "ticks": {
                            first: sorted(by_pass[first]),
                            second: sorted(by_pass[second]),
                        },
                    })
    return conflicts
