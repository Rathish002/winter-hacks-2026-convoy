"""sample_delay + monte_carlo: delay model and plan risk (R1 spec: determinism, pCancel 0.5, JSON safety)."""
import json
import math
import random
import statistics

import pytest

import engine

H = 3600


def leg(arrive, mu=3.0, sigma=0.7, p_cancel=0.0):
    return {"arrive": arrive, "risk": {"mu": mu, "sigma": sigma, "pCancel": p_cancel, "fogExposure": 0.1}}


def plan(*legs):
    return {"legs": {f"m{i}": l for i, l in enumerate(legs)}}


# ---------------------------------------------------------------- sample_delay
def test_sample_delay_median_is_e_to_mu_minutes():
    rng = random.Random(1)
    delays = [engine.sample_delay(leg(0, mu=3.0, sigma=0.7), rng) for _ in range(20000)]
    assert statistics.median(delays) == pytest.approx(math.exp(3.0) * 60, rel=0.05)   # ~20 min
    assert min(delays) > 0                                                               # lognormal: never early


def test_sample_delay_cancellation_rate():
    rng = random.Random(2)
    draws = [engine.sample_delay(leg(0, p_cancel=0.3), rng) for _ in range(20000)]
    assert sum(math.isinf(d) for d in draws) / len(draws) == pytest.approx(0.3, abs=0.02)


def test_sample_delay_missing_risk_uses_default():
    rng = random.Random(3)
    assert engine.sample_delay({"arrive": 0}, rng) >= 0
    assert engine.sample_delay({"arrive": 0, "risk": {"mu": 1.0}}, rng) >= 0   # partial risk: no KeyError


# ---------------------------------------------------------------- monte_carlo
def test_deterministic_for_fixed_seed():
    p = plan(leg(10 * H, mu=4.0, p_cancel=0.05), leg(11 * H, mu=3.0))
    assert engine.monte_carlo(p, 13 * H, n=500, seed=11) == engine.monte_carlo(p, 13 * H, n=500, seed=11)


def test_cancel_prone_leg():
    p = plan(leg(10 * H, p_cancel=0.5), leg(10 * H))
    assert engine.monte_carlo(p, 20 * H, n=2000)["pAnyCancelled"] == pytest.approx(0.5, abs=0.05)


def test_generous_target_and_impossible_target():
    p = plan(leg(10 * H, mu=2.0, sigma=0.3), leg(10 * H, mu=2.0, sigma=0.3))   # ~7 min delays, no cancels
    assert engine.monte_carlo(p, 30 * H, n=500)["pAllByTarget"] == 1.0
    assert engine.monte_carlo(p, 9 * H, n=500)["pAllByTarget"] == 0.0            # target before scheduled arrival


def test_more_delay_risk_means_lower_p_all_by_target():
    calm = plan(leg(10 * H, mu=2.5), leg(10 * H, mu=2.5))
    foggy = plan(leg(10 * H, mu=5.0, sigma=0.9), leg(10 * H, mu=2.5))
    assert engine.monte_carlo(foggy, 11 * H)["pAllByTarget"] < engine.monte_carlo(calm, 11 * H)["pAllByTarget"]


def test_expected_wait():
    # two legs 2 h apart with tiny delays: the early one waits ~2 h, the late one 0 -> average ~60 min
    p = plan(leg(10 * H, mu=0.0, sigma=0.01), leg(12 * H, mu=0.0, sigma=0.01))
    assert engine.monte_carlo(p, 13 * H, n=200)["expectedWaitMin"] == pytest.approx(60.0, abs=0.5)


def test_all_runs_cancelled_is_json_safe():
    res = engine.monte_carlo(plan(leg(10 * H, p_cancel=1.0)), 12 * H, n=100)
    assert res == {"pAllByTarget": 0.0, "pAnyCancelled": 1.0, "expectedWaitMin": None}
    json.dumps(res, allow_nan=False)


def test_n_must_be_positive():
    with pytest.raises(ValueError):
        engine.monte_carlo(plan(leg(0)), 0, n=0)
