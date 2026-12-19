"""R3 travel pipeline tests (moto DynamoDB + S3; SNS where needed). Data is the MOCK timetable from tools/mockdata."""
import copy
import math
import json
import os
import threading

import boto3
import pytest

import handlers
import travel_steps
from converge_common import models, store

GID = "a1b2c3d4"


@pytest.fixture
def plans_ready():
    path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "shared", "contracts", "fixtures", "plans_ready.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)["planSet"]


@pytest.fixture
def locked_group(ddb_table, options, group_fixture, plans_ready, monkeypatch):
    """A group in PLANS_READY: META (currentPlanSet -> plans_ready), six SUBMITTED members, options.json in S3."""
    s3 = boto3.client("s3", region_name=os.environ["AWS_DEFAULT_REGION"])
    s3.create_bucket(Bucket=os.environ["DATA_BUCKET"],
                     CreateBucketConfiguration={"LocationConstraint": os.environ["AWS_DEFAULT_REGION"]})
    s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/options.json", Body=json.dumps(options).encode())
    monkeypatch.setattr(store, "_options_cache", None)
    store.put(GID, models.SK.META, {**group_fixture["group"], "status": "LOCKED",
                                    "currentPlanSet": plans_ready["planSetId"], "lockedChoice": "safest"})
    store.put(GID, models.SK.planset(plans_ready["planSetId"]), plans_ready)
    members = copy.deepcopy(group_fixture["membersFull"])
    for m in members:
        store.put(GID, models.SK.member(m["memberId"]), m)
    return members


def safest(plans_ready):
    return next(p for p in plans_ready["plans"] if p["label"] == "safest")


# ------------------------------------------------------------------ prepare_travel
def test_prepare_travel_creates_journeys_and_locked_plan(locked_group, plans_ready):
    out = handlers.prepare_travel({"groupId": GID, "choice": "safest"}, None)
    plan = safest(plans_ready)
    assert out == {"journeys": 6, "backups": out["backups"], "meetupTargetEpoch": plan["target"]}

    journeys = {j["memberId"]: j for j in store.query(GID, "JOURNEY#")}
    assert set(journeys) == set(plan["legs"])
    rohan, leg = journeys["rohan"], plan["legs"]["rohan"]
    expected_keys = {"memberId", "optionId", "bookedOptionId", "origin", "mode", "depart", "scheduledArrive",
                     "arrivalPoint", "status", "fogLevel", "estimator"}
    assert set(rohan) - {"PK", "SK"} == expected_keys                      # contract §2 Journey, nothing invented
    assert (rohan["optionId"], rohan["scheduledArrive"], rohan["status"], rohan["estimator"]) == \
        (leg["optionId"], leg["arrive"], "PLANNED", None)
    assert rohan["fogLevel"] == pytest.approx(leg["risk"]["fogExposure"])

    locked = store.get(GID, models.SK.LOCKED_PLAN)
    assert locked["choice"] == "safest" and locked["plan"]["label"] == "safest"
    assert len(locked["backups"]) == out["backups"]
    assert store.get(GID, models.SK.META)["meetupTargetEpoch"] == plan["target"]


def test_prepare_travel_del_backup_when_rohan_can_fly(locked_group, plans_ready):
    """Contract fixture Rohan (budget 3000, train only) has no affordable less-risky DEL option (see test_engine);
    with a bigger budget and 'modes+flight' relaxable, prepare_travel stores a DEL flight as his Plan B."""
    rohan = next(m for m in locked_group if m["memberId"] == "rohan")
    rohan.update(budget=10000, relaxable=["modes+flight"])
    store.put(GID, models.SK.member("rohan"), rohan)
    out = handlers.prepare_travel({"groupId": GID, "choice": "safest"}, None)
    backup = store.get(GID, models.SK.LOCKED_PLAN)["backups"]["rohan"]
    assert out["backups"] >= 1 and backup["origin"] == "DEL" and backup["mode"] == "flight"
    assert backup["needsConcession"] == "modes+flight"


def test_prepare_travel_is_idempotent(locked_group):
    first = handlers.prepare_travel({"groupId": GID, "choice": "safest"}, None)
    j = store.get(GID, models.SK.journey("rohan"))
    store.put(GID, models.SK.journey("rohan"), {**travel_steps._data(j), "status": "TRAVELLING"})  # monitor moved on
    second = handlers.prepare_travel({"groupId": GID, "choice": "safest"}, None)
    assert second == first
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "TRAVELLING"         # not reset to PLANNED


def test_prepare_travel_offer_choice_and_unknown_choice(locked_group, plans_ready):
    offer_plan = copy.deepcopy(safest(plans_ready))
    offer_plan["label"] = "offer"
    ps = {**plans_ready, "offers": [{"member": "sana", "concession": "noOvernight", "gain": "unlocks a plan",
                                     "compensationPerOther": None, "plan": offer_plan}]}
    store.put(GID, models.SK.planset(plans_ready["planSetId"]), ps)
    with pytest.raises(ValueError):
        handlers.prepare_travel({"groupId": GID, "choice": "offer:3"}, None)
    with pytest.raises(ValueError):
        handlers.prepare_travel({"groupId": GID, "choice": "nicest"}, None)
    assert handlers.prepare_travel({"groupId": GID, "choice": "offer:0"}, None)["journeys"] == 6
    assert store.get(GID, models.SK.LOCKED_PLAN)["choice"] == "offer:0"


# ------------------------------------------------------------------ lock
def test_overlapping_lock_returns_false_and_release_only_own(ddb_table):
    a = handlers.lock({"action": "acquire", "groupId": GID, "owner": "run-a"}, None)
    b = handlers.lock({"action": "acquire", "groupId": GID, "owner": "run-b"}, None)
    again = handlers.lock({"action": "acquire", "groupId": GID, "owner": "run-a"}, None)  # SFN retry of same run
    assert (a, b, again) == ({"acquired": True}, {"acquired": False}, {"acquired": True})
    handlers.lock({"action": "release", "groupId": GID, "owner": "run-b"}, None)          # not b's lock
    assert store.get(GID, models.SK.LOCK)["owner"] == "run-a"
    handlers.lock({"action": "release", "groupId": GID, "owner": "run-a"}, None)
    assert store.get(GID, models.SK.LOCK) is None


def test_expired_lock_can_be_taken_over(ddb_table, monkeypatch):
    handlers.lock({"action": "acquire", "groupId": GID, "owner": "crashed"}, None)
    real_now = store.now()
    monkeypatch.setattr(store, "now", lambda: real_now + travel_steps.LOCK_EXPIRY_S + 1)
    assert handlers.lock({"action": "acquire", "groupId": GID, "owner": "next"}, None) == {"acquired": True}


def test_concurrent_acquire_only_one_wins(ddb_table):
    results = []
    threads = [threading.Thread(target=lambda o=o: results.append(
        handlers.lock({"action": "acquire", "groupId": GID, "owner": o}, None)["acquired"])) for o in ("x", "y", "z")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, True]


# ------------------------------------------------------------------ estimate
@pytest.fixture
def travelling(locked_group, monkeypatch):
    """Locked group with journeys; returns (rohan journey, clock setter). Clock = store.now (used by travel_steps)."""
    handlers.prepare_travel({"groupId": GID, "choice": "safest"}, None)
    j = store.get(GID, models.SK.journey("rohan"))
    clock = {"t": j["depart"] - 3600}
    monkeypatch.setattr(store, "now", lambda: int(clock["t"]))
    return j, clock


_seq = iter(range(10**6))


def signal(member, ts, **body):
    kind = body.get("type", "gps")
    src = kind if kind in ("gps", "checkin", "official") else "official"
    store.put(GID, models.SK.signal(member, ts, f"{next(_seq):04d}"), {"ts": ts, "source": src, **body, "type": kind})


def test_estimate_before_depart_is_lognormal_prior(travelling):
    j, clock = travelling
    est = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    risk = store.get(GID, models.SK.LOCKED_PLAN)["plan"]["legs"]["rohan"]["risk"]
    mean_min = math.exp(risk["mu"] + risk["sigma"] ** 2 / 2)
    assert est["delayMin"] == round(mean_min) and est["stalenessMin"] == 0
    assert est == {**est, "cancelled": False, "arrived": False}
    assert set(est) == {"delayMin", "sdMin", "stalenessMin", "cancelled", "arrived"}     # Assessment.estimates
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "PLANNED"


def test_estimate_gps_measurement_then_silence_in_fog(travelling):
    j, clock = travelling
    d = j["depart"]
    signal("rohan", d + 600, type="gps", delaySec=2400)
    clock["t"] = d + 700
    est = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    assert 30 <= est["delayMin"] <= 42 and est["sdMin"] <= 10 and est["stalenessMin"] <= 2
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "TRAVELLING"
    clock["t"] = d + 600 + 90 * 60                                                        # 90 min of silence
    later = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    assert later["stalenessMin"] == 90 and later["sdMin"] > est["sdMin"]


def test_estimate_does_not_reapply_old_signals(travelling):
    j, clock = travelling
    signal("rohan", j["depart"] + 600, type="gps", delaySec=2400)
    clock["t"] = j["depart"] + 700
    first = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    second = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]             # same clock, no new signal
    assert first == second


def test_signal_before_depart_is_used(travelling):
    """A 'departing 40 min late' report before departure moves the estimate (the demo replays early too)."""
    j, clock = travelling
    signal("rohan", j["depart"] - 1800, type="official", delaySec=2400)
    clock["t"] = j["depart"] - 1700
    est = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    assert est["delayMin"] >= 35
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "PLANNED"            # official only: not moving


def test_gps_heartbeat_resets_staleness_and_checkin_does_not(travelling):
    j, clock = travelling
    d = j["depart"]
    signal("rohan", d + 600, type="gps", delaySec=2400)
    signal("rohan", d + 3600, type="checkin", status="crawling")
    clock["t"] = d + 3600
    assert handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]["stalenessMin"] == 50
    signal("rohan", d + 4200, type="gps")                                                 # ping, no delay number
    clock["t"] = d + 4200
    assert handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]["stalenessMin"] == 0


def test_implausible_jump_skipped_live_but_kept_in_demo(travelling, monkeypatch):
    j, clock = travelling
    d = j["depart"]
    signal("rohan", d + 600, type="gps", delaySec=2400)
    signal("rohan", d + 660, type="official", delaySec=17400)                             # +4 h in one minute
    clock["t"] = d + 700
    monkeypatch.setenv("FOG_MODE", "live")
    live = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    assert live["delayMin"] < 60
    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.journey("rohan")},
                              UpdateExpression="SET estimator = :n", ExpressionAttributeValues={":n": None})
    monkeypatch.setenv("FOG_MODE", "demo")
    demo = handlers.estimate({"groupId": GID}, None)["estimates"]["rohan"]
    assert demo["delayMin"] > live["delayMin"] + 45          # accepted (Kalman still weighs it by its noise)


def test_cancelled_and_arrived(travelling):
    j, clock = travelling
    signal("rohan", j["depart"] + 600, type="cancelled")
    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.journey("arjun")},
                              UpdateExpression="SET #s = :a", ExpressionAttributeNames={"#s": "status"},
                              ExpressionAttributeValues={":a": "ARRIVED"})
    clock["t"] = j["depart"] + 700
    est = handlers.estimate({"groupId": GID}, None)["estimates"]
    assert est["rohan"]["cancelled"] and store.get(GID, models.SK.journey("rohan"))["status"] == "CANCELLED"
    assert est["arjun"]["arrived"] and store.get(GID, models.SK.journey("arjun"))["status"] == "ARRIVED"


# ------------------------------------------------------------------ assess_risk
import fog  # noqa: E402

REPO_CONTRACTS = os.path.join(os.path.dirname(__file__), "..", "..", "..", "shared", "contracts")


@pytest.fixture
def fog_data(travelling, hubs_doc, monkeypatch):
    """hubs.json + fog_scenario.json in S3, FOG_MODE=demo (dense fog at KOTA 00:00-09:30 IST every day)."""
    s3 = boto3.client("s3", region_name=os.environ["AWS_DEFAULT_REGION"])
    s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/hubs.json", Body=json.dumps(hubs_doc))
    with open(os.path.join(REPO_CONTRACTS, "fixtures", "fog_scenario.json"), encoding="utf-8") as f:
        s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/fog_scenario.json", Body=f.read())
    monkeypatch.setattr(fog, "_hubs_cache", None)
    monkeypatch.setattr(fog, "_scenario_cache", None)
    monkeypatch.setenv("FOG_MODE", "demo")
    return travelling


def set_estimator(member, delay_min, sd_min, t):
    est = {"delayMean": delay_min * 60, "delayVar": (sd_min * 60) ** 2, "t": t, "stalenessMin": 0, "cancelled": False}
    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.journey(member)},
                              UpdateExpression="SET estimator = :e, #s = :s", ExpressionAttributeNames={"#s": "status"},
                              ExpressionAttributeValues={":e": store.to_ddb(est), ":s": "TRAVELLING"})


def run_assess(clock_t, clock):
    clock["t"] = clock_t
    state = handlers.estimate({"groupId": GID}, None)
    return handlers.assess_risk(state, None)


def others_arrived(but="rohan"):
    for jj in store.query(GID, "JOURNEY#"):
        if jj["memberId"] != but:
            store.table().update_item(Key={"PK": store.pk(GID), "SK": jj["SK"]}, UpdateExpression="SET #s = :a",
                                      ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":a": "ARRIVED"})


def set_target(epoch):
    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.META},
                              UpdateExpression="SET meetupTargetEpoch = :t", ExpressionAttributeValues={":t": int(epoch)})


def test_safest_plan_buffer_absorbs_three_hours(fog_data, story_times):
    """plans_ready 'safest': Rohan arrives 23 Dec 01:06, meetup 11:00 -> ~10 h slack, 190 min late is harmless."""
    j, clock = fog_data
    set_estimator("rohan", 190, 20, story_times["near_kota"])
    out = run_assess(story_times["near_kota"], clock)
    assert out["pMissWorst"] < 0.05


def test_assess_forecasts_fog_ahead_on_hub_route(fog_data, story_times):
    j, clock = fog_data
    t = story_times["near_kota"]
    set_target(j["scheduledArrive"] + 120 * 60)                    # a tight meetup: 2 h after Rohan's train
    set_estimator("rohan", 190, 20, t)
    out = run_assess(t, clock)
    a = store.get(GID, models.SK.assess(int(out["assessmentId"])))
    rohan = a["perMember"]["rohan"]
    assert set(a) - {"PK", "SK", "ttl"} == {"assessmentId", "worst", "perMember", "estimates"}
    assert set(rohan) == {"pMiss", "etaEpoch", "forecastDelayMin", "forecastSdMin", "nextHub", "fogAhead"}
    assert rohan["forecastDelayMin"] > 190 and rohan["nextHub"] == rohan["fogAhead"][0]["hub"]
    assert any(f["hub"] == "KOTA" and f["fog"] == 0.95 and f["source"] == "demo" for f in rohan["fogAhead"])
    assert rohan["etaEpoch"] == pytest.approx(j["scheduledArrive"] + rohan["forecastDelayMin"] * 60, abs=60)
    assert rohan["pMiss"] > 0.5 and a["ttl"] > store.now()


def test_assess_no_hub_route_uses_drift_fallback(fog_data, story_times):
    j, clock = fog_data
    out = run_assess(story_times["near_kota"], clock)
    a = store.get(GID, models.SK.assess(int(out["assessmentId"])))
    no_hub = [m for m, jj in ((x["memberId"], x) for x in store.query(GID, "JOURNEY#"))
              if fog.route_hubs(fog.load_hubs(), jj) == [] and "etaEpoch" in a["perMember"][m]]
    assert no_hub
    for m in no_hub:
        assert a["perMember"][m]["nextHub"] is None and a["perMember"][m]["fogAhead"] == []


def test_assess_arrived_cancelled_and_all_arrived(fog_data):
    j, clock = fog_data
    clock["t"] = j["depart"] + 3600
    state = handlers.estimate({"groupId": GID}, None)
    est = state["estimates"]
    for m in est:
        est[m]["arrived"] = True
    est["rohan"] = {**est["rohan"], "arrived": False, "cancelled": True}
    out = handlers.assess_risk(state, None)
    a = store.get(GID, models.SK.assess(int(out["assessmentId"])))
    assert a["perMember"]["rohan"] == {"pMiss": 1.0} and a["perMember"]["arjun"] == {"pMiss": 0.0}
    assert out["worstMember"] == "rohan" and out["allArrived"] is False
    est["rohan"] = {**est["rohan"], "arrived": True, "cancelled": False}
    out = handlers.assess_risk(state, None)
    assert out["allArrived"] is True and out["worstMember"] is None and out["pMissWorst"] == 0.0


def test_minutes_until_fallback_closes(fog_data, story_times):
    j, clock = fog_data
    set_target(j["scheduledArrive"] + 120 * 60)
    others_arrived()
    backup = {"optionId": "DEL-flight-x", "origin": "DEL", "depart": story_times["near_kota"] + 3 * 3600}
    locked = store.get(GID, models.SK.LOCKED_PLAN)
    store.put(GID, models.SK.LOCKED_PLAN, {**travel_steps._data(locked), "backups": {"rohan": backup}})
    set_estimator("rohan", 190, 20, story_times["near_kota"])
    out = run_assess(story_times["near_kota"], clock)
    assert out["worstMember"] == "rohan" and out["minutesUntilFallbackCloses"] == 180
    out = run_assess(backup["depart"] + 60, clock)                                       # backup has left
    assert out["minutesUntilFallbackCloses"] is None


def test_assess_without_hubs_json_still_works(travelling, story_times, monkeypatch):
    j, clock = travelling
    monkeypatch.setattr(fog, "_hubs_cache", None)                                        # no hubs.json in S3
    set_estimator("rohan", 190, 20, story_times["near_kota"])
    out = run_assess(story_times["near_kota"], clock)
    a = store.get(GID, models.SK.assess(int(out["assessmentId"])))
    assert a["perMember"]["rohan"]["fogAhead"] == [] and a["perMember"]["rohan"]["forecastDelayMin"] >= 190



# ------------------------------------------------------------------ alert_policy + fog_scenario replay
def load_scenario():
    with open(os.path.join(REPO_CONTRACTS, "fixtures", "fog_scenario.json"), encoding="utf-8") as f:
        return json.load(f)


def monitor_once(clock_t, clock):
    """Estimate -> AssessRisk -> DecideAlert, as the state machine runs them."""
    clock["t"] = clock_t
    state = handlers.estimate({"groupId": GID}, None)
    state = handlers.assess_risk(state, None)
    return handlers.alert_policy(state, None)


def replay(clock, timestamps):
    levels = []
    for step, ts in zip(load_scenario()["steps"], timestamps):
        signal("rohan", ts, **step["signal"])
        levels.append(monitor_once(ts + 10, clock)["level"])
    return levels


def test_fog_scenario_replay_overnight(fog_data, story_times):
    """fixtures/fog_scenario.json signals at realistic times along Rohan's night train (safest plan's DEL train,
    FOG_MODE=demo fog). Thresholds untouched; scenario: meetup 5 h after his scheduled arrival, others arrived."""
    j, clock = fog_data
    set_target(j["scheduledArrive"] + 5 * 3600)
    others_arrived()
    kota = story_times["near_kota"]
    ts = [j["depart"] + 1200, kota - 1800, kota, kota + 7200]
    assert replay(clock, ts) == [s["expectLevel"] for s in load_scenario()["steps"]] == \
        ["WATCH", "WATCH", "HEADS_UP", "ACT"]


def test_fog_scenario_replay_burst(fog_data):
    """The simulator / demo panel sends the steps seconds apart, a day before the mock train leaves. In FOG_MODE=demo
    each signal counts as >= 15 min after the previous one (DEMO_SIGNAL_GAP_SEC), so an official reading still moves
    the estimate (live E2E: without it, "290 min late" moved 121 +- 4 only to 144 and the story stuck at HEADS_UP).
    Demo meetup 4 h after his arrival (simulator DEFAULT_SLACK_H); 4.5 h gives the same levels."""
    j, clock = fog_data
    others_arrived()
    b = j["depart"] - 86400
    set_target(j["scheduledArrive"] + 4 * 3600)
    assert replay(clock, [b, b + 40, b + 80, b + 120]) == ["WATCH", "WATCH", "HEADS_UP", "ACT"]
    assert travel_steps.DEMO_SIGNAL_GAP_SEC == 15 * 60


def alert(p_miss, worst="rohan", closes=None):
    return handlers.alert_policy({"groupId": GID, "pMissWorst": p_miss, "worstMember": worst,
                                  "minutesUntilFallbackCloses": closes}, None)


def test_heads_up_cooldown_and_hysteresis(travelling):
    j, clock = travelling
    first = alert(0.35)
    clock["t"] += 15 * 60
    again = alert(0.35)                                                    # same level 15 min later: silent
    assert (first["level"], again["level"]) == ("HEADS_UP", "WATCH")
    assert store.get(GID, models.SK.ALERT)["level"] == "HEADS_UP"         # stored level stays true (hysteresis)
    clock["t"] += 15 * 60
    assert alert(0.25)["level"] == "WATCH"                                 # 0.25 >= 0.20: still HEADS_UP stored...
    assert store.get(GID, models.SK.ALERT)["level"] == "HEADS_UP"         # ...but within cooldown -> not resent
    clock["t"] += 20 * 60
    assert alert(0.25)["level"] == "HEADS_UP"                              # 50 min after the first: reminder
    assert alert(0.1)["level"] == "WATCH" and store.get(GID, models.SK.ALERT)["level"] == "WATCH"


def test_pending_proposal_blocks_duplicate_act(travelling):
    j, clock = travelling
    now = int(clock["t"])
    store.put(GID, models.SK.proposal(now), {"proposalId": str(now), "member": "rohan", "status": "PENDING",
                                             "createdAt": now})
    out = alert(0.9)
    assert (out["level"], out["pendingExists"]) == ("WATCH", True)
    assert store.get(GID, models.SK.ALERT)["level"] == "ACT"
    assert alert(0.9, worst="meera")["level"] == "ACT"                     # another member: may get their own


def test_recent_rejection_cools_down_act(travelling):
    j, clock = travelling
    now = int(clock["t"])
    store.put(GID, models.SK.proposal(now), {"proposalId": str(now), "member": "rohan", "status": "REJECTED",
                                             "createdAt": now})
    clock["t"] += 20 * 60
    assert alert(0.9)["level"] == "WATCH"
    clock["t"] += 30 * 60
    out = alert(0.9)
    assert out["level"] == "ACT" and out["pendingExists"] is False
    assert store.get(GID, models.SK.ALERT)["sentAt"] == int(clock["t"])


def test_urgent_when_backup_about_to_leave(travelling):
    assert alert(0.45, closes=60)["level"] == "ACT"                        # p > 0.4 and fallback closes in < 90 min
    assert alert(0.45, closes=None)["level"] == "ACT"                      # hysteresis: stays ACT above 0.45


def test_fog_clears_after_rohan_stays(travelling):
    """ACT -> he rejects (stays) -> fog clears: no warning email on the way down, `improved` once back to WATCH."""
    j, clock = travelling
    assert alert(0.8)["level"] == "ACT"
    now = int(clock["t"])
    store.put(GID, models.SK.proposal(now), {"proposalId": str(now), "member": "rohan", "status": "REJECTED",
                                             "createdAt": now})
    clock["t"] += 60 * 60
    down = alert(0.35)                                                     # stored ACT -> HEADS_UP
    assert store.get(GID, models.SK.ALERT)["level"] == "HEADS_UP"
    assert (down["level"], down["improved"]) == ("WATCH", False)          # nothing sent
    clock["t"] += 15 * 60
    clear = alert(0.1)
    assert (clear["level"], clear["improved"]) == ("WATCH", True)         # all clear
    assert alert(0.1)["improved"] is False                                 # only once


def test_no_all_clear_if_nothing_was_ever_sent(travelling):
    assert alert(0.1)["improved"] is False


# ------------------------------------------------------------------ replan: propose
def assess_at(clock, t, delay_min, sd_min=20):
    set_estimator("rohan", delay_min, sd_min, t)
    clock["t"] = t
    return handlers.assess_risk(handlers.estimate({"groupId": GID}, None), None)


def test_propose_dense_fog_offers_vadodara_flight_first(fog_data, story_times):
    j, clock = fog_data
    set_target(j["scheduledArrive"] + 120 * 60)
    others_arrived()
    state = assess_at(clock, story_times["near_kota"], 190)
    out = handlers.replan({"action": "propose", "groupId": GID, "assessmentId": state["assessmentId"]}, None)
    assert out["hasProposal"] is True
    p = store.get(GID, models.SK.proposal(int(out["proposalId"])))
    first = p["alternatives"][0]
    assert first["kind"] == "reroute" and first["via"] == "BRC"
    assert [s["mode"] for s in first["segments"]] == ["train", "flight"] and first["segments"][1]["from"] == "BDQ"
    assert first["needsConcession"] == "modes+flight"
    assert (p["type"], p["status"], p["chosenIndex"], p["member"], p["option"]) == ("reroute", "PENDING", None, "rohan", None)
    assert 1 <= len(p["alternatives"]) <= 2 and all(a["kind"] != "stay" for a in p["alternatives"])
    if len(p["alternatives"]) == 2:                              # a real choice, not two Vadodara flights
        second = p["alternatives"][1]
        assert not (second["kind"] == "reroute" and second["via"] == "BRC")
    assert p["ttl"] > store.now()


def test_propose_clear_weather_no_proposal(fog_data, story_times):
    j, clock = fog_data
    set_target(j["scheduledArrive"] + 5 * 3600)
    others_arrived()
    state = assess_at(clock, story_times["just_left"], 40, 10)
    out = handlers.replan({"action": "propose", "groupId": GID, "assessmentId": state["assessmentId"]}, None)
    assert out == {"proposalId": None, "hasProposal": False}
    assert store.query(GID, "PROPOSAL#") == []


def test_propose_cancelled_uses_stored_plan_b(fog_data, story_times):
    j, clock = fog_data
    t = story_times["just_left"]
    backup = {"optionId": "DEL-flight-22-1", "origin": "DEL", "destination": "GOA", "mode": "flight",
              "depart": t + 4 * 3600, "arrive": t + 7 * 3600, "price": 6400, "seatsLeft": 3,
              "risk": {"mu": 2.8, "sigma": 0.8, "pCancel": 0.02, "fogExposure": 0.4}, "needsConcession": "modes+flight"}
    locked = store.get(GID, models.SK.LOCKED_PLAN)
    store.put(GID, models.SK.LOCKED_PLAN, {**travel_steps._data(locked), "backups": {"rohan": backup}})
    signal("rohan", t - 60, type="cancelled")
    clock["t"] = t
    state = handlers.assess_risk(handlers.estimate({"groupId": GID}, None), None)
    assert state["worstMember"] == "rohan" and state["pMissWorst"] == 1.0
    out = handlers.replan({"action": "propose", "groupId": GID, "assessmentId": state["assessmentId"]}, None)
    alt = store.get(GID, models.SK.proposal(int(out["proposalId"])))["alternatives"][0]
    assert alt["kind"] == "planB" and alt["segments"][0]["depart"] == backup["depart"]
    assert alt["needsConcession"] == "modes+flight"


def test_pick_alternatives_diversifies_same_hub():
    alt = lambda kind, via, score: {"kind": kind, "via": via, "score": score}  # noqa: E731
    alts = [alt("reroute", "BRC", 1.0), alt("reroute", "BRC", 1.05), alt("reroute", "PNVL", 1.1),
            alt("stay", None, 1.4), alt("shiftMeetup", None, 1.9)]
    assert [(a["via"], a["score"]) for a in travel_steps.pick_alternatives(alts)] == [("BRC", 1.0), ("PNVL", 1.1)]
    assert travel_steps.pick_alternatives([alt("stay", None, 1.0), alt("reroute", "BRC", 0.98)]) == []  # < margin
    only_brc = [alt("reroute", "BRC", 1.0), alt("reroute", "BRC", 1.05), alt("stay", None, 1.4)]
    assert len(travel_steps.pick_alternatives(only_brc)) == 2


# ------------------------------------------------------------------ replan: request_confirmation
@pytest.fixture
def inboxes(ddb_table, monkeypatch):
    """SNS topic + one SQS queue per subscriber, with the contract §7.5 filter policies (moto)."""
    region = os.environ["AWS_DEFAULT_REGION"]
    sns, sqs = boto3.client("sns", region_name=region), boto3.client("sqs", region_name=region)
    topic = sns.create_topic(Name="alerts")["TopicArn"]
    monkeypatch.setenv("ALERTS_TOPIC_ARN", topic)
    queues = {}
    for who, audience in (("arjun", ["group", "arjun"]), ("rohan", ["group", "rohan"]), ("organiser", ["group", "organiser"])):
        url = sqs.create_queue(QueueName=f"inbox-{who}")["QueueUrl"]
        arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=arn, Attributes={
            "FilterPolicy": json.dumps({"groupId": [GID], "audience": audience}), "RawMessageDelivery": "true"})
        queues[who] = url

    def read(who):
        msgs = sqs.receive_message(QueueUrl=queues[who], MaxNumberOfMessages=10).get("Messages", [])
        return [m["Body"] for m in msgs]
    return read


def pending_proposal(alternatives, status="PENDING", chosen=None):
    now = int(store.now())
    store.put(GID, models.SK.proposal(now), {
        "proposalId": str(now), "type": alternatives[0]["kind"], "member": "rohan", "option": None,
        "newTargetEpoch": None, "status": status, "confirmId": None, "message": None, "createdAt": now,
        "alternatives": alternatives, "chosenIndex": chosen})
    return str(now)


def flight_alt(options, j):
    o = next(o for o in options if o["origin"] == "BDQ" and o["mode"] == "flight" and o["depart"] > j["depart"])
    seg = lambda mode, frm, to, dep, arr, price: {"mode": mode, "from": frm, "to": to, "depart": dep, "arrive": arr,  # noqa
                                                  "price": price, "risk": o["risk"], "label": ""}
    return {"kind": "reroute", "via": "BRC", "segments": [seg("train", "DEL", "BRC", j["depart"], o["depart"] - 4 * 3600, 0),
                                                          seg("flight", "BDQ", "GOA", o["depart"], o["arrive"], o["price"])],
            "arriveEpoch": o["arrive"], "extraCost": o["price"], "pOnTime": 0.86, "needsConcession": "modes+flight",
            "newTargetEpoch": None, "score": 1.19, "summary": "Get off at Vadodara, fly, reach Goa"}, o


def shift_alt(target):
    return {"kind": "shiftMeetup", "via": None, "segments": [], "arriveEpoch": target, "extraCost": 0, "pOnTime": 0.7,
            "needsConcession": None, "newTargetEpoch": target + 3600, "score": 1.5, "summary": "Meet an hour later"}


def test_request_confirmation_writes_confirm_and_emails_both_audiences(travelling, options, inboxes):
    j, clock = travelling
    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.META}, UpdateExpression="SET apiBaseUrl = :u",
                              ExpressionAttributeValues={":u": "https://api.example/prod"})
    pid = pending_proposal([flight_alt(options, j)[0], shift_alt(j["scheduledArrive"])])
    out = handlers.replan({"action": "request_confirmation", "groupId": GID, "proposalId": pid, "taskToken": "tok-123",
                           "message": {"subject": "Rohan is late", "text": "Group text"}}, None)  # agent gave no traveller text
    cid = out["confirmId"]
    assert store.get(GID, models.SK.confirm(cid))["taskToken"] == "tok-123"
    p = store.get(GID, models.SK.proposal(int(pid)))
    assert p["confirmId"] == cid and p["message"]["subject"] == "Rohan is late"
    assert set(p["message"]) == {"subject", "text", "travellerSubject", "travellerText"}        # template filled in

    arjun, rohan, organiser = inboxes("arjun"), inboxes("rohan"), inboxes("organiser")
    assert arjun == ["Group text"] and organiser == ["Group text"]                            # group copy, no links
    assert len(rohan) == 2 and "Group text" in rohan
    traveller = next(b for b in rohan if b != "Group text")
    base = f"https://api.example/prod/confirm?g={GID}&c={cid}"
    for link in (f"{base}&a=yes&i=0", f"{base}&a=yes&i=1", f"{base}&a=no"):
        assert link in traveller


def test_fallback_message_uses_only_proposal_numbers(travelling, options):
    j, _ = travelling
    alt, o = flight_alt(options, j)
    msg = travel_steps.fallback_message({"alternatives": [alt]}, "Rohan")
    assert "86% on time" in msg["text"] and f"₹{o['price']:,}" in msg["travellerText"]
    assert "modes+flight" in msg["travellerText"] and all(len(v) <= 600 for v in msg.values())


# ------------------------------------------------------------------ replan: apply
def test_apply_only_when_accepted_then_reroute_idempotent(travelling, options):
    j, clock = travelling
    alt, o = flight_alt(options, j)
    pid = pending_proposal([alt])
    assert handlers.replan({"action": "apply", "groupId": GID, "proposalId": pid}, None)["applied"] is False
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "PLANNED"

    store.table().update_item(Key={"PK": store.pk(GID), "SK": models.SK.proposal(int(pid))},
                              UpdateExpression="SET #s = :a, chosenIndex = :i", ExpressionAttributeNames={"#s": "status"},
                              ExpressionAttributeValues={":a": "ACCEPTED", ":i": 0})
    out = handlers.replan({"action": "apply", "groupId": GID, "proposalId": pid}, None)
    nj = store.get(GID, models.SK.journey("rohan"))
    assert out == {"applied": True, "kind": "reroute"}
    assert (nj["status"], nj["optionId"], nj["mode"], nj["origin"], nj["scheduledArrive"]) == \
        ("REPLANNED", o["optionId"], "flight", "BDQ", o["arrive"])
    assert nj["estimator"]["t"] == store.now() and nj["bookedOptionId"] is None
    assert set(nj) - {"PK", "SK"} == set(j) - {"PK", "SK"}                                    # still a contract Journey
    again = handlers.replan({"action": "apply", "groupId": GID, "proposalId": pid}, None)
    assert again["alreadyApplied"] is True


def test_apply_chosen_index_one_shifts_meetup(travelling, options):
    j, clock = travelling
    target = store.get(GID, models.SK.META)["meetupTargetEpoch"]
    shift = shift_alt(target)
    pid = pending_proposal([flight_alt(options, j)[0], shift], status="ACCEPTED", chosen=1)
    assert handlers.replan({"action": "apply", "groupId": GID, "proposalId": pid}, None)["kind"] == "shiftMeetup"
    assert store.get(GID, models.SK.META)["meetupTargetEpoch"] == shift["newTargetEpoch"]
    assert store.get(GID, models.SK.journey("rohan"))["status"] == "PLANNED"                  # journey untouched


def test_apply_legacy_planb_with_option(travelling, options):
    j, clock = travelling
    o = next(x for x in options if x["origin"] == "DEL" and x["mode"] == "flight")
    now = int(store.now())
    store.put(GID, models.SK.proposal(now), {"proposalId": str(now), "type": "planB", "member": "rohan", "option": o,
                                             "newTargetEpoch": None, "status": "ACCEPTED", "createdAt": now})
    handlers.replan({"action": "apply", "groupId": GID, "proposalId": str(now)}, None)
    nj = store.get(GID, models.SK.journey("rohan"))
    assert (nj["status"], nj["optionId"], nj["scheduledArrive"]) == ("REPLANNED", o["optionId"], o["arrive"])


# ------------------------------------------------------------------ monitor.asl.json
MONITOR_ASL = os.path.join(os.path.dirname(__file__), "..", "..", "statemachines", "monitor.asl.json")
TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "..", "template.yaml")


def _walk(states):
    for name, st in states.items():
        yield name, st
        for br in st.get("Branches", []):
            yield from _walk(br["States"])


def test_monitor_asl_structure():
    import re
    with open(MONITOR_ASL, encoding="utf-8") as f:
        raw = f.read()
    states = json.loads(raw)["States"]
    names = set(states)
    for name, st in _walk(states):
        targets = [st.get("Next"), st.get("Default")] + [c.get("Next") for c in st.get("Choices", [])] + \
                  [c.get("Next") for c in st.get("Catch", [])]
        assert all(t in names for t in targets if t), name
        if st.get("Resource") == "arn:aws:states:::sns:publish":                 # contract §7.5
            assert set(st["Parameters"]["MessageAttributes"]) == {"groupId", "audience"}, name
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    block = tpl[tpl.index("MonitorStateMachine:"):]
    subs = block[block.index("DefinitionSubstitutions:"):block.index("Logging:")]
    for var in set(re.findall(r"\$\{(\w+)\}", raw)):
        assert f"{var}:" in subs, var
    rc = states["RequestConfirmation"]
    assert rc["Catch"][0] == {**rc["Catch"][0], "ErrorEquals": ["States.Timeout"], "Next": "MarkProposalExpired"}
    assert states["MarkProposalExpired"]["Next"] == "Escalate"
    assert states["RouteByLevel"]["Choices"][0] == {"Variable": "$.pendingExists", "BooleanEquals": True,
                                                    "Next": "CheckArrival"}
    assert states["MarkComplete"]["Parameters"]["ExpressionAttributeValues"][":s"] == {"S": "ARRIVED"}
    assert "Catch" in states["ApplyPlan"]


def test_demo_signal_gap_lets_an_official_reading_move_a_confident_estimate():
    """Live E2E: 121 +- 4 min estimate, official 290 min a few seconds later. Live mode (no gap) barely moves;
    demo mode treats it as one monitor interval later in fog and follows the official reading."""
    st = {"delayMean": 121 * 60, "delayVar": (4 * 60) ** 2, "t": 1000}
    sig = [{"type": "official", "source": "official", "ts": 1005, "delaySec": 290 * 60}]
    live, _ = travel_steps.apply_signals(st, sig, fog=0.95, gate=False)
    demo, _ = travel_steps.apply_signals(st, sig, fog=0.95, gate=False, min_gap=travel_steps.DEMO_SIGNAL_GAP_SEC)
    assert live["delayMean"] < 150 * 60 < 240 * 60 < demo["delayMean"] < 290 * 60
    assert demo["t"] == live["t"] == 1005                                   # the stored clock is the real one


def test_pick_alternatives_keeps_a_costly_rescue():
    """Live E2E numbers: the Vadodara flight takes Rohan from 23% to 99% on time but costs Rs 5,240 on a Rs 3,000
    budget, so its score beats stay by only 0.043 (< PROPOSE_MARGIN). It must still be proposed."""
    alt = lambda kind, via, score, p: {"kind": kind, "via": via, "score": score, "pOnTime": p}  # noqa: E731
    alts = [alt("reroute", "BRC", 1.156, 0.993), alt("stay", None, 1.199, 0.225), alt("shiftMeetup", None, 1.522, 0.565)]
    picked = travel_steps.pick_alternatives(alts)
    assert [a["kind"] for a in picked] == ["reroute", "shiftMeetup"]          # +0.77 and +0.34 on-time
    small = [alt("reroute", "BRC", 1.18, 0.40), alt("stay", None, 1.199, 0.225)]
    assert travel_steps.pick_alternatives(small) == []                      # +0.175 and < margin: just alert
