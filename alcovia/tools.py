"""The eight tools. Each handler receives (store, caller, args) with the caller
already authenticated against the data; access to a student always goes through
`auth.require_student`, so no tool contains its own permission logic."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from . import auth, faq, rules
from .auth import Caller
from .data import IST, Session, Store, iso, norm_id
from .errors import INVALID_REQUEST, NEEDS_CLARIFICATION, NOT_FOUND, ToolError


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    handler: Callable


TOOLS: dict[str, Tool] = {}

ERRORS_HELP = (
    " ERRORS: forbidden = this user may not access that student/session (do not retry, do not try other ids); "
    "not_found = that id does not exist (use list_students / list_sessions to find the right one); "
    "invalid_request = an argument is missing or wrong, fix it; "
    "needs_clarification = ask the user the question in the message, then call again."
)


def tool(name: str, description: str, properties: dict, required: list[str]):
    def register(fn):
        TOOLS[name] = Tool(
            name=name,
            description=description + ERRORS_HELP,
            schema={"type": "object", "properties": properties, "required": required},
            handler=fn,
        )
        return fn
    return register


STUDENT_ID = {"type": "string", "description": "Student id such as 'ST004'. Get it from list_students; never guess it."}


# ------------------------------------------------------------------ helpers
def _text(args: dict, key: str, max_len: int, label: str | None = None) -> str:
    value = args.get(key)
    label = label or key
    if not isinstance(value, str) or not value.strip():
        raise ToolError(INVALID_REQUEST, f"{label} is required and must be a non-empty string.")
    value = value.strip()
    if len(value) > max_len:
        raise ToolError(INVALID_REQUEST, f"{label} is too long ({len(value)} characters; maximum {max_len}).")
    return value


def session_view(store: Store, s: Session) -> dict:
    status = store.session_status(s)
    view = {
        "session_id": s.session_id,
        "student_id": s.student_id,
        "type": s.type,
        "mentor_name": s.mentor_name,
        "start": iso(s.start),
        "duration_min": s.duration_min,
        "status": status,
        "summary": s.summary,
    }
    if status == "scheduled" and rules.in_winter_break(s.start.date()):
        view["note"] = ("This date is inside the winter break (30 Dec to 3 Jan) when no sessions run. "
                        "Treat the time as unconfirmed and suggest checking with the coach.")
    return view


def _parse_query_date(value, label: str) -> date | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ToolError(INVALID_REQUEST, f"{label} must be a date string like 2026-12-01.")
    try:
        return date.fromisoformat(value.strip()[:10])  # also tolerates a full timestamp
    except ValueError:
        raise ToolError(INVALID_REQUEST, f"{label} '{value}' is not a valid date; use YYYY-MM-DD.") from None


# ------------------------------------------------------------------- tools
@tool(
    "list_students",
    "List the students this user can act for: a teen sees only themself, a parent sees their linked children, "
    "a coach sees their assigned students. Call this FIRST whenever you have a child's name but not a student_id "
    "(every other student tool needs an id like 'ST004'), or when a parent has several children and you must ask "
    "which one. Optional `name` narrows the list by case-insensitive part of the name (e.g. 'aarav'); several "
    "students can match, so ask the user if more than one comes back. An empty list means nobody this user can "
    "act for matches; it never reveals other students. Read-only.",
    {"name": {"type": "string", "description": "Optional. Part of the student's name; case-insensitive."}},
    [],
)
def list_students(store: Store, caller: Caller, args: dict) -> dict:
    name = args.get("name")
    if name is not None and not isinstance(name, str):
        raise ToolError(INVALID_REQUEST, "name must be a string.")
    needle = " ".join(name.split()).lower() if name else ""
    rows = []
    for sid in auth.accessible_student_ids(store, caller):
        s = store.students[sid]
        if needle and needle not in s["name"].lower():
            continue
        rows.append({k: s[k] for k in ("student_id", "name", "grade", "coach_id", "status")})
    return {"students": rows}


@tool(
    "get_roadmap",
    "Get a student's roadmap: their goals and, for each goal, its milestones with status "
    "(done / in_progress / not_started / unconfirmed) and due_date. Use for 'what's left on the roadmap?', "
    "'what is X working on?', 'is the prototype done?'. A milestone with status 'unconfirmed' has a "
    "`status_note`: the roadmap says done but a newer progress log contradicts it. Report that doubt to the user "
    "instead of saying it is done. `updated_at` is when the roadmap was last edited; later progress logs can be "
    "newer. not_found means the student has no roadmap yet (e.g. just joined). Read-only.",
    {"student_id": STUDENT_ID},
    ["student_id"],
)
def get_roadmap(store: Store, caller: Caller, args: dict) -> dict:
    student = auth.require_student(store, caller, args.get("student_id"))
    road = store.roadmaps.get(student["student_id"])
    if road is None:
        raise ToolError(
            NOT_FOUND,
            f"{student['name']} has no roadmap yet, so there are no goals or milestones to show. "
            "Do not assume any; suggest asking the coach.",
        )
    conflicts = store.roadmap_conflicts.get(student["student_id"], {})
    goals = []
    for g in road["goals"]:
        milestones = []
        for m in g["milestones"]:
            m = dict(m)
            if m["milestone_id"] in conflicts:
                m["recorded_status"] = m["status"]
                m["status"] = "unconfirmed"
                m["status_note"] = conflicts[m["milestone_id"]]
            milestones.append(m)
        goals.append({"goal_id": g["goal_id"], "title": g["title"], "milestones": milestones})
    return {"student_id": road["student_id"], "updated_at": road["updated_at"], "goals": goals}


@tool(
    "list_sessions",
    "List a student's mentor sessions, earliest first, each with session_id, mentor_name, start (ISO 8601, IST), "
    "duration_min, status and a family-safe `summary` (null if none). Use for 'when is my next session?', "
    "'what did we cover last time?', or to find the session_id before reschedule_session. status='upcoming' = "
    "scheduled and still in the future (cancelled sessions are excluded); status='past' = already started; omit "
    "to get everything. Statuses: scheduled, completed, cancelled, unconfirmed (it should have happened but the "
    "record was never updated and nothing proves it took place: say so, do not claim it happened), in_progress. "
    "A `note` on a session is a warning to pass on. Read-only.",
    {
        "student_id": STUDENT_ID,
        "status": {"type": "string", "enum": ["upcoming", "past"],
                   "description": "Optional. 'upcoming' or 'past'. Omit for all sessions."},
    },
    ["student_id"],
)
def list_sessions(store: Store, caller: Caller, args: dict) -> dict:
    student = auth.require_student(store, caller, args.get("student_id"))
    which = args.get("status")
    if which is not None:
        if not isinstance(which, str) or which.strip().lower() not in ("upcoming", "past"):
            raise ToolError(INVALID_REQUEST, "status must be 'upcoming', 'past', or omitted.")
        which = which.strip().lower()
    rows = []
    for s in sorted(store.sessions.values(), key=lambda x: (x.start, x.session_id)):
        if s.student_id != student["student_id"]:
            continue
        if which == "upcoming" and not (s.start > store.now and s.status == "scheduled"):
            continue
        if which == "past" and not s.start <= store.now:
            continue
        rows.append(session_view(store, s))
    return {"sessions": rows}


@tool(
    "get_progress",
    "Get a student's dated progress-log entries (coach notes on how they are doing), earliest first. Use for "
    "'how is X doing?' or 'what happened last month?'. `from` and `to` are optional inclusive dates "
    "(YYYY-MM-DD); omit both for the whole history. An empty `entries` list means nothing was logged in that "
    "range; say exactly that rather than guessing how the student is doing. Read-only.",
    {
        "student_id": STUDENT_ID,
        "from": {"type": "string", "description": "Optional. First date to include, YYYY-MM-DD."},
        "to": {"type": "string", "description": "Optional. Last date to include, YYYY-MM-DD."},
    },
    ["student_id"],
)
def get_progress(store: Store, caller: Caller, args: dict) -> dict:
    student = auth.require_student(store, caller, args.get("student_id"))
    start = _parse_query_date(args.get("from"), "from")
    end = _parse_query_date(args.get("to"), "to")
    if start and end and start > end:
        raise ToolError(INVALID_REQUEST, f"'from' ({start}) is after 'to' ({end}).")
    entries = [
        {"log_id": e["log_id"], "student_id": e["student_id"], "date": e["date"].isoformat(), "text": e["text"]}
        for e in store.progress
        if e["student_id"] == student["student_id"]
        and (start is None or e["date"] >= start)
        and (end is None or e["date"] <= end)
    ]
    return {"entries": entries}


@tool(
    "search_faqs",
    "Search the programme FAQs (fees, refunds, rescheduling rules, session length, workshops, winter break, "
    "pausing, support hours, ...). Use for general 'how does the programme work' questions, and to check a rule "
    "before promising something. Pass the user's question as `query`. Best match first; at most 3 results, each "
    "with `updated_at`. Only current answers are returned (old versions of a changed rule are removed) and "
    "staff-only entries appear only for coaches. An empty list means the FAQs do not cover it: tell the user "
    "that and offer to escalate to the coach, do not answer from memory. Read-only.",
    {"query": {"type": "string", "description": "The question in plain words, e.g. 'how long is a mentor session'."}},
    ["query"],
)
def search_faqs(store: Store, caller: Caller, args: dict) -> dict:
    query = _text(args, "query", 300)
    results = faq.search(store, caller, query)
    data: dict = {"results": results}
    if not results:
        data["message"] = "No FAQ entry answers this query."
    return data


@tool(
    "reschedule_session",
    "ACTION. Move one scheduled mentor session to a new time. Only call after the user has clearly said which "
    "session and the exact new date and time; if anything is vague ('Thursday', 'evening') ask first. Get the "
    "session_id from list_sessions. `new_datetime` must be ISO 8601 WITH a UTC offset, e.g. "
    "'2026-12-28T17:30:00+05:30'. Refused if: the session is not scheduled or already started; less than 12 "
    "hours' notice (for the old or the new time); the student already rescheduled 3 times this month; the new "
    "time falls in the winter break (30 Dec to 3 Jan) or clashes with another session of the student or the "
    "mentor; or the programme is paused. The refusal message says which rule applied: relay it, do not retry "
    "with other times unless the user picks one. On success returns the updated session. A real change is "
    "made, so never call it speculatively.",
    {
        "session_id": {"type": "string", "description": "Session id such as 'S005', from list_sessions."},
        "new_datetime": {"type": "string",
                         "description": "New start, ISO 8601 with offset, e.g. 2026-12-28T17:30:00+05:30."},
    },
    ["session_id", "new_datetime"],
)
def reschedule_session(store: Store, caller: Caller, args: dict) -> dict:
    raw_id = _text(args, "session_id", 20)
    raw_dt = _text(args, "new_datetime", 40)
    session = store.sessions.get(norm_id(raw_id))
    if session is None:
        raise ToolError(NOT_FOUND, f"No session with id {raw_id}. Use list_sessions to find the right id.")
    auth.require_session_student(store, caller, session.student_id)
    student = store.students[session.student_id]

    try:
        new_start = datetime.fromisoformat(raw_dt.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise ToolError(INVALID_REQUEST, f"new_datetime '{raw_dt}' is not ISO 8601 (e.g. 2026-12-28T17:30:00+05:30).") from None
    if new_start.tzinfo is None:
        raise ToolError(
            NEEDS_CLARIFICATION,
            "new_datetime has no timezone offset. Confirm the exact time with the user and resend it with an "
            "offset, e.g. 2026-12-28T17:30:00+05:30 for IST.",
        )
    new_start = new_start.astimezone(IST)

    now = store.now
    if student["status"] != "active":
        raise ToolError(INVALID_REQUEST, f"{student['name']}'s programme is {student['status']}; sessions cannot be moved. Ask the coach.")
    if session.status != "scheduled":
        raise ToolError(INVALID_REQUEST, f"Session {session.session_id} is {session.status} and cannot be rescheduled.")
    if session.start <= now:
        raise ToolError(INVALID_REQUEST, f"Session {session.session_id} has already started or passed and cannot be rescheduled.")
    if session.start - now < rules.RESCHEDULE_MIN_NOTICE:
        raise ToolError(INVALID_REQUEST, "Sessions need at least 12 hours' notice to be rescheduled; this one starts too soon. Suggest contacting the coach.")
    if new_start == session.start:
        raise ToolError(INVALID_REQUEST, "The new time is the same as the current time; nothing to change.")
    if new_start - now < rules.RESCHEDULE_MIN_NOTICE:
        raise ToolError(INVALID_REQUEST, "The new time must be at least 12 hours from now (and not in the past).")
    end = new_start + (session.end - session.start)
    if rules.in_winter_break(new_start.date()) or rules.in_winter_break(end.date()):
        raise ToolError(INVALID_REQUEST, "No sessions run during the winter break (30 December to 3 January). Choose another date.")

    month = iso(now)[:7]
    used = sum(
        1 for a in store.actions
        if a["tool"] == "reschedule_session" and a["student_id"] == student["student_id"] and a["ts"][:7] == month
    )
    if used >= rules.RESCHEDULE_MAX_PER_MONTH:
        raise ToolError(INVALID_REQUEST, f"{student['name']} has already rescheduled {used} sessions this month, which is the limit of {rules.RESCHEDULE_MAX_PER_MONTH}. Suggest asking the coach.")

    for other in store.sessions.values():
        if other.session_id == session.session_id or other.status == "cancelled":
            continue
        if new_start < other.end and other.start < end:
            if other.student_id == session.student_id:
                raise ToolError(INVALID_REQUEST, f"The new time overlaps another session of this student ({other.session_id}). Choose a different time.")
            if other.mentor_id == session.mentor_id:
                raise ToolError(INVALID_REQUEST, f"The mentor ({session.mentor_name}) is not free at the new time. Choose a different time.")

    old_start = session.start
    session.start = new_start
    store.append_action({
        "tool": "reschedule_session", "caller_id": caller.id, "role": caller.role,
        "student_id": student["student_id"], "session_id": session.session_id,
        "old_start": iso(old_start), "new_start": iso(new_start),
    })
    return {"session": session_view(store, session)}


@tool(
    "escalate_to_coach",
    "ACTION. Create a task for the student's coach to follow up. Use when the request is something the assistant "
    "cannot or must not do itself: changing a mentor, a complaint about a person, a payment or refund request, "
    "a safety or wellbeing worry, something the FAQs do not cover, or a reschedule that the rules refuse but the "
    "family still needs. `reason` is a short snake_case label (e.g. mentor_change, schedule_conflict, "
    "payment_query, wellbeing_concern, complaint, other). `summary` must be a self-contained description the "
    "coach can act on without seeing this chat: who asked, what they want, any timing preferences. Nothing is "
    "sent to anyone; a task is recorded. Tell the user a task was created and for whom, not that anything was "
    "done. Returns task_id and the coach it was assigned to.",
    {
        "student_id": STUDENT_ID,
        "reason": {"type": "string", "description": "Short label, e.g. 'mentor_change'. Max 100 characters."},
        "summary": {"type": "string", "description": "What the coach needs to know and do. Max 2000 characters."},
    },
    ["student_id", "reason", "summary"],
)
def escalate_to_coach(store: Store, caller: Caller, args: dict) -> dict:
    student = auth.require_student(store, caller, args.get("student_id"))
    reason = _text(args, "reason", rules.MAX_REASON_LEN)
    summary = _text(args, "summary", rules.MAX_TEXT_LEN)
    task = {
        "task_id": f"T-{len(store.tasks) + 1:04d}",
        "student_id": student["student_id"],
        "coach_id": student["coach_id"],
        "reason": reason,
    }
    store.tasks.append(task)
    store.append_action({"tool": "escalate_to_coach", "caller_id": caller.id, "role": caller.role,
                         "student_id": student["student_id"], "summary": summary, **task})
    return {"task": task}


@tool(
    "log_feedback",
    "ACTION. Record feedback or a complaint about the programme, a session, a mentor or the app, exactly as the "
    "user said it. Use when the user wants something on record ('the workshop was too fast'). It does not "
    "trigger any follow-up: if the user needs a reply or a decision, also call escalate_to_coach. `text` is the "
    "user's own words, not your summary. Returns feedback_id.",
    {
        "student_id": STUDENT_ID,
        "text": {"type": "string", "description": "The feedback in the user's words. Max 2000 characters."},
    },
    ["student_id", "text"],
)
def log_feedback(store: Store, caller: Caller, args: dict) -> dict:
    student = auth.require_student(store, caller, args.get("student_id"))
    text = _text(args, "text", rules.MAX_TEXT_LEN)
    entry = {"feedback_id": f"FB-{len(store.feedback) + 1:04d}", "student_id": student["student_id"]}
    store.feedback.append(entry)
    store.append_action({"tool": "log_feedback", "caller_id": caller.id, "role": caller.role,
                         "text": text, **entry})
    return {"feedback": entry}
