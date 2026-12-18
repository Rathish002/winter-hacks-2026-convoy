"""Tests for engine.forecast_arrival (v1.1, CONTRACTS.md §7.4) - YOU WRITE. Scenario fixtures: tests/core/conftest.py."""
import json

import pytest

import engine

KEYS = {"forecastDelayMin", "forecastSdMin", "etaEpoch", "nextHub", "fogAhead"}


def run(est, journey, hubs, fog_at, now, table, corr=0.5):
    return engine.forecast_arrival(est, journey, hubs, fog_at, now, table, corr=corr)


def test_shape_and_json_safe(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, story_times, fog_table):
    f = run(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, story_times["near_kota"], fog_table)
    assert set(f) == KEYS
    json.dumps(f, allow_nan=False)
    for p in f["fogAhead"]:
        assert set(p) == {"hub", "at", "fog", "source"}
        assert 0 <= p["fog"] <= 1 and p["source"] in ("metar", "forecast", "baseline", "demo")
    ats = [p["at"] for p in f["fogAhead"]]
    assert ats == sorted(ats)                                      # travel order


def test_eta_is_scheduled_arrival_plus_forecast_delay(estimate_story, rohan_journey, del_train_hubs, fog_at_kota,
                                                      story_times, fog_table):
    f = run(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, story_times["near_kota"], fog_table)
    assert f["etaEpoch"] == pytest.approx(rohan_journey["scheduledArrive"] + f["forecastDelayMin"] * 60, abs=60)


def test_next_hub_before_and_after_kota(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, story_times,
                                        fog_table):
    before = run(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, story_times["just_left"], fog_table)
    after = run(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, story_times["past_kota"], fog_table)
    assert before["nextHub"] == "KOTA" and before["fogAhead"][0]["hub"] == "KOTA"
    assert after["nextHub"] == "BRC" and "KOTA" not in [p["hub"] for p in after["fogAhead"]]


def test_clear_weather_ahead_forecast_close_to_current_delay(estimate_small, rohan_journey, del_train_hubs,
                                                             fog_at_clear, story_times, fog_table):
    """Spec: clear weather -> forecast ~ current delay (+/- a few minutes of recovery). 'A few' = 15 min here."""
    f = run(estimate_small, rohan_journey, del_train_hubs, fog_at_clear, story_times["just_left"], fog_table)
    assert 40 - 15 <= f["forecastDelayMin"] <= 40 + 1


def test_dense_fog_ahead_at_kota_adds_at_least_an_hour(estimate_small, rohan_journey, del_train_hubs, fog_at_kota,
                                                       story_times, fog_table):
    """Spec: dense night fog at KOTA, train before KOTA -> forecast > current delay by >= 60 min."""
    f = run(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, story_times["just_left"], fog_table)
    assert f["forecastDelayMin"] >= 40 + 60
    kota = f["fogAhead"][0]
    assert kota["hub"] == "KOTA" and kota["fog"] == pytest.approx(0.95)


def test_fog_behind_the_train_has_no_effect(estimate_story, rohan_journey, del_train_hubs, fog_at_kota,
                                            fog_at_light, story_times, fog_table):
    """Spec: same fog, train already past KOTA -> no KOTA effect (identical to the forecast without KOTA fog)."""
    with_fog = run(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, story_times["past_kota"], fog_table)
    without = run(estimate_story, rohan_journey, del_train_hubs, fog_at_light, story_times["past_kota"], fog_table)
    assert with_fog["forecastDelayMin"] == without["forecastDelayMin"]
    assert with_fog["forecastSdMin"] == without["forecastSdMin"]


def test_correlated_fog_gives_wider_uncertainty(estimate_small, rohan_journey, del_train_hubs, fog_at_kota,
                                                story_times, fog_table):
    args = (estimate_small, rohan_journey, del_train_hubs, fog_at_kota, story_times["just_left"], fog_table)
    independent, shared = run(*args, corr=0.0), run(*args, corr=1.0)
    assert shared["forecastSdMin"] > independent["forecastSdMin"]
    assert shared["forecastDelayMin"] == independent["forecastDelayMin"]   # corr changes spread, not the mean


def test_uncertainty_never_below_current_estimate(estimate_story, rohan_journey, del_train_hubs, fog_at_clear,
                                                  story_times, fog_table):
    f = run(estimate_story, rohan_journey, del_train_hubs, fog_at_clear, story_times["near_kota"], fog_table, corr=0)
    assert f["forecastSdMin"] >= 30 - 1                                    # estimate sd is 30 min


def test_delay_never_negative(rohan_journey, del_train_hubs, fog_at_clear, story_times, fog_table):
    f = run({"delayMean": 0, "delayVar": 0}, rohan_journey, del_train_hubs, fog_at_clear, story_times["just_left"],
            fog_table)
    assert f["forecastDelayMin"] >= 0


def test_train_already_arrived_nothing_ahead(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, fog_table):
    late = rohan_journey["scheduledArrive"] + 3 * 3600
    f = run(estimate_small, rohan_journey, del_train_hubs, fog_at_kota, late, fog_table)
    assert f["nextHub"] is None and f["fogAhead"] == []
    assert f["forecastDelayMin"] == pytest.approx(40, abs=1)
