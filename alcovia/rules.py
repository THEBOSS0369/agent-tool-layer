"""Program rules, in one place.

Where the FAQ data contains two versions of a rule we use the newer one
(see README): F017 (2026-09-01) supersedes F002 (2025-08-10) for rescheduling.
"""
from datetime import timedelta

# F017: at least 12 hours' notice, up to 3 reschedules per student per month.
RESCHEDULE_MIN_NOTICE = timedelta(hours=12)
RESCHEDULE_MAX_PER_MONTH = 3

# F016: no sessions from 30 December to 3 January (inclusive, local dates, every year).
def in_winter_break(local_date) -> bool:
    return (local_date.month == 12 and local_date.day >= 30) or (
        local_date.month == 1 and local_date.day <= 3
    )

MAX_TEXT_LEN = 2000
MAX_REASON_LEN = 100
