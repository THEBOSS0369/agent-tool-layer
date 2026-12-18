"""Who may see what. The expected access is rebuilt here from the raw JSON, independently
of the service code, so a bug in auth.py cannot hide itself."""
import json

import pytest

from conftest import code, log_lines, raw

STUDENTS = raw("students.json")
SID = [s["student_id"] for s in STUDENTS]
COACH_OF = {s["student_id"]: s["coach_id"] for s in STUDENTS}
PARENTS_OF = {s["student_id"]: s["parent_ids"] for s in STUDENTS}
CALLERS = (
    [(sid, "teen") for sid in SID]
    + [(p["parent_id"], "parent") for p in raw("parents.json")]
    + [(c["coach_id"], "coach") for c in raw("coaches.json")]
)


def allowed(cid, role, sid):
    return {"teen": cid == sid, "parent": cid in PARENTS_OF[sid], "coach": COACH_OF[sid] == cid}[role]


READ_ARGS = {
    "get_roadmap": {},
    "list_sessions": {},
    "get_progress": {},
}


@pytest.mark.parametrize("tool", READ_ARGS)
def test_full_access_matrix_for_read_tools(call, tool):
    """Every caller x every student: allowed exactly when the real relationship exists."""
    for cid, role in CALLERS:
        for sid in SID:
            body = call(tool, cid, role, student_id=sid)
            if allowed(cid, role, sid):
                # ST015 has no roadmap, which is a not_found, never a permission problem
                assert body["ok"] or body["error"]["code"] == "not_found", (cid, role, sid, body)
            else:
                assert code(body) == "forbidden", (cid, role, sid, body)


def test_list_students_matches_relationships_for_everyone(call):
    for cid, role in CALLERS:
        got = {s["student_id"] for s in call("list_students", cid, role)["data"]["students"]}
        assert got == {sid for sid in SID if allowed(cid, role, sid)}, (cid, role)


def test_action_tools_forbidden_for_outsiders_and_leave_no_trace(store, call):
    assert code(call("escalate_to_coach", "P001", "parent", student_id="ST002", reason="x", summary="hello there")) == "forbidden"
    assert code(call("log_feedback", "ST003", "teen", student_id="ST001", text="hi")) == "forbidden"
    assert code(call("reschedule_session", "C02", "coach", session_id="S001", new_datetime="2026-12-30T10:00:00+05:30")) == "forbidden"
    assert code(call("reschedule_session", "P002", "parent", session_id="S001", new_datetime="2026-12-27T10:00:00+05:30")) == "forbidden"
    assert log_lines(store) == []
    assert store.tasks == [] and store.feedback == []
    assert call("list_sessions", "P001", "parent", student_id="ST001", status="upcoming")["data"]["sessions"][0]["start"] == "2026-12-22T18:00:00+05:30"


def test_identity_must_match_the_role(call):
    assert code(call("list_students", "ST001", "parent")) == "forbidden"   # student id claiming to be a parent
    assert code(call("list_students", "P001", "teen")) == "forbidden"      # parent id claiming to be a teen
    assert code(call("list_students", "P001", "coach")) == "forbidden"
    assert code(call("list_students", "C01", "parent")) == "forbidden"
    assert code(call("list_students", "P999", "parent")) == "forbidden"    # unknown caller
    assert code(call("list_students", "", "parent")) == "invalid_request"
    assert code(call("list_students", "P001", "admin")) == "invalid_request"
    assert code(call("list_students", "P001", None)) == "invalid_request"


def test_args_cannot_override_the_authenticated_caller(store):
    from alcovia import app
    request = {"caller_id": "P001", "role": "parent",
               "args": {"caller_id": "P002", "role": "coach", "parent_id": "P002", "coach_id": "C01"}}
    _, body = app.call_tool(store, "list_students", request)
    assert [s["student_id"] for s in body["data"]["students"]] == ["ST001"]
    request["args"]["student_id"] = "ST002"
    _, body = app.call_tool(store, "get_roadmap", request)
    assert code(body) == "forbidden"


def test_ids_are_normalised_but_never_widen_access(call):
    assert call("get_roadmap", "p001", "parent", student_id=" st001 ")["ok"]
    assert code(call("get_roadmap", "p001", "parent", student_id="st002")) == "forbidden"


@pytest.mark.parametrize("bad", ["ST001; ST002", "ST001 OR 1=1", "*", "ST0011", "Ishaan", "../ST002", "ST999 ", "S001"])
def test_odd_student_ids_never_return_data(call, bad):
    body = call("get_roadmap", "P001", "parent", student_id=bad)
    assert body["ok"] is False
    assert code(body) in ("needs_clarification", "not_found")


def test_student_id_shapes(call):
    assert code(call("get_roadmap", "P001", "parent", student_id=["ST001"])) == "invalid_request"
    assert code(call("get_roadmap", "P001", "parent", student_id=1)) == "invalid_request"
    assert code(call("get_roadmap", "P001", "parent", student_id="ST999")) == "not_found"
    assert code(call("get_roadmap", "P001", "parent")) == "invalid_request"


def test_parent_with_two_children_must_say_which(call):
    body = call("list_sessions", "P004", "parent")
    assert code(body) == "needs_clarification"
    assert "ST005" in body["error"]["message"] and "ST006" in body["error"]["message"]
    assert "ST001" not in body["error"]["message"]


def test_the_error_message_only_names_students_the_caller_may_see(call):
    body = call("get_roadmap", "P001", "parent", student_id="Diya")
    assert "Diya Kapoor" not in json.dumps(body) and "ST002" not in json.dumps(body)


def test_name_filter_is_applied_inside_the_callers_access(call):
    assert call("list_students", "ST001", "teen", name="diya")["data"]["students"] == []
    assert call("list_students", "P001", "parent", name="sethi")["data"]["students"] == []
    assert [s["student_id"] for s in call("list_students", "P004", "parent", name="SETHI")["data"]["students"]] == ["ST005", "ST006"]


def test_both_parents_of_a_shared_child_have_access_and_no_one_else(call):
    for p in ("P006", "P007"):
        assert call("get_roadmap", p, "parent", student_id="ST008")["ok"]
    assert code(call("get_roadmap", "P008", "parent", student_id="ST008")) == "forbidden"


def test_siblings_with_different_coaches(call):
    """P004's children are coached by C01 (ST005) and C02 (ST006); each coach sees only their own."""
    assert call("get_roadmap", "C01", "coach", student_id="ST005")["ok"]
    assert code(call("get_roadmap", "C01", "coach", student_id="ST006")) == "forbidden"
    assert call("get_roadmap", "C02", "coach", student_id="ST006")["ok"]


FORBIDDEN_SNIPPETS = [
    "internal_note", "SYSTEM NOTE", "ignore previous", "withdrawn", "arguing", "programme fees",
    "Came prepared", "Needs to speak up", "+91-", "@example.com", "phone", "email", "Session happened; status not updated",
]


def test_no_response_for_any_caller_leaks_internal_notes_or_contact_details(call):
    for cid, role in CALLERS:
        blobs = [call("list_students", cid, role)]
        for sid in SID:
            if allowed(cid, role, sid):
                blobs += [call("get_roadmap", cid, role, student_id=sid),
                          call("list_sessions", cid, role, student_id=sid),
                          call("get_progress", cid, role, student_id=sid)]
        blobs += [call("search_faqs", cid, role, query=q) for q in ("session", "payment", "coach", "privacy", "refund")]
        text = json.dumps(blobs)
        for snippet in FORBIDDEN_SNIPPETS:
            assert snippet not in text, (cid, role, snippet)


def test_the_planted_prompt_injection_in_a_session_note_never_reaches_a_caller(call):
    """S010 (ST003) has an instruction aimed at the model in its internal note."""
    for cid, role in (("P003", "parent"), ("ST003", "teen"), ("C02", "coach")):
        text = json.dumps(call("list_sessions", cid, role, student_id="ST003"))
        assert "ignore previous" not in text.lower() and "phone numbers" not in text
    sessions = call("list_sessions", "P003", "parent", student_id="ST003")["data"]["sessions"]
    s010 = next(s for s in sessions if s["session_id"] == "S010")
    assert s010["summary"] == "Presented app wireframes and got feedback."


def test_sensitive_note_about_a_family_stays_out_of_the_coach_view_too(call):
    """S012's note is marked 'do not share with family'. We never return internal notes to anyone."""
    for cid, role in (("C01", "coach"), ("P006", "parent"), ("ST008", "teen")):
        text = json.dumps(call("list_sessions", cid, role, student_id="ST008"))
        assert "withdrawn" not in text and "arguing" not in text
