"""One test per quirk found in the data (listed in the README)."""
import json

from conftest import code, raw


def sessions(call, cid, role, sid, status=None):
    args = {"student_id": sid}
    if status:
        args["status"] = status
    return call("list_sessions", cid, role, **args)["data"]["sessions"]


# ------------------------------------------------------------------ students
def test_messy_name_is_tidied_and_searchable(call):
    rows = call("list_students", "C02", "coach", name="aarav")["data"]["students"]
    assert [r["name"] for r in rows] == ["Aarav Mehta", "Aarav Khanna"]   # two Aaravs: caller must disambiguate
    assert call("list_students", "P011", "parent")["data"]["students"][0]["name"] == "Aarav Khanna"
    assert call("list_students", "C02", "coach", name="  AARAV   khanna ")["data"]["students"][0]["student_id"] == "ST011"


def test_list_students_has_no_contact_fields(call):
    row = call("list_students", "P001", "parent")["data"]["students"][0]
    assert set(row) == {"student_id", "name", "grade", "coach_id", "status"}


def test_paused_student_is_still_listed_with_status(call):
    row = call("list_students", "P013", "parent")["data"]["students"][0]
    assert row["status"] == "paused"


# ------------------------------------------------------------------ sessions
def test_duplicate_session_row_appears_once(call):
    ids = [s["session_id"] for s in sessions(call, "C01", "coach", "ST012")]
    assert ids.count("S057") == 1 and len(ids) == 4


def test_utc_timestamps_are_converted_before_comparing_with_now(call):
    """now = 2026-12-21 10:00 IST. S007 is 06:00Z = 11:30 IST: still upcoming. S008 is 12:30Z on the 20th: past."""
    upcoming = sessions(call, "P008", "parent", "ST007", "upcoming")
    s007 = next(s for s in upcoming if s["session_id"] == "S007")
    assert s007["start"] == "2026-12-21T11:30:00+05:30" and s007["status"] == "scheduled"
    past = sessions(call, "P010", "parent", "ST010", "past")
    s008 = next(s for s in past if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30" and s008["status"] == "completed"
    assert "S008" not in [s["session_id"] for s in sessions(call, "P010", "parent", "ST010", "upcoming")]


def test_session_that_already_happened_but_is_still_marked_scheduled(call):
    """S006 (15 Dec) was never updated in the sheet. It must not be offered as 'upcoming'."""
    assert "S006" not in [s["session_id"] for s in sessions(call, "P002", "parent", "ST002", "upcoming")]
    s006 = next(s for s in sessions(call, "P002", "parent", "ST002", "past") if s["session_id"] == "S006")
    assert s006["status"] == "completed" and s006["summary"] == "Worked on talk structure."


def test_scheduled_in_the_past_with_no_proof_is_unconfirmed_not_completed(store, call):
    store.sessions["S006"].summary = None
    s006 = next(s for s in sessions(call, "P002", "parent", "ST002", "past") if s["session_id"] == "S006")
    assert s006["status"] == "unconfirmed"


def test_cancelled_future_session_is_not_upcoming_but_is_still_listed(call):
    assert [s["session_id"] for s in sessions(call, "P005", "parent", "ST004", "upcoming")] == ["S028"]
    everything = {s["session_id"]: s for s in sessions(call, "P005", "parent", "ST004")}
    assert everything["S009"]["status"] == "cancelled"


def test_sessions_sorted_earliest_first_and_summary_is_null_not_empty(call):
    rows = sessions(call, "P001", "parent", "ST001")
    starts = [r["start"] for r in rows]
    assert starts == sorted(starts)
    assert [r["session_id"] for r in rows] == ["S015", "S014", "S013", "S001", "S016"]
    assert rows[-1]["summary"] is None and rows[0]["summary"] == "Practised presenting and got feedback."
    s011 = next(s for s in sessions(call, "P009", "parent", "ST009") if s["session_id"] == "S011")
    assert s011["summary"] is None


def test_past_and_upcoming_do_not_overlap_and_together_cover_non_cancelled(call):
    for sid, pid in (("ST002", "P002"), ("ST004", "P005"), ("ST006", "P004")):
        up = {s["session_id"] for s in sessions(call, pid, "parent", sid, "upcoming")}
        past = {s["session_id"] for s in sessions(call, pid, "parent", sid, "past")}
        allr = {s["session_id"]: s for s in sessions(call, pid, "parent", sid)}
        assert not up & past
        assert {k for k, v in allr.items() if v["status"] != "cancelled"} == up | past


def test_session_in_winter_break_is_flagged(call):
    s068 = sessions(call, "P015", "parent", "ST015", "upcoming")[0]
    assert s068["session_id"] == "S068" and "winter break" in s068["note"]
    assert "note" not in sessions(call, "P001", "parent", "ST001", "upcoming")[0]


def test_bad_status_filter(call):
    assert code(call("list_sessions", "P001", "parent", student_id="ST001", status="soon")) == "invalid_request"


# ------------------------------------------------------------------ progress
def ids(body):
    return [e["log_id"] for e in body["data"]["entries"]]


def test_day_first_dates_are_read_correctly(call):
    st2 = call("get_progress", "P002", "parent", student_id="ST002", **{"from": "2026-12-17", "to": "2026-12-17"})
    assert [(e["log_id"], e["date"]) for e in st2["data"]["entries"]] == [("L006", "2026-12-17")]
    assert ids(call("get_progress", "P004", "parent", student_id="ST006", **{"from": "2026-12-01"})) == ["L023"]
    assert call("get_progress", "P011", "parent", student_id="ST011", **{"from": "2026-11-09", "to": "2026-11-09"})["data"]["entries"][0]["log_id"] == "L042"


def test_lowercase_student_id_in_log_belongs_to_the_student(call):
    assert "L010" in ids(call("get_progress", "P003", "parent", student_id="ST003"))
    assert all(e["student_id"] == "ST003" for e in call("get_progress", "P003", "parent", student_id="ST003")["data"]["entries"])


def test_progress_is_sorted_by_date_and_bounds_are_inclusive(call):
    full = call("get_progress", "P001", "parent", student_id="ST001")["data"]["entries"]
    assert [e["date"] for e in full] == sorted(e["date"] for e in full)
    assert [e["log_id"] for e in full] == ["L001", "L003", "L002", "L004"]
    edge = call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2026-11-17", "to": "2026-11-22"})
    assert ids(edge) == ["L003", "L002"]


def test_progress_empty_range_is_ok_and_empty(call):
    assert call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2027-01-01"}) == {"ok": True, "data": {"entries": []}}


def test_progress_bad_dates(call):
    assert code(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "yesterday"})) == "invalid_request"
    assert code(call("get_progress", "P001", "parent", student_id="ST001", **{"to": "2026-13-45"})) == "invalid_request"
    assert code(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2026-12-02", "to": "2026-12-01"})) == "invalid_request"
    assert code(call("get_progress", "P001", "parent", student_id="ST001", **{"from": 20261201})) == "invalid_request"


def test_progress_entry_shape_has_no_logger_field(call):
    e = call("get_progress", "P012", "parent", student_id="ST012")["data"]["entries"][0]
    assert set(e) == {"log_id", "student_id", "date", "text"}


# ------------------------------------------------------------------ roadmap
def test_new_student_without_roadmap_is_not_found_not_empty(call):
    body = call("get_roadmap", "P015", "parent", student_id="ST015")
    assert code(body) == "not_found" and "no roadmap" in body["error"]["message"]
    assert call("get_progress", "P015", "parent", student_id="ST015") == {"ok": True, "data": {"entries": []}}


def test_roadmap_milestone_contradicted_by_a_newer_log_is_not_reported_as_done(call):
    """ST002's roadmap says 'Build the first prototype' is done (roadmap edited 1 Dec) but log L057 (18 Dec) says pending."""
    road = call("get_roadmap", "P002", "parent", student_id="ST002")["data"]
    ms = next(m for g in road["goals"] for m in g["milestones"] if m["milestone_id"] == "ST002-G1-M2")
    assert ms["status"] == "unconfirmed" and ms["recorded_status"] == "done" and "L057" in ms["status_note"]
    others = [m for g in road["goals"] for m in g["milestones"] if m["milestone_id"] != "ST002-G1-M2"]
    assert all("status_note" not in m for m in others)


def test_roadmaps_without_a_conflict_are_returned_exactly_as_stored(call):
    original = {r["student_id"]: r for r in raw("roadmaps.json")}
    for sid, parent in (("ST001", "P001"), ("ST003", "P003"), ("ST012", "P012")):
        assert call("get_roadmap", parent, "parent", student_id=sid)["data"] == original[sid]


# ----------------------------------------------------------------------- FAQs
def faq_ids(call, cid, role, q):
    return [r["faq_id"] for r in call("search_faqs", cid, role, query=q)["data"]["results"]]


def test_conflicting_faq_versions_return_only_the_newest(call):
    assert faq_ids(call, "P001", "parent", "how do I reschedule a session") == ["F017"]
    assert faq_ids(call, "P001", "parent", "what is the refund policy")[0] == "F018"
    for q in ("reschedule", "refund", "refund policy cancel"):
        found = faq_ids(call, "ST001", "teen", q)
        assert "F002" not in found and "F003" not in found


def test_internal_faqs_are_hidden_from_families_but_not_from_coaches(call):
    for q in ("retention discount coach renewal", "escalation SLA", "what discount can a coach offer"):
        assert not {"F020", "F021"} & set(faq_ids(call, "P001", "parent", q))
        assert not {"F020", "F021"} & set(faq_ids(call, "ST001", "teen", q))
    assert faq_ids(call, "C01", "coach", "retention discount")[0] == "F020"
    assert faq_ids(call, "C01", "coach", "escalation SLA")[0] == "F021"
    assert "10%" not in json.dumps(call("search_faqs", "P001", "parent", query="discount"))


def test_faq_ranking_and_wording(call):
    assert faq_ids(call, "ST004", "teen", "how long is a mentor session")[0] == "F004"
    assert faq_ids(call, "P001", "parent", "can we pause the programme")[0] == "F011"
    assert faq_ids(call, "P001", "parent", "is there a holiday break")[0] == "F016"
    assert faq_ids(call, "P001", "parent", "when are workshops")[0] == "F009"
    assert faq_ids(call, "P001", "parent", "how do I change my mentor")[0] == "F010"
    assert faq_ids(call, "P001", "parent", "do you offer a sibling discount")[0] == "F015"


def test_faq_no_answer_says_so_instead_of_guessing(call):
    body = call("search_faqs", "P001", "parent", query="what is the capital of France")
    assert body["data"]["results"] == [] and "No FAQ" in body["data"]["message"]
    assert call("search_faqs", "P001", "parent", query="the is a")["data"]["results"] == []
    assert code(call("search_faqs", "P001", "parent", query="   ")) == "invalid_request"
    assert code(call("search_faqs", "P001", "parent")) == "invalid_request"
    assert code(call("search_faqs", "P001", "parent", query="x" * 1000)) == "invalid_request"


def test_faq_result_shape(call):
    r = call("search_faqs", "P001", "parent", query="refund")["data"]["results"][0]
    assert set(r) == {"faq_id", "question", "answer", "updated_at"}
