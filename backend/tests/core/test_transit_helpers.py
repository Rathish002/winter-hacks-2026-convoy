"""Tests for the v1.1 CLAUDE WRITES helpers: fog_delay_rate and taxi_segment."""
import json
from datetime import datetime, timedelta, timezone

import engine

IST = timezone(timedelta(hours=5, minutes=30))


def test_fog_delay_rate_picks_first_matching_row(fog_table):
    assert engine.fog_delay_rate(0.95, fog_table) == (30, 15)    # dense
    assert engine.fog_delay_rate(0.8, fog_table) == (30, 15)     # boundary belongs to the higher row
    assert engine.fog_delay_rate(0.5, fog_table) == (12, 8)      # moderate
    assert engine.fog_delay_rate(0.1, fog_table) == (-3, 4)      # clear: small recovery
    assert engine.fog_delay_rate(0.0, fog_table) == (-3, 4)


def test_fog_delay_rate_order_independent_and_fallback(fog_table):
    assert engine.fog_delay_rate(0.9, list(reversed(fog_table))) == (30, 15)
    assert engine.fog_delay_rate(0.1, [{"minFog": 0.5, "minPerScheduledHour": 9, "sdPerScheduledHour": 2}]) == (0, 0)


def test_taxi_segment_shape_price_duration_label(del_train_hubs, taxi_cfg):
    brc = next(h for h in del_train_hubs if h["code"] == "BRC")      # 900 km, 55 km/h, 14 INR/km, 30 min pickup
    dep = int(datetime(2026, 12, 22, 12, 0, tzinfo=IST).timestamp())
    seg = engine.taxi_segment(brc, dep, taxi_cfg)
    assert set(seg) == {"mode", "from", "to", "depart", "arrive", "price", "risk", "label"}
    assert (seg["mode"], seg["from"], seg["to"], seg["depart"]) == ("taxi", "BRC", "GOA", dep)
    assert seg["price"] == 900 * 14
    assert seg["arrive"] == dep + round(30 * 60 + 900 / 55 * 3600)
    assert seg["risk"] == taxi_cfg["risk"] and seg["risk"] is not taxi_cfg["risk"]
    assert seg["label"].startswith("Taxi Vadodara Jn→Goa 12:00–")
    json.dumps(seg, allow_nan=False)
