"""Loads the JSON files, cleans them once, and holds all mutable state.

Cleaning happens here (not in the tools) so every tool sees the same view:
ids upper-cased, names tidied, times normalised to IST, duplicates dropped.
`internal_note` and phone numbers are never loaded into the store at all, so no
tool can leak them.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30))

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def norm_id(value) -> str:
    return str(value).strip().upper()


def norm_name(value: str) -> str:
    name = " ".join(str(value).split())
    return name.title() if name == name.lower() else name


def parse_datetime(value: str) -> datetime:
    """ISO 8601 -> aware datetime in IST. A value with no offset is read as IST."""
    text = str(value).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def iso(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat()


def parse_log_date(value: str) -> Optional[date]:
    """'2026-12-17' or '17/12/2026' (day first, see README) -> date; else None."""
    text = str(value).strip()
    if _ISO_DATE.match(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    m = _DMY_DATE.match(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


@dataclass
class Session:
    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: datetime
    duration_min: int
    status: str
    summary: Optional[str]

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)


class Store:
    def __init__(self, data_dir: Path, log_path: Path):
        self.data_dir = Path(data_dir)
        self.log_path = Path(log_path)
        self.lock = threading.RLock()
        self.reset()

    # ------------------------------------------------------------------ load
    def _read(self, name: str):
        with open(self.data_dir / name, encoding="utf-8") as f:
            return json.load(f)

    def reset(self) -> None:
        with self.lock:
            self.issues: list[str] = []
            self.now = parse_datetime(self._read("meta.json")["now"])

            self.students = {}
            for s in self._read("students.json"):
                sid = norm_id(s["student_id"])
                self.students[sid] = {
                    "student_id": sid,
                    "name": norm_name(s["name"]),
                    "grade": s["grade"],
                    "coach_id": norm_id(s["coach_id"]),
                    "parent_ids": [norm_id(p) for p in s.get("parent_ids", [])],
                    "status": s["status"],
                }
                if s["name"] != self.students[sid]["name"]:
                    self.issues.append(f"{sid}: name {s['name']!r} tidied")

            self.parents = {
                norm_id(p["parent_id"]): {"student_ids": [norm_id(x) for x in p["student_ids"]]}
                for p in self._read("parents.json")
            }
            self.coaches = {
                norm_id(c["coach_id"]): {"student_ids": [norm_id(x) for x in c["student_ids"]]}
                for c in self._read("coaches.json")
            }

            self._load_sessions()
            self._load_roadmaps()
            self._load_progress()
            self.faqs = self._read("faqs.json")

            self.tasks: list[dict] = []
            self.feedback: list[dict] = []
            self.actions: list[dict] = []
            self.log_path.write_text("", encoding="utf-8")

    def _load_sessions(self) -> None:
        self.sessions: dict[str, Session] = {}
        for raw in self._read("sessions.json"):
            sid = norm_id(raw["session_id"])
            if sid in self.sessions:
                self.issues.append(f"{sid}: duplicate row ignored")
                continue
            summary = (raw.get("summary_for_family") or "").strip() or None
            self.sessions[sid] = Session(
                session_id=sid,
                student_id=norm_id(raw["student_id"]),
                mentor_id=norm_id(raw["mentor_id"]),
                mentor_name=raw["mentor_name"],
                type=raw["type"],
                start=parse_datetime(raw["start"]),
                duration_min=int(raw["duration_min"]),
                status=raw["status"],
                summary=summary,
            )

    def _load_roadmaps(self) -> None:
        self.roadmaps = {norm_id(r["student_id"]): copy.deepcopy(r) for r in self._read("roadmaps.json")}
        for sid, r in self.roadmaps.items():
            r["student_id"] = sid

    def _load_progress(self) -> None:
        self.progress: list[dict] = []
        for raw in self._read("progress_logs.json"):
            day = parse_log_date(raw["date"])
            if day is None:
                self.issues.append(f"{raw['log_id']}: unreadable date {raw['date']!r}, entry dropped")
                continue
            self.progress.append(
                {
                    "log_id": raw["log_id"],
                    "student_id": norm_id(raw["student_id"]),
                    "date": day,
                    "text": raw["text"],
                }
            )
        self.progress.sort(key=lambda e: (e["date"], e["log_id"]))
        self._find_roadmap_conflicts()

    def _find_roadmap_conflicts(self) -> None:
        """A progress log written after the roadmap's last update that says a
        milestone (quoted by title) is still pending contradicts a 'done' status."""
        self.roadmap_conflicts: dict[str, dict[str, str]] = {}
        negative = ("still pending", "not submitted", "not done", "not started", "not completed")
        for sid, road in self.roadmaps.items():
            updated = date.fromisoformat(road["updated_at"])
            for entry in self.progress:
                if entry["student_id"] != sid or entry["date"] <= updated:
                    continue
                text = entry["text"].lower()
                if not any(n in text for n in negative):
                    continue
                for goal in road["goals"]:
                    for ms in goal["milestones"]:
                        if ms["status"] == "done" and ms["title"].lower() in text:
                            self.roadmap_conflicts.setdefault(sid, {})[ms["milestone_id"]] = (
                                f"Conflict: the roadmap (last updated {road['updated_at']}) says 'done', but "
                                f"progress log {entry['log_id']} on {entry['date'].isoformat()} says it is still "
                                f"pending. Treat this milestone's status as unconfirmed."
                            )

    # ----------------------------------------------------------------- views
    def session_status(self, s: Session) -> str:
        """Recorded status, except a 'scheduled' session that has already ended.
        Those are stale sheet rows: 'completed' if the family summary proves it
        happened, otherwise 'unconfirmed' (we do not guess)."""
        if s.status == "scheduled" and s.start <= self.now:
            if s.end > self.now:
                return "in_progress"
            return "completed" if s.summary else "unconfirmed"
        return s.status

    def append_action(self, record: dict) -> None:
        record = {"ts": iso(self.now), **record}
        self.actions.append(record)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
