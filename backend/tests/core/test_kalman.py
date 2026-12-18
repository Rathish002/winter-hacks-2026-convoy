"""kalman_update: 1-D delay estimator (R1 spec item 6)."""
import json
import math

import pytest

import engine

MIN = 60
T0 = 1_798_000_000


def sd_min(state):
    return math.sqrt(state["delayVar"]) / MIN


def fresh(mean_min=0, sd=10):
    return {"delayMean": mean_min * MIN, "delayVar": (sd * MIN) ** 2, "t": T0, "stalenessMin": 0}


def test_spec_fog_silence_then_gps():
    s0 = fresh()
    s1 = engine.kalman_update(s0, T0 + 90 * MIN, None, 0.9)                 # 90 min, no news, dense fog
    assert sd_min(s1) - sd_min(s0) > 20
    s2 = engine.kalman_update(s1, T0 + 91 * MIN, {"source": "gps", "delay": 120 * MIN}, 0.9)
    assert sd_min(s2) < 10


def test_variance_grows_faster_in_fog():
    clear = engine.kalman_update(fresh(), T0 + 60 * MIN, None, 0.0)
    foggy = engine.kalman_update(fresh(), T0 + 60 * MIN, None, 0.9)
    assert sd_min(foggy) > sd_min(clear) > 10
    assert foggy["delayMean"] > clear["delayMean"] == 0                     # fog drifts the mean up


@pytest.mark.parametrize("source", ["gps", "official", "checkin"])
def test_measurement_pulls_mean_toward_it(source):
    s = engine.kalman_update(fresh(0, sd=60), T0, {"source": source, "delay": 100 * MIN}, 0.0)
    assert 0 < s["delayMean"] < 100 * MIN
    assert sd_min(s) < 60


def test_more_precise_source_gets_more_weight():
    def after(source):
        return engine.kalman_update(fresh(0, sd=20), T0, {"source": source, "delay": 60 * MIN}, 0.0)["delayMean"]
    assert after("gps") > after("official") > after("checkin")


def test_stuck_and_crawling_checkins_inflate_fog():
    base = engine.kalman_update(fresh(), T0 + 30 * MIN, {"source": "checkin", "delay": None, "status": "moving"}, 0.1)
    crawl = engine.kalman_update(fresh(), T0 + 30 * MIN, {"source": "checkin", "delay": None, "status": "crawling"}, 0.1)
    stuck = engine.kalman_update(fresh(), T0 + 30 * MIN, {"source": "checkin", "delay": None, "status": "stuck"}, 0.1)
    assert sd_min(base) < sd_min(crawl) < sd_min(stuck)
    same = engine.kalman_update(fresh(), T0 + 30 * MIN, None, 0.8)        # stuck == predicting with fog 0.8
    assert stuck["delayVar"] == pytest.approx(same["delayVar"])


def test_staleness_counts_minutes_since_last_real_measurement():
    s = engine.kalman_update(fresh(), T0 + 20 * MIN, None, 0.5)
    s = engine.kalman_update(s, T0 + 50 * MIN, {"source": "checkin", "delay": None, "status": "stuck"}, 0.5)
    assert s["stalenessMin"] == 50                                         # no number -> still stale
    s = engine.kalman_update(s, T0 + 55 * MIN, {"source": "official", "delay": 30 * MIN}, 0.5)
    assert s["stalenessMin"] == 0


def test_keeps_cancelled_flag():
    s = {**fresh(), "cancelled": True}
    assert engine.kalman_update(s, T0 + 15 * MIN, None, 0.5)["cancelled"] is True


def test_out_of_order_signal_does_not_rewind_clock():
    s = engine.kalman_update(fresh(), T0 - 10 * MIN, {"source": "gps", "delay": 5 * MIN}, 0.5)
    assert s["t"] == T0


def test_unknown_source_rejected():
    with pytest.raises(ValueError):
        engine.kalman_update(fresh(), T0, {"source": "carrier-pigeon", "delay": 60}, 0.5)


def test_output_is_json_safe():
    s = engine.kalman_update(fresh(), T0 + 600 * MIN, None, 1.0)
    json.dumps(s, allow_nan=False)
