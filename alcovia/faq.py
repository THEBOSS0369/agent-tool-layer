"""FAQ search: audience filtering, dropping superseded duplicates, keyword ranking."""
from __future__ import annotations

import re

from .auth import Caller
from .data import Store

_STOP = set(
    """a an the is are was were be been am do does did can could should would will i me my we our you your it its
    this that these those of for to in on at and or with there their what whats how when where who which why get
    have has about tell please any some if so as by from not no yes""".split()
)

# Words people use for what the FAQs call something else (applied after stemming).
_SYNONYMS = {
    "postpon": "reschedul", "move": "reschedul", "shift": "reschedul", "rebook": "reschedul",
    "program": "programm", "course": "programm",
    "fee": "payment", "pric": "payment", "cost": "payment", "pay": "payment", "paid": "payment", "tuition": "payment",
    "holiday": "winter", "vacation": "winter", "christma": "winter",
    "cert": "certificat", "teacher": "mentor", "instructor": "mentor",
    "miss": "miss", "absent": "miss",
}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return _SYNONYMS.get(word, word)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", text.lower().replace("'s", ""))
    return [_stem(w) for w in words if w not in _STOP]


def _norm_question(q: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", q.lower()))


def current_faqs(store: Store) -> list[dict]:
    """One entry per question: when the same question appears more than once the
    most recently updated wins and the older ones are dropped (they are stale)."""
    latest: dict[str, dict] = {}
    for faq in store.faqs:
        key = _norm_question(faq["question"])
        if key not in latest or faq["updated_at"] > latest[key]["updated_at"]:
            latest[key] = faq
    return list(latest.values())


def visible_to(caller: Caller, faq: dict) -> bool:
    audience = faq.get("audience", "all")
    return audience == "all" or (audience == "internal" and caller.role == "coach")


def search(store: Store, caller: Caller, query: str, limit: int = 3) -> list[dict]:
    q = set(tokens(query))
    scored = []
    for faq in current_faqs(store):
        if not visible_to(caller, faq):
            continue
        in_question = q & set(tokens(faq["question"]))
        in_answer = q & set(tokens(faq["answer"]))
        score = 3 * len(in_question) + len(in_answer)
        if in_question or len(in_answer) >= 2:
            scored.append((score, faq["updated_at"], faq))
    scored.sort(key=lambda t: t[1], reverse=True)  # newer first on ties...
    scored.sort(key=lambda t: -t[0])  # ...then best score first (stable)
    if not scored:
        return []
    cutoff = scored[0][0] * 0.6  # drop weak partial matches; keep only close runners-up
    return [
        {k: f[k] for k in ("faq_id", "question", "answer", "updated_at")}
        for score, _, f in scored[:limit]
        if score >= cutoff
    ]
