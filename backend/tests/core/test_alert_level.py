"""alert_level: tiered thresholds with hysteresis + urgency override (R1 spec item 7)."""
import pytest

import engine


def run(seq, minutes=None, start="WATCH"):
    levels, prev = [], start
    for p in seq:
        prev = engine.alert_level(p, minutes, prev)
        levels.append(prev)
    return levels


def test_spec_sequence():
    assert run([0.1, 0.35, 0.62, 0.5, 0.4, 0.15]) == ["WATCH", "HEADS_UP", "ACT", "ACT", "HEADS_UP", "WATCH"]


def test_no_flapping_around_act_threshold():
    # hovering just under/over 0.60 must not bounce once ACT is reached
    assert run([0.62, 0.58, 0.61, 0.57, 0.59]) == ["ACT"] * 5


@pytest.mark.parametrize("p, prev, expected", [
    (0.30, "WATCH", "HEADS_UP"),      # reaching the up-threshold escalates
    (0.2999, "WATCH", "WATCH"),
    (0.60, "HEADS_UP", "ACT"),
    (0.45, "ACT", "ACT"),             # exactly the down-threshold: stay
    (0.4499, "ACT", "HEADS_UP"),
    (0.20, "HEADS_UP", "HEADS_UP"),
    (0.1999, "HEADS_UP", "WATCH"),
    (0.25, "WATCH", "WATCH"),         # between down and up, from below: stay low
    (0.25, "HEADS_UP", "HEADS_UP"),   # same pMiss, from above: stay high
])
def test_boundaries(p, prev, expected):
    assert engine.alert_level(p, None, prev) == expected


def test_multi_level_jumps():
    assert engine.alert_level(0.7, None, "WATCH") == "ACT"
    assert engine.alert_level(0.1, None, "ACT") == "WATCH"


@pytest.mark.parametrize("p, minutes, expected", [
    (0.41, 89, "ACT"),       # urgent: fallback closes soon and pMiss > 0.4
    (0.40, 89, "HEADS_UP"),  # pMiss must be strictly > 0.4
    (0.41, 90, "HEADS_UP"),  # minutes must be strictly < 90
    (0.41, None, "HEADS_UP"),  # unknown fallback -> no urgency
])
def test_urgency_override(p, minutes, expected):
    assert engine.alert_level(p, minutes, "WATCH") == expected
