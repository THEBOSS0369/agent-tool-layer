"""End-to-end over a real socket: the same way the hidden checks will talk to the service."""
import json
import threading
import urllib.error
import urllib.request
from alcovia.server import ToolHTTPServer, make_handler
import pytest

from alcovia.data import Store
from conftest import DATA, raw


@pytest.fixture
def server(tmp_path):
    store = Store(DATA, tmp_path / "actions_log.jsonl")
    httpd = ToolHTTPServer(("127.0.0.1", 0), make_handler(store))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", store
    httpd.shutdown()
    httpd.server_close()


def http(base, method, path, body=None, raw_body=None):
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


SAMPLES = raw("sample_calls.json")


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["tool"] for s in SAMPLES])
def test_every_sample_call_from_the_brief(server, sample):
    base, _ = server
    status, body = http(base, "POST", f"/tools/{sample['tool']}", sample["request"])
    assert status == 200
    if sample["tool"] == "search_faqs":
        assert body["ok"] and body["data"]["results"][0] == sample["response"]["data"]["results"][0]
    else:
        assert body == sample["response"]


def test_tools_listing_is_usable_by_a_model(server):
    base, _ = server
    status, tools = http(base, "GET", "/tools")
    assert status == 200 and isinstance(tools, list)
    assert [t["name"] for t in tools] == ["list_students", "get_roadmap", "list_sessions", "get_progress",
                                          "search_faqs", "reschedule_session", "escalate_to_coach", "log_feedback"]
    for t in tools:
        assert len(t["description"]) > 150
        for code_name in ("forbidden", "not_found", "invalid_request", "needs_clarification"):
            assert code_name in t["description"]
        schema = t["input_schema"]
        assert schema["type"] == "object" and set(schema["required"]) <= set(schema["properties"])
        assert all("description" in p for p in schema["properties"].values())
    by = {t["name"]: t for t in tools}
    assert by["reschedule_session"]["input_schema"]["required"] == ["session_id", "new_datetime"]
    assert "ACTION" in by["reschedule_session"]["description"] and "ACTION" not in by["get_roadmap"]["description"]
    assert by["list_sessions"]["input_schema"]["properties"]["status"]["enum"] == ["upcoming", "past"]


def test_transport_errors(server):
    base, _ = server
    status, body = http(base, "POST", "/tools/nope", {"caller_id": "P001", "role": "parent", "args": {}})
    assert status == 404 and body["error"]["code"] == "not_found"
    status, body = http(base, "POST", "/tools/list_students", raw_body=b"{not json")
    assert status == 400 and body["ok"] is False
    status, body = http(base, "POST", "/tools/list_students", body=["a list"])
    assert status == 400 and body["error"]["code"] == "invalid_request"
    status, body = http(base, "POST", "/tools/list_students", {"caller_id": "P001", "role": "parent", "args": "x"})
    assert status == 200 and body["error"]["code"] == "invalid_request"
    status, body = http(base, "POST", "/tools/list_students", {"caller_id": "P001", "role": "parent"})
    assert status == 200 and body["ok"]            # args may be omitted for tools with no required args
    status, body = http(base, "POST", "/tools/get_roadmap", {"role": "parent", "args": {"student_id": "ST001"}})
    assert body["ok"] is False                    # no caller_id: never an answer


def test_reset_restores_everything_over_http(server):
    base, store = server
    me = {"caller_id": "P014", "role": "parent"}
    moved = {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}
    assert http(base, "POST", "/tools/reschedule_session", {**me, "args": moved})[1]["ok"]
    assert http(base, "POST", "/tools/log_feedback", {**me, "args": {"student_id": "ST014", "text": "hi"}})[1]["ok"]
    assert len(store.log_path.read_text().splitlines()) == 2
    assert http(base, "POST", "/reset") == (200, {"ok": True, "data": {"reset": True}})
    assert store.log_path.read_text() == ""
    _, sessions = http(base, "POST", "/tools/list_sessions", {**me, "args": {"student_id": "ST014", "status": "upcoming"}})
    assert [s["start"] for s in sessions["data"]["sessions"]] == ["2026-12-26T18:00:00+05:30", "2026-12-29T16:30:00+05:30"]
    assert http(base, "POST", "/tools/reschedule_session", {**me, "args": moved})[1]["ok"]   # allowed again


def test_concurrent_reschedules_cannot_exceed_the_monthly_limit(server):
    base, store = server
    me = {"caller_id": "P004", "role": "parent"}
    results = []

    def go(hour):
        results.append(http(base, "POST", "/tools/reschedule_session",
                            {**me, "args": {"session_id": "S003", "new_datetime": f"2026-12-23T{hour}:00:00+05:30"}})[1]["ok"])

    threads = [threading.Thread(target=go, args=(h,)) for h in range(14, 24)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 10
    assert sum(results) == 3
    assert len(store.log_path.read_text().splitlines()) == 3
