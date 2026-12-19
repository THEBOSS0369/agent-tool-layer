# Agent tool layer

An HTTP service with the eight tools, `GET /tools` and `POST /reset`. Python 3.10+, no dependencies.

```bash
python3 -m alcovia                      
# http://localhost:8000 (set PORT to change)

pip install pytest && python3 -m pytest
```

Access rules are in `auth.py`, programme rules in `rules.py`, data cleaning in `data.py`, and the tools and their descriptions in `tools.py`. "Now" comes from `meta.json`, never the system clock. `actions_log.jsonl` is cleared on start-up and on `/reset`.

## What I found in the data
- `S057` is listed twice. I keep one copy.
- `S007` and `S008` are in UTC. Everything is converted to IST before comparing or returning.
- `S006` is still marked "scheduled" but happened on 15 Dec. It is not shown as upcoming, and it shows as completed because it has a family summary.
- `S009` is cancelled but in the future. It is not upcoming, but it still appears in the full list.
- Some `internal_note` fields contain an instruction aimed at the model, and `S012` has a private family matter. I never load those notes, so no tool can return them. Phone numbers and emails are never returned either.
- Two FAQ pairs contradict each other (`F002`/`F017`, `F003`/`F018`). I only return the newer one. `F020` and `F021` are internal, so only coaches get them.
- Progress dates mix `2026-12-17` and `17/12/2026`, `L010` has a lowercase student id, and `ST011`'s name has stray spacing. All are normalised.
- `ST002`'s roadmap says "Build the first prototype" is done, but log `L057` (18 Dec) says it is still pending. I return it as `unconfirmed`, with the recorded status and a note.
- `ST015` is new, with no roadmap and no logs. The roadmap call returns `not_found` and progress returns an empty list.
- `S068` (3 Jan) falls inside the winter break. I return it with a note instead of hiding it.

## Decisions and assumptions
- A caller can see a student only if the link exists on both sides (the student lists the parent and the parent lists the student, same for coaches). The caller id must exist for the claimed role. Anything in `args` is ignored for identity.
- If `student_id` is missing, a parent with several children gets `needs_clarification`. A name instead of an id also gets `needs_clarification`. I don't guess.
- Rescheduling follows the newer FAQ (`F017`): 12 hours' notice and 3 reschedules per student per month. I apply the notice to both the old and the new time, and I count every successful reschedule. I also refuse the winter break, overlaps with the student's or mentor's other sessions, and paused students. A time without a UTC offset gets `needs_clarification` because this is a real action.
- Teens, parents and coaches with access can all use the action tools. Repeated identical escalations are not de-duplicated.
- Refusals return HTTP 200 with `ok: false`. `/tools` returns a plain JSON array.
- FAQ search is keyword-based. If nothing matches it returns an empty list, not a best guess.

## Known limits
- Ambiguous dates like `07/12/2026` are read day-first, because `L006` shows that is the format. If that's wrong, two entries are misdated.
- State is in memory in a single process.
- The data already contains mentor double-bookings, for example `S010`/`S013`. I left them alone.
