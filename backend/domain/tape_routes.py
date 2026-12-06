"""Read old paper tapes against the gauge installed when they were written."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import tape_reconstruction
from domain.contracts import (
    TapeCandidateInput,
    TapeEntryInput,
    TapePassInput,
    TapeRollInput,
)

router = APIRouter(tags=["旧纸带复原"])


@router.post("/towers/{code}/paper-tapes", status_code=201)
def open_roll(code: str, body: TapeRollInput, actor=Depends(allow("operator", "admin"))):
    if body.tower != code:
        raise DomainError(409, "Roll tower must match the path tower")
    with transaction() as conn:
        return tape_reconstruction.open_roll(conn, body, actor["username"])


@router.get("/paper-tapes/{code}")
def report(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return tape_reconstruction.report(conn, code)


@router.post("/paper-tapes/{code}/entries", status_code=201)
def entry(code: str, body: TapeEntryInput, _actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return tape_reconstruction.add_entry(conn, code, body)


@router.post("/paper-tapes/{code}/passes", status_code=201)
def register_pass(code: str, body: TapePassInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return tape_reconstruction.register_pass(conn, code, body, actor["username"])


@router.post("/paper-tapes/{code}/passes/{pass_ref}/sync")
def sync_pass(code: str, pass_ref: str, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return tape_reconstruction.sync_pass(conn, code, pass_ref, actor["username"])


@router.post("/paper-tapes/{code}/passes/{pass_ref}/entries/{seq}/candidates", status_code=201)
def candidate(code: str, pass_ref: str, seq: int, body: TapeCandidateInput,
              actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return tape_reconstruction.add_candidates(conn, code, pass_ref, seq, body, actor["username"])


@router.delete("/paper-tapes/{code}/passes/{pass_ref}/entries/{seq}/candidates")
def retract(code: str, pass_ref: str, seq: int, tick: float,
            actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return tape_reconstruction.void_candidate(conn, code, pass_ref, seq, tick, actor["username"])


@router.post("/paper-tapes/{code}/solve")
def solve(code: str, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return tape_reconstruction.solve(conn, code, actor["username"])


@router.post("/paper-tapes/{code}/reopen")
def reopen(code: str, _actor=Depends(allow("admin"))):
    with transaction() as conn:
        return tape_reconstruction.reopen(conn, code)
