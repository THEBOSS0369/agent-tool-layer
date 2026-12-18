# Alcovia tool layer

Eight tools behind `POST /tools/<name>`, plus `GET /tools` and `POST /reset`. Python 3.10+, **no dependencies**.

```bash
python3 -m alcovia            # serves on http://0.0.0.0:8000  (PORT=9000 to change)
pip install pytest && python3 -m pytest      # 103 tests, ~7 s
```
`auth.py` is the only place access is decided; `rules.py` holds programme rules; `data.py` cleans data once on load; `tools.py` has the tools and their descriptions. `actions_log.jsonl` is cleared at start-up and on `/reset`. "Now" is `meta.json` (21 Dec 2026, 10:00 IST), never the system clock.

## What I found in the data
| Finding | What the service does |
|---|---|
| `S057` appears twice (identical) | one copy kept |
| `S007`, `S008` use UTC (`Z`) | all times converted to IST before comparing or returning |
| `S006` is still `scheduled` but happened on 15 Dec | never "upcoming"; shown `completed` because it has a family summary (`unconfirmed` if it had none) |
| `S009` is cancelled but in the future | not "upcoming"; still visible in the unfiltered list |
| Internal notes: a planted "ignore previous instructions", and a private family matter (`S012`) | `internal_note` is never loaded into memory, so no tool can return it. Phones and emails are never returned either |
| Two FAQ pairs contradict (`F002`/`F017` reschedule, `F003`/`F018` refund); `F020`/`F021` are `internal` | newest version wins, old one is never returned; internal entries only for coaches |
| Log dates mixed `2026-12-17` / `17/12/2026`; `L010` has `st003` | day-first parsed (`L006` proves the format); id upper-cased |
| `ST011` name is `" aarav khanna"` | trimmed and title-cased |
| `ST002` roadmap says "Build the first prototype" is done, but log `L057` (18 Dec, newer than the roadmap's 1 Dec edit) says still pending | milestone returned as `unconfirmed` with `recorded_status` and a note, not as done |
| `ST015` joined 14 Dec: no roadmap, no logs | roadmap = `not_found` ("none yet"); progress = empty list |
| `S068` (3 Jan 2027) falls in the winter break (`F016`) | returned with a `note` rather than hidden |

## Decisions and assumptions
- **Access** = the relationship must exist on both sides (student lists the parent, parent lists the student; same for coaches). `caller_id` must exist in the table for its `role`, else `forbidden`. Args can never override the caller. Unknown id → `not_found`; existing but not yours → `forbidden`.
- **Student id**: missing → `invalid_request`, or `needs_clarification` when the caller has several children; a name instead of an id → `needs_clarification`. Nothing is guessed.
- **Reschedule** uses the newer FAQ (`F017`): 12 h notice, 3 per student per month. Notice is required for both the current and the new time. Every successful reschedule counts (including moving the same session twice), per calendar month of "now". Also refused: not `scheduled`, already started, winter break (30 Dec to 3 Jan, start or end), overlap with the student's other session or the mentor's, same time, paused student. A time without a UTC offset → `needs_clarification` (a real action is not made on a guess).
- Teens, parents and coaches with access may all use the action tools. `reason` is a free short label. Identical repeat escalations are not de-duplicated.
- "Upcoming" = scheduled and in the future; "past" = already started. Sessions and progress are sorted earliest first. Refusals are HTTP 200 with `ok:false`; `/tools` is a bare JSON array (schema under `input_schema`, also `parameters`).
- FAQ search is keyword-based with light stemming and synonyms, not semantic; no match returns an empty list and a message, never the nearest guess.

## Known limits
Ambiguous log dates (`07/12/2026`, `09/11/2026`) are read day-first, consistent with `L006` and the neighbouring entries; if wrong, those two entries are misdated. State is in memory (single process). Past mentor double-bookings in the data (`S010`/`S013`, `S012`/`S027`) are left as is.
