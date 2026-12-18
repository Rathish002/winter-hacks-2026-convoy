"""Shared fixtures for the v1.1 transit tests (forecast_arrival, reroute_options, score_alternative).

Scenario (MOCK, from shared/contracts): Rohan's Delhi->Goa overnight train from the "safest" plan in
fixtures/plans_ready.json departs 21 Dec 21:18 IST and is scheduled into Goa 23 Dec 01:06 IST. Dense fog sits at
Kota from 00:00 to 09:30 IST (like fogOverride in fixtures/fog_scenario.json); everywhere else is light (0.1).
"""
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "shared" / "contracts" / "fixtures"

IST = timezone(timedelta(hours=5, minutes=30))
MIN = 60


def ist(day, hh, mm=0):
    """Epoch for <day> Dec 2026 hh:mm IST."""
    return int(datetime(2026, 12, day, hh, mm, tzinfo=IST).timestamp())


# Points in the story (all MOCK):
NOW_JUST_LEFT = ist(21, 22, 0)      # train left Delhi ~40 min late; Kota (and its night fog) still ahead
NOW_NEAR_KOTA = ist(22, 1, 0)       # "3 h 10 min late near Kota": still before Kota
NOW_PAST_KOTA = ist(22, 7, 0)       # Kota is behind; next hub is Vadodara (BRC)


@pytest.fixture
def story_times():
    return {"just_left": NOW_JUST_LEFT, "near_kota": NOW_NEAR_KOTA, "past_kota": NOW_PAST_KOTA}


@pytest.fixture(scope="session")
def hubs_doc():
    return json.loads((REPO / "shared" / "contracts" / "hubs.json").read_text(encoding="utf-8"))


@pytest.fixture
def del_train_hubs(hubs_doc):
    return copy.deepcopy(hubs_doc["routes"]["DEL-train"])


@pytest.fixture
def fog_table(hubs_doc):
    return copy.deepcopy(hubs_doc["fogDelayTable"])


@pytest.fixture
def taxi_cfg(hubs_doc):
    return copy.deepcopy(hubs_doc["taxi"])


@pytest.fixture
def rohan_leg():
    """Rohan's booked Option in the safest plan of fixtures/plans_ready.json."""
    ps = json.loads((FIXTURES / "plans_ready.json").read_text(encoding="utf-8"))["planSet"]
    safest = next(p for p in ps["plans"] if p["label"] == "safest")
    return copy.deepcopy(safest["legs"]["rohan"])


@pytest.fixture
def rohan_journey(rohan_leg):
    """Journey-like dict (CONTRACTS.md Journey) for the train above, plus the leg's risk for Monte Carlo."""
    return {"memberId": "rohan", "origin": rohan_leg["origin"], "mode": rohan_leg["mode"],
            "optionId": rohan_leg["optionId"], "depart": rohan_leg["depart"],
            "scheduledArrive": rohan_leg["arrive"], "price": rohan_leg["price"], "risk": rohan_leg["risk"]}


@pytest.fixture
def rohan_member(group_fixture):
    """Rohan from fixtures/group.json: budget 3000, modes [train], relaxable [modes+flight, budget+15%]."""
    return copy.deepcopy(next(m for m in group_fixture["membersFull"] if m["memberId"] == "rohan"))


@pytest.fixture
def target_epoch(rohan_journey):
    """Meetup target for the tests: Rohan's scheduled arrival + 120 min (solve's default target slack)."""
    return rohan_journey["scheduledArrive"] + 120 * MIN


def _fog_kota(hub_code, epoch):
    t = datetime.fromtimestamp(epoch, IST)
    if hub_code == "KOTA" and (t.hour, t.minute) < (9, 30):
        return 0.95, "demo"
    return 0.1, "demo"


@pytest.fixture
def fog_at_kota():
    """fog_at(hub, epoch): dense fog (0.95) at KOTA 00:00-09:30 IST every day, 0.1 everywhere else."""
    return _fog_kota


@pytest.fixture
def fog_at_clear():
    """fog_at(hub, epoch): clear everywhere."""
    return lambda hub_code, epoch: (0.0, "forecast")


@pytest.fixture
def fog_at_light():
    """fog_at(hub, epoch): 0.1 everywhere (same as fog_at_kota minus the Kota fog)."""
    return lambda hub_code, epoch: (0.1, "demo")


def _flight(dep_h, dep_m, price, seats=20, day=22, dur_min=80):
    dep = ist(day, dep_h, dep_m)
    arr = dep + dur_min * MIN
    fmt = lambda e: datetime.fromtimestamp(e, IST).isoformat()  # noqa: E731
    return {"optionId": f"BDQ-flight-{day}-{dep_h:02d}{dep_m:02d}", "origin": "BDQ", "destination": "GOA",
            "mode": "flight", "depart": dep, "arrive": arr, "departLocal": fmt(dep), "arriveLocal": fmt(arr),
            "duration": dur_min * MIN, "price": price, "overnight": False, "arrivalPoint": "Goa airport (GOI)",
            "seatsLeft": seats, "risk": {"mu": 2.9, "sigma": 0.8, "pCancel": 0.02, "fogExposure": 0.5}}


@pytest.fixture
def bdq_flights():
    """MOCK Vadodara (BDQ) -> Goa flights on 22 Dec. With Rohan near Kota (NOW_NEAR_KOTA) his train reaches
    Vadodara around 08:40, so 08:30 and 10:50 are too early to reach (ETA + 120 min transfer + 40 min),
    15:30 is the expected pick and 18:40 is sold out."""
    return [_flight(8, 30, 4800), _flight(10, 50, 5100), _flight(15, 30, 5400),
            _flight(18, 40, 4900, seats=0)]


@pytest.fixture
def estimate_small():
    """Kalman estimate: 40 min late, sd 10 min."""
    return {"delayMean": 40 * MIN, "delayVar": (10 * MIN) ** 2}


@pytest.fixture
def estimate_story():
    """Kalman estimate: 3 h 10 min late, sd 30 min (the 'near Kota' step of fog_scenario.json)."""
    return {"delayMean": 190 * MIN, "delayVar": (30 * MIN) ** 2}
