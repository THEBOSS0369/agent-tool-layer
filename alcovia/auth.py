"""Who may see or act on what. Every tool goes through this file; no tool
decides access on its own.

Rules (the same as the real app, see README):
  teen   -> only themselves (caller_id is their student id)
  parent -> students linked to them (student lists the parent AND parent lists the student)
  coach  -> students assigned to them (student names the coach AND coach lists the student)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .data import Store, norm_id
from .errors import FORBIDDEN, INVALID_REQUEST, NEEDS_CLARIFICATION, NOT_FOUND, ToolError

ROLES = ("teen", "parent", "coach")
_STUDENT_ID = re.compile(r"^ST\d{3}$")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str


def identify(store: Store, caller_id, role) -> Caller:
    """Check the claimed identity exists *in the table for its role*."""
    if not isinstance(role, str) or role.strip().lower() not in ROLES:
        raise ToolError(INVALID_REQUEST, f"role must be one of {', '.join(ROLES)}.")
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError(INVALID_REQUEST, "caller_id is required.")
    role = role.strip().lower()
    cid = norm_id(caller_id)
    table = {"teen": store.students, "parent": store.parents, "coach": store.coaches}[role]
    if cid not in table:
        raise ToolError(FORBIDDEN, "Caller is not a known user for that role.")
    return Caller(cid, role)


def can_access(store: Store, caller: Caller, student_id: str) -> bool:
    student = store.students.get(student_id)
    if student is None:
        return False
    if caller.role == "teen":
        return caller.id == student_id
    if caller.role == "parent":
        return caller.id in student["parent_ids"] and student_id in store.parents[caller.id]["student_ids"]
    return student["coach_id"] == caller.id and student_id in store.coaches[caller.id]["student_ids"]


def accessible_student_ids(store: Store, caller: Caller) -> list[str]:
    return sorted(sid for sid in store.students if can_access(store, caller, sid))


def require_student(store: Store, caller: Caller, student_id) -> dict:
    """Return the student record if the caller may act for them, else raise."""
    mine = accessible_student_ids(store, caller)
    if student_id is None or (isinstance(student_id, str) and not student_id.strip()):
        _missing(store, mine)
    if not isinstance(student_id, str):
        raise ToolError(INVALID_REQUEST, "student_id must be a string like 'ST001'.")
    sid = norm_id(student_id)
    if not _STUDENT_ID.match(sid):
        _not_an_id(store, mine, student_id)
    if sid not in store.students:
        raise ToolError(NOT_FOUND, f"No student with id {sid}. Use list_students to see valid ids.")
    if sid not in mine:
        raise ToolError(FORBIDDEN, f"This caller is not allowed to access student {sid}.")
    return store.students[sid]


def require_session_student(store: Store, caller: Caller, student_id: str) -> dict:
    """Same check for an id taken from a session row (already normalised)."""
    if not can_access(store, caller, student_id):
        raise ToolError(FORBIDDEN, "This caller is not allowed to act on that session.")
    return store.students[student_id]


def _choices(store: Store, mine: list[str]) -> str:
    return "; ".join(f"{sid} ({store.students[sid]['name']})" for sid in mine) or "none"


def _missing(store: Store, mine: list[str]):
    if len(mine) > 1:
        raise ToolError(
            NEEDS_CLARIFICATION,
            f"student_id is required and this caller has several students. Ask which one: {_choices(store, mine)}.",
        )
    raise ToolError(INVALID_REQUEST, f"student_id is required (e.g. {mine[0] if mine else 'ST001'}).")


def _not_an_id(store: Store, mine: list[str], given: str):
    raise ToolError(
        NEEDS_CLARIFICATION,
        f"'{given}' is not a student id (ids look like ST001). Pass the id; this caller's students: {_choices(store, mine)}.",
    )
