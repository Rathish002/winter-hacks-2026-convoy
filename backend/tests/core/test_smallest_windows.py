"""smallest_windows: heap sweep vs. a brute-force oracle (R1 spec test 1)."""
import itertools
import random

import engine


def opts(*arrivals):
    return [{"arrive": a} for a in arrivals]


def brute_force_min_span(options_by_person):
    """Try every combination (one option per person) and return the smallest span."""
    lists = [[o["arrive"] for o in v] for v in options_by_person.values()]
    return min(max(c) - min(c) for c in itertools.product(*lists))


def test_matches_brute_force_on_30_random_cases():
    rng = random.Random(42)
    for case in range(30):
        by_person = {f"p{i}": opts(*(rng.randrange(0, 48 * 3600, 600) for _ in range(rng.randint(1, 6))))
                     for i in range(3)}
        best = engine.smallest_windows(by_person)[0]
        assert best["span"] == brute_force_min_span(by_person), f"case {case}: {by_person}"


def test_example_from_the_brief():
    h = 3600
    by_person = {"rohan": opts(10 * h, 14 * h, 20 * h), "meera": opts(12 * h, 15 * h), "sana": opts(13 * h, 22 * h)}
    # two optimal windows exist: 12:00-14:00 and 13:00-15:00 (both 2 h)
    best = engine.smallest_windows(by_person)[0]
    assert best["span"] == 2 * h
    assert (best["start"], best["end"]) in {(12 * h, 14 * h), (13 * h, 15 * h)}


def test_windows_are_valid_and_sorted():
    rng = random.Random(7)
    by_person = {f"p{i}": opts(*(rng.randrange(0, 72 * 3600, 600) for _ in range(6))) for i in range(4)}
    windows = engine.smallest_windows(by_person, k=10)
    assert [w["span"] for w in windows] == sorted(w["span"] for w in windows)
    for w in windows:
        assert w["span"] == w["end"] - w["start"]
        for options in by_person.values():   # every person has an option inside the window
            assert any(w["start"] <= o["arrive"] <= w["end"] for o in options)


def test_someone_without_options_gives_no_windows():
    assert engine.smallest_windows({"a": opts(1, 2), "b": []}) == []


def test_ties_and_single_person():
    assert engine.smallest_windows({"a": opts(100), "b": opts(100)})[0]["span"] == 0
    assert engine.smallest_windows({"a": opts(5, 9)})[0]["span"] == 0
