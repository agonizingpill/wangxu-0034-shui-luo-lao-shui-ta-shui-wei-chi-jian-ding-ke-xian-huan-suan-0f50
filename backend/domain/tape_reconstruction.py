"""Reconstruct a whole paper-tape roll, and withdraw a reconstruction safely.

A roll is pinned to the gauge and calibration that were physically installed
when the tape was written: the curve is taken from that exchange history and
re-verified against the rod reference before any level is produced.

Every statement on the tape is kept as written.  A late transcription pass
attaches its candidates to the original stroke (never a new stroke), and the
next solve recomputes the whole roll from the raw material, so whichever
neighbours the late reading ends up contradicting are re-solved together with
it instead of being patched in place.

If two synced offline passes disagree on one and the same stroke, or if no
single rate-feasible level trace spans the roll, the reconstruction is
withdrawn: derived level rows are closed out, the raw handwriting and
candidates are left untouched, and the roll waits for review.
"""
from __future__ import annotations

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import tape_solver
from domain.calibration_jobs import response
from domain.level_curve import convert as curve_convert
from domain.tower_inventory import gauge, tower

STATE_OPEN = "open"
STATE_RESOLVED = "resolved"
STATE_REVIEW = "review"


def _roll(conn, code):
    row = conn.execute("SELECT * FROM tape_rolls WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Paper-tape roll not found")
    return row


def _strokes(conn, code):
    return conn.execute(
        "SELECT id, seq, observed_at, handwriting FROM tape_entries WHERE roll=%s ORDER BY seq",
        (code,),
    ).fetchall()


def _passes(conn, code):
    return conn.execute(
        "SELECT pass_ref, transcriber, registered_at, synced_at FROM tape_passes "
        "WHERE roll=%s ORDER BY registered_at, pass_ref", (code,),
    ).fetchall()


def _candidate_rows(conn, code):
    return conn.execute(
        """
        SELECT c.id, c.entry_id, c.pass_ref, c.tick, c.confidence, e.seq, e.observed_at
        FROM tape_candidates c JOIN tape_entries e ON e.id=c.entry_id
        WHERE e.roll=%s AND c.voided_at IS NULL ORDER BY e.seq, c.id
        """, (code,),
    ).fetchall()


def _mutable(roll):
    if roll["status"] == STATE_REVIEW:
        raise DomainError(409, "This roll waits for review; reopen it before changing the tape")


def _mark_stale(conn, roll):
    """A late pass or corrected stroke invalidates every level drawn from the tape."""
    _mutable(roll)
    if roll["status"] == STATE_RESOLVED:
        conn.execute(
            "UPDATE tape_resolutions SET withdrawn_at=now() WHERE withdrawn_at IS NULL AND entry_id IN "
            "(SELECT id FROM tape_entries WHERE roll=%s)",
            (roll["code"],),
        )
        conn.execute(
            "UPDATE tape_rolls SET status=%s WHERE code=%s", (STATE_OPEN, roll["code"]),
        )


def _curve_for(conn, roll):
    if roll["gauge"] is None or roll["calibration_job"] is None:
        raise DomainError(409, "Pin the roll to the gauge installed when the tape was written")
    instrument = gauge(conn, roll["gauge"])
    if instrument["tower"] != roll["tower"]:
        raise DomainError(409, "The pinned gauge belongs to another tower")
    # The curve must be the calibration that was physically installed while
    # the tape was written, and it must still match its rod reference.
    return response(conn, roll["calibration_job"], roll["gauge"], verify_fresh=True)


def open_roll(conn, body, actor):
    tower(conn, body.tower, lock=True)
    instrument = gauge(conn, body.gauge)
    if instrument["tower"] != body.tower:
        raise DomainError(409, "Gauge does not belong to this tower")
    existing = conn.execute(
        "SELECT 1 FROM gauge_exchanges WHERE tower=%s AND gauge=%s AND calibration_job=%s",
        (body.tower, body.gauge, body.calibration_job),
    ).fetchone()
    if existing is None:
        raise DomainError(409, "Paper tape can only be read against an exchange that actually happened")
    return conn.execute(
        """
        INSERT INTO tape_rolls(code,tower,gauge,calibration_job,note)
        VALUES (%s,%s,%s,%s,%s) RETURNING *
        """, (body.code, body.tower, body.gauge, body.calibration_job, body.note),
    ).fetchone()


def add_entry(conn, code, body):
    roll = _roll(conn, code)
    _mutable(roll)
    if body.observed_at.tzinfo is None or body.observed_at.utcoffset() is None:
        raise DomainError(422, "Reading time must carry a timezone")
    _mark_stale(conn, roll)
    return conn.execute(
        """
        INSERT INTO tape_entries(roll,seq,observed_at,handwriting)
        VALUES (%s,%s,%s,%s) RETURNING *
        """, (code, body.seq, body.observed_at, body.handwriting),
    ).fetchone()


def register_pass(conn, code, body, actor):
    roll = _roll(conn, code)
    _mutable(roll)
    return conn.execute(
        """
        INSERT INTO tape_passes(roll,pass_ref,transcriber) VALUES (%s,%s,%s) RETURNING *
        """, (code, body.pass_ref, actor),
    ).fetchone()


def sync_pass(conn, code, pass_ref, actor):
    roll = _roll(conn, code)
    _mutable(roll)
    row = conn.execute(
        "SELECT * FROM tape_passes WHERE roll=%s AND pass_ref=%s", (code, pass_ref),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Transcription pass not registered for this roll")
    if row["transcriber"] != actor:
        raise DomainError(403, "Only the pass owner may sync this pass")
    if row["synced_at"] is not None:
        raise DomainError(409, "Transcription pass has already been synced")
    _mark_stale(conn, roll)
    conn.execute(
        "UPDATE tape_passes SET synced_at=now() WHERE roll=%s AND pass_ref=%s", (code, pass_ref),
    )
    return conn.execute(
        "SELECT roll,pass_ref,transcriber,synced_at FROM tape_passes WHERE roll=%s AND pass_ref=%s",
        (code, pass_ref),
    ).fetchone()


def add_candidates(conn, code, pass_ref, entry_seq, body, actor):
    roll = _roll(conn, code)
    _mutable(roll)
    pass_row = conn.execute(
        "SELECT * FROM tape_passes WHERE roll=%s AND pass_ref=%s", (code, pass_ref),
    ).fetchone()
    if pass_row is None:
        raise DomainError(404, "Transcription pass not registered for this roll")
    if pass_row["transcriber"] != actor:
        raise DomainError(403, "Only the pass owner transcribes its own candidates")
    entry = conn.execute(
        "SELECT * FROM tape_entries WHERE roll=%s AND seq=%s", (code, entry_seq),
    ).fetchone()
    if entry is None:
        raise DomainError(404, "Stroke not found on this roll")
    _mark_stale(conn, roll)
    return conn.execute(
        """
        INSERT INTO tape_candidates(entry_id,pass_ref,tick,confidence)
        VALUES (%s,%s,%s,%s) RETURNING *
        """, (entry["id"], pass_ref, body.tick, body.confidence),
    ).fetchone()


def void_candidate(conn, code, pass_ref, entry_seq, tick, actor):
    """Retract one candidate a reader realizes was misread; the record is kept."""
    roll = _roll(conn, code)
    _mutable(roll)
    pass_row = conn.execute(
        "SELECT * FROM tape_passes WHERE roll=%s AND pass_ref=%s", (code, pass_ref),
    ).fetchone()
    if pass_row is None:
        raise DomainError(404, "Transcription pass not registered for this roll")
    if pass_row["transcriber"] != actor:
        raise DomainError(403, "Only the pass owner may retract its candidates")
    entry = conn.execute(
        "SELECT * FROM tape_entries WHERE roll=%s AND seq=%s", (code, entry_seq),
    ).fetchone()
    if entry is None:
        raise DomainError(404, "Stroke not found on this roll")
    row = conn.execute(
        """
        UPDATE tape_candidates SET voided_at=now(), void_reason='retracted by reader'
        WHERE entry_id=%s AND pass_ref=%s AND tick=%s AND voided_at IS NULL
        RETURNING *
        """, (entry["id"], pass_ref, tick),
    ).fetchone()
    if row is None:
        raise DomainError(404, "No live candidate at that graduation for this stroke")
    _mark_stale(conn, roll)
    return row


def _load(conn, code):
    """Return strokes, stroke minutes, and candidates from synced passes only."""
    entries = _strokes(conn, code)
    synced = {row["pass_ref"] for row in _passes(conn, code) if row["synced_at"] is not None}
    if len(synced) < 2:
        raise DomainError(409, "Two independent offline transcription passes must be synced first")
    minutes = {
        entry["seq"]: entry["observed_at"].timestamp() / 60.0 for entry in entries
    }
    by_seq: dict[int, list[tape_solver.Candidate]] = {}
    for row in _candidate_rows(conn, code):
        if row["pass_ref"] not in synced:
            continue
        by_seq.setdefault(row["seq"], []).append(
            tape_solver.Candidate(
                id=row["id"], seq=row["seq"], pass_ref=row["pass_ref"],
                tick=float(row["tick"]), confidence=float(row["confidence"]), mm=0.0,
            )
        )
    return entries, minutes, by_seq


def _convert(model, by_seq):
    """Convert every candidate on the pinned curve; unreadable ticks are set aside."""
    converted: dict[int, list[tape_solver.Candidate]] = {}
    unreadable: list[dict] = []
    for seq, options in by_seq.items():
        usable = []
        for option in options:
            try:
                level = curve_convert(model, option.tick)
            except DomainError:
                unreadable.append({"seq": seq, "tick": option.tick, "pass_ref": option.pass_ref})
                continue
            usable.append(tape_solver.Candidate(
                id=option.id, seq=option.seq, pass_ref=option.pass_ref,
                tick=option.tick, confidence=option.confidence, mm=level,
            ))
        converted[seq] = usable
    return converted, unreadable


def solve(conn, code, actor):
    roll = _roll(conn, code)
    tower(conn, roll["tower"], lock=True)
    if roll["status"] == STATE_REVIEW:
        raise DomainError(409, "A withdrawn roll must be reviewed and reopened before another solve")
    if roll["status"] == STATE_RESOLVED:
        raise DomainError(409, "This roll is already solved; add a late pass to re-solve it")

    model = _curve_for(conn, roll)
    entries, minutes, pooled = _load(conn, code)
    if not entries:
        raise DomainError(409, "The roll has no strokes to reconstruct")
    converted, unreadable = _convert(model, pooled)
    # Only readings that lie on the pinned curve can contradict each other; a
    # graduation outside the checked marks is set aside, not treated as a
    # disagreement between readers.
    conflicts = tape_solver.find_conflicts(converted)
    if conflicts:
        return _withdraw(conn, roll, "conflict",
                         "The two offline passes contradict each other on the same stroke",
                         conflicts, actor)
    strokes = [tape_solver.Stroke(seq=entry["seq"], minutes=minutes[entry["seq"]]) for entry in entries]
    try:
        plan = tape_solver.solve(strokes, converted)
    except tape_solver.Infeasible as exc:
        return _withdraw(conn, roll, "infeasible", exc.detail, exc.spans, actor)
    return _commit(conn, roll, entries, plan, unreadable, actor)


def _commit(conn, roll, entries, plan, unreadable, actor):
    # `revision` is bumped on every solve, including withdrawn ones, so a
    # successful re-solve after a late reading is always revision > 1.
    revision = roll["revision"] + 1
    conn.execute(
        "UPDATE tape_resolutions SET withdrawn_at=now() WHERE withdrawn_at IS NULL AND entry_id IN "
        "(SELECT id FROM tape_entries WHERE roll=%s)",
        (roll["code"],),
    )
    by_seq = {entry["seq"]: entry for entry in entries}
    for choice in plan.choices:
        conn.execute(
            """
            INSERT INTO tape_resolutions(entry_id,candidate_id,level_mm,gauge,calibration_job,revision)
            VALUES (%s,%s,%s,%s,%s,%s)
            """, (by_seq[choice.candidate.seq]["id"], choice.candidate.id,
                  round(choice.candidate.mm, 3), roll["gauge"], roll["calibration_job"], revision),
        )
    report = {
        "revision": revision,
        "rate_limit_mm_per_min": tape_solver.MAX_RATE_MM_PER_MIN,
        "total_confidence": round(plan.total_confidence, 6),
        "strokes": [_choice_report(choice) for choice in plan.choices],
        "transitions": [_transition_report(link) for link in plan.transitions],
        "unreadable": unreadable,
    }
    if revision > 1:
        report["recomputed_after_late_reading"] = True
        report["previous_revision"] = revision - 1
    conn.execute(
        "UPDATE tape_rolls SET status=%s, revision=%s, report=%s, solved_at=now() WHERE code=%s",
        (STATE_RESOLVED, revision, Jsonb(report), roll["code"]),
    )
    return {
        "roll": roll["code"], "status": STATE_RESOLVED, "revision": revision,
        "report": report, "explanations": _explanations(plan, unreadable),
        "recorded_by": actor,
    }


def _withdraw(conn, roll, kind, detail, spans, actor):
    revision = roll["revision"] + 1
    # Withdraw every derived level, but never touch the raw strokes or the
    # candidates they were read from.
    conn.execute(
        "UPDATE tape_resolutions SET withdrawn_at=now() WHERE withdrawn_at IS NULL AND entry_id IN "
        "(SELECT id FROM tape_entries WHERE roll=%s)",
        (roll["code"],),
    )
    report = {"revision": revision, "withdrawn": kind, "detail": detail, "spans": spans}
    conn.execute(
        "UPDATE tape_rolls SET status=%s, revision=%s, report=%s, solved_at=now() WHERE code=%s",
        (STATE_REVIEW, revision, Jsonb(report), roll["code"]),
    )
    return {
        "roll": roll["code"], "status": STATE_REVIEW, "revision": revision,
        "report": report, "explanations": [], "recorded_by": actor,
        "detail": detail,
    }


def reopen(conn, code):
    """Let a reviewer correct or extend the raw tape after a withdrawal."""
    roll = _roll(conn, code)
    if roll["status"] != STATE_REVIEW:
        raise DomainError(409, "Only a withdrawn roll needs reopening before more tape work")
    conn.execute(
        "UPDATE tape_rolls SET status=%s, solved_at=NULL, report=NULL WHERE code=%s",
        (STATE_OPEN, code),
    )
    return _roll(conn, code)


def _choice_report(choice):
    return {
        "seq": choice.candidate.seq,
        "tick": choice.candidate.tick,
        "confidence": choice.candidate.confidence,
        "level_mm": round(choice.candidate.mm, 3),
        "pass_ref": choice.candidate.pass_ref,
        "gave_up_clearest": choice.gave_up_clearest,
        "reason": choice.reason,
        "abandoned": [
            {"tick": option.tick, "confidence": option.confidence, "pass_ref": option.pass_ref}
            for option in choice.abandoned
        ],
    }


def _transition_report(link):
    return {
        "from_seq": link.from_seq,
        "to_seq": link.to_seq,
        "change_mm": round(link.change_mm, 3),
        "minutes": round(link.minutes, 6),
        "rate_mm_per_min": round(link.rate_mm_per_min, 6),
    }


def _explanations(plan, unreadable):
    """Only strokes that gave up an alternative reading, and why."""
    text = []
    for choice in plan.choices:
        if not choice.gave_up_clearest:
            continue
        alternatives = "; ".join(
            f"{option.tick:g} ({option.confidence:g}, {option.pass_ref})"
            for option in choice.abandoned
        )
        text.append(
            f"Stroke {choice.candidate.seq}: read {choice.candidate.tick:g} "
            f"({choice.candidate.confidence:g}) giving up {alternatives} — {choice.reason}"
        )
    if unreadable:
        ticks = "; ".join(f"stroke {row['seq']}: {row['tick']:g} ({row['pass_ref']})"
                          for row in unreadable)
        text.append(f"Set aside as outside the pinned curve: {ticks}")
    return text


def report(conn, code):
    roll = _roll(conn, code)
    entries = _strokes(conn, code)
    resolutions = conn.execute(
        """
        SELECT r.id, e.seq, c.tick, c.confidence, c.pass_ref, r.level_mm, r.revision, r.computed_at
        FROM tape_resolutions r
        JOIN tape_entries e ON e.id=r.entry_id
        JOIN tape_candidates c ON c.id=r.candidate_id
        WHERE e.roll=%s AND r.withdrawn_at IS NULL
        ORDER BY e.seq
        """, (code,),
    ).fetchall()
    withdrawn = conn.execute(
        """
        SELECT r.id, e.seq, c.tick, c.confidence, c.pass_ref, r.level_mm, r.revision,
               r.computed_at, r.withdrawn_at
        FROM tape_resolutions r
        JOIN tape_entries e ON e.id=r.entry_id
        JOIN tape_candidates c ON c.id=r.candidate_id
        WHERE e.roll=%s AND r.withdrawn_at IS NOT NULL
        ORDER BY e.seq, r.withdrawn_at DESC
        """, (code,),
    ).fetchall()
    return {
        "roll": roll, "entries": entries, "passes": _passes(conn, code),
        "resolutions": resolutions, "withdrawn": withdrawn,
    }
