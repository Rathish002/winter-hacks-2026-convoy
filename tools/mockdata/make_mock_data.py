"""Generate a realistic MOCK dataset of journeys from six Indian cities to Goa for Dec 20-31.

The schedules, prices and delay parameters are synthetic but shaped on real patterns:
flights are fast and pricey, Konkan-route trains are cheap and long, overnight buses are cheapest,
and journeys starting in North India (Delhi) carry the highest winter fog risk.
Say in the writeup that this dataset is mocked.

Usage: python tools/mockdata/make_mock_data.py > tools/mockdata/data/options.json
"""
import json
import random
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
rng = random.Random(2026)

# origin: (fog exposure 0..1, [(mode, depart_hours, duration_h, base_price, overnight)])
ROUTES = {
    "DEL": (0.9, [("flight", 6.5, 2.6, 6800, False), ("flight", 11.0, 2.6, 7400, False), ("flight", 18.2, 2.6, 8100, False),
                  ("train", 10.9, 26.5, 2400, True), ("train", 21.3, 27.8, 1900, True)]),
    "CCU": (0.5, [("flight", 7.4, 2.8, 7600, False), ("flight", 15.1, 2.8, 6900, False),
                  ("train", 13.2, 38.0, 2100, True)]),
    "BOM": (0.1, [("flight", 7.0, 1.3, 4200, False), ("flight", 17.5, 1.3, 4900, False),
                  ("train", 5.3, 9.5, 900, False), ("train", 23.0, 11.0, 750, True), ("bus", 21.0, 12.0, 1300, True)]),
    "BLR": (0.1, [("flight", 8.2, 1.2, 4600, False), ("flight", 19.0, 1.2, 5200, False),
                  ("train", 20.5, 12.5, 850, True), ("bus", 21.5, 10.5, 1200, True), ("bus", 9.0, 11.0, 1100, False)]),
    "HYD": (0.2, [("flight", 9.1, 1.4, 4800, False), ("flight", 16.4, 1.4, 5600, False),
                  ("train", 18.0, 16.5, 950, True), ("bus", 19.5, 13.0, 1400, True)]),
    "MAA": (0.15, [("flight", 7.8, 1.6, 5100, False), ("flight", 14.6, 1.6, 5900, False),
                   ("train", 14.5, 19.0, 1100, True), ("bus", 17.0, 16.0, 1600, True)]),
}

BASE_RISK = {  # lognormal on minutes of delay; pCancel per journey
    "flight": {"mu": 2.6, "sigma": 0.8, "pCancel": 0.01},
    "train": {"mu": 3.4, "sigma": 0.9, "pCancel": 0.01},
    "bus": {"mu": 3.0, "sigma": 0.7, "pCancel": 0.005},
}


def peak_multiplier(day: datetime) -> float:
    # Prices climb towards Christmas and New Year's Eve.
    return {24: 1.35, 25: 1.2, 30: 1.45, 31: 1.6}.get(day.day, 1.0 + 0.03 * max(0, day.day - 20))


def risk_for(origin: str, mode: str, depart_hour: float) -> dict:
    fog, _ = ROUTES[origin]
    r = dict(BASE_RISK[mode])
    early = 5 <= depart_hour % 24 <= 10
    if mode == "train":
        r["mu"] += 1.8 * fog
        r["pCancel"] += 0.04 * fog
    if mode == "flight" and early:
        r["mu"] += 1.2 * fog
        r["pCancel"] += 0.06 * fog
    if mode == "bus":
        r["mu"] += 0.6 * fog
    r["fogExposure"] = fog
    return {k: round(v, 3) for k, v in r.items()}


def main():
    out = []
    for d in range(20, 32):
        day = datetime(2026, 12, d, tzinfo=IST)
        for origin, (_, legs) in ROUTES.items():
            for i, (mode, dep_h, dur_h, price, overnight) in enumerate(legs):
                depart = day + timedelta(hours=dep_h)
                arrive = depart + timedelta(hours=dur_h)
                p = round(price * peak_multiplier(day) * rng.uniform(0.92, 1.1), -1)
                out.append({
                    "optionId": f"{origin}-{mode}-{d}-{i}",
                    "origin": origin, "destination": "GOA", "mode": mode,
                    "depart": int(depart.timestamp()), "arrive": int(arrive.timestamp()),
                    "departLocal": depart.isoformat(), "arriveLocal": arrive.isoformat(),
                    "duration": int(dur_h * 3600), "price": int(p), "overnight": overnight,
                    "arrivalPoint": {"flight": "GOI/GOX airport", "train": "Madgaon station", "bus": "Panaji bus stand"}[mode],
                    "seatsLeft": rng.randint(0, 40),
                    "risk": risk_for(origin, mode, dep_h),
                })
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
