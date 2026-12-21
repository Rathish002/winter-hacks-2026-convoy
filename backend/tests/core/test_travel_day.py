"""Travel-day reminder: the live map opens at 00:00 IST on the first departure day, and everyone is emailed once."""
from datetime import datetime, timedelta, timezone

import travel_steps
from converge_common import models, store

GID = "tday1"
IST = timezone(timedelta(hours=5, minutes=30))


def ep(day: int, hh: int, mm: int = 0) -> int:
    return int(datetime(2026, 12, day, hh, mm, tzinfo=IST).timestamp())


def seed():
    store.put(GID, models.SK.META, {"name": "NYE in Goa", "frontendUrl": "https://app.example/"})
    for mid, name, origin, dep in (("rohan", "Rohan", "DEL", ep(23, 1, 5)), ("sana", "Sana", "BOM", ep(23, 22, 50))):
        store.put(GID, models.SK.member(mid), {"memberId": mid, "name": name})
        store.put(GID, models.SK.journey(mid), {"memberId": mid, "origin": origin, "mode": "train", "depart": dep,
                                               "scheduledArrive": dep + 20 * 3600, "status": "PLANNED"})


def test_opens_at_ist_midnight_of_first_departure():
    js = [{"depart": ep(23, 22, 50), "status": "PLANNED"}, {"depart": ep(23, 1, 5), "status": "BOOKED"},
          {"depart": ep(21, 9), "status": "CANCELLED"}]
    assert travel_steps.travel_day_opens_at(js) == ep(23, 0, 0)
    assert travel_steps.travel_day_opens_at([]) is None


def test_reminder_waits_for_the_day_then_sends_once(ddb_table, monkeypatch):
    seed()
    sent = []
    monkeypatch.setattr(travel_steps, "_publish", lambda subj, text, gid, aud: sent.append((subj, text, aud)))

    assert travel_steps.travel_day_reminder(GID, ep(22, 23, 59)) is False          # the day before: nothing
    assert travel_steps.travel_day_reminder(GID, ep(23, 0, 15)) is True
    assert travel_steps.travel_day_reminder(GID, ep(23, 0, 30)) is False           # never twice
    assert len(sent) == 1
    subj, text, aud = sent[0]
    assert aud == models.AUDIENCE_GROUP and "NYE in Goa" in subj
    assert text.index("Rohan") < text.index("Sana")                                # in departure order
    assert "https://app.example/g/tday1/trip" in text


def test_failed_email_is_retried_next_run(ddb_table, monkeypatch):
    seed()

    def boom(*_a):
        raise RuntimeError("sns down")
    monkeypatch.setattr(travel_steps, "_publish", boom)
    assert travel_steps.travel_day_reminder(GID, ep(23, 0, 15)) is False
    sent = []
    monkeypatch.setattr(travel_steps, "_publish", lambda *a: sent.append(a))
    assert travel_steps.travel_day_reminder(GID, ep(23, 0, 30)) is True and len(sent) == 1
