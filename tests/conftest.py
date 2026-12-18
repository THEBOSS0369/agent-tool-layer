import json
from pathlib import Path

import pytest

from alcovia import app
from alcovia.data import Store

DATA = Path(__file__).resolve().parent.parent / "data"


def raw(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.fixture
def store(tmp_path):
    return Store(DATA, tmp_path / "actions_log.jsonl")


@pytest.fixture
def call(store):
    """call(tool, caller_id, role, **args) -> response body (dict with ok / data / error)."""
    def _call(tool, caller_id, role, **args):
        _, body = app.call_tool(store, tool, {"caller_id": caller_id, "role": role, "args": args})
        return body
    return _call


def log_lines(store):
    text = store.log_path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def code(body):
    assert body["ok"] is False, f"expected an error, got {body}"
    return body["error"]["code"]
