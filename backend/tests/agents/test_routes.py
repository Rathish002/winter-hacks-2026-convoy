"""Route card (agents/routes.py): what runs from a member's city to Goa in their dates, shown after the interview. MOCK options."""
from datetime import datetime, timedelta, timezone

import routes
from converge_common import models

IST = timezone(timedelta(hours=5, minutes=30))


def ist(day, hh, mm=0):
    return int(datetime(2026, 12, day, hh, mm, tzinfo=IST).timestamp())


def opt(oid, mode, depart, hours, price, overnight=False, origin="HYD", seats=5, point=None):
    o = {"optionId": oid, "origin": origin, "destination": "GOA", "mode": mode, "depart": depart,
         "arrive": depart + int(hours * 3600), "duration": int(hours * 3600), "price": price, "overnight": overnight,
         "seatsLeft": seats, "risk": {"mu": 2.0, "sigma": 0.8, "pCancel": 0.01}}
    if point:
        o["arrivalPoint"] = point
    return o


ROOM = {"arriveFromEpoch": ist(26, 0), "arriveToEpoch": ist(31, 23)}
SANA = {"memberId": "sana", "name": "Sana", "origin": "HYD", "budget": 5000,
        "hard": {"modes": ["flight"], "noOvernight": True, "earliestDepart": ist(27, 0)}}
OPTIONS = [
    opt("HYD-flight-27-0", "flight", ist(27, 6, 30), 1.5, 4300, point="Goa Dabolim airport (GOI)"),
    opt("HYD-flight-27-1", "flight", ist(27, 17, 0), 1.5, 5600),                      # over budget
    opt("HYD-flight-26-0", "flight", ist(26, 6, 30), 1.5, 3900),                      # before her earliest date
    opt("HYD-flight-28-0", "flight", ist(28, 9, 0), 1.5, 4700),
    opt("HYD-train-27-17603-SL", "train", ist(27, 18, 0), 15, 520, overnight=True),   # not her mode + overnight
    opt("HYD-train-27-17603-3A", "train", ist(27, 18, 0), 15, 1400, overnight=True, seats=0),   # sold out
    opt("DEL-flight-27-0", "flight", ist(27, 6, 0), 2.5, 6300, origin="DEL"),         # other city
]


def test_card_lists_real_options_per_mode_in_her_dates():
    text = routes.route_card(SANA, ROOM, OPTIONS)
    assert text.startswith("Here's what runs from Hyderabad to Goa in your dates:")
    assert "₹4,300 to Goa Dabolim airport (GOI)" in text and "06:30" in text
    assert "₹3,900" not in text and "₹6,300" not in text and "(3A)" not in text     # earlier date, other city, sold out
    assert "Train 17603 (SL)" in text and "not in your modes" in text and "overnight" in text
    assert "No buses from Hyderabad." in text
    assert "+1 more flights" in text                                                # 3 flights fit, 2 shown
    assert "realistic mock data" in text and len(text) <= models.CHAT_TEXT_MAX


def test_options_that_suit_her_come_first_and_warnings_are_exact():
    text = routes.route_card(SANA, ROOM, OPTIONS)
    flights = [l for l in text.splitlines() if l.startswith("✈️")]
    assert "₹4,300" in flights[0] and "⚠" not in flights[0]
    assert "⚠" not in flights[1] and "₹4,700" in flights[1]                       # ₹5,600 (over budget) is the "+1 more"


def test_over_budget_shows_exact_amount():
    rich = dict(SANA, budget=5000, hard={"modes": ["flight"], "noOvernight": True})
    text = routes.route_card(rich, ROOM, [OPTIONS[1]])
    assert "₹600 over budget" in text


def test_nothing_in_window_says_so():
    text = routes.route_card(SANA, {"arriveFromEpoch": ist(1, 0), "arriveToEpoch": ist(2, 0)}, OPTIONS)
    assert "Nothing I know of arrives in the trip window" in text


def test_post_route_card_skips_quietly_when_options_are_missing(monkeypatch):
    def boom():
        raise RuntimeError("no options seeded")
    monkeypatch.setattr(routes.store, "load_options", boom)
    assert routes.post_route_card("g1", SANA, ROOM) is False
