"""R2 planning pipeline tests: moto DynamoDB + S3, Open-Meteo monkeypatched (no network).
Runs the four handlers in the PlanningStateMachine order and checks the PLANSET against the contract fixtures."""
import copy
import json
import os
import re
from pathlib import Path

import boto3
import pytest

import handlers
import planning_steps
from converge_common import models, store

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "shared" / "contracts" / "fixtures"
ASL = REPO / "backend" / "statemachines" / "planning.asl.json"
TEMPLATE = REPO / "backend" / "template.yaml"
GID, RUN = "a1b2c3d4", "a1b2c3d4-1766300600"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def kind(v):
    """Type family for shape comparison (DynamoDB returns every number as Decimal -> float)."""
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    return type(v).__name__


@pytest.fixture
def seeded(ddb_table, options, group_fixture, monkeypatch):
    """META + six SUBMITTED members from fixtures/group.json, options.json in the (moto) data bucket."""
    s3 = boto3.client("s3", region_name=os.environ["AWS_DEFAULT_REGION"])
    s3.create_bucket(Bucket=os.environ["DATA_BUCKET"],
                     CreateBucketConfiguration={"LocationConstraint": os.environ["AWS_DEFAULT_REGION"]})
    s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/options.json", Body=json.dumps(options).encode())
    monkeypatch.setattr(store, "_options_cache", None)
    store.put(GID, models.SK.META, {**group_fixture["group"], "status": "PLANNING"})
    members = copy.deepcopy(group_fixture["membersFull"])
    for m in members:
        store.put(GID, models.SK.member(m["memberId"]), m)
    monkeypatch.setattr(planning_steps, "_fetch_min_visibility", lambda cities: {c: 10000 for c in cities})
    return members


def relax_sana(members):
    sana = next(m for m in members if m["memberId"] == "sana")
    sana["hard"]["noOvernight"] = False
    store.put(GID, models.SK.member("sana"), sana)


def run_pipeline():
    state = {"groupId": GID, "runId": RUN}
    state = handlers.load_options(state, None)
    state = handlers.weather_risk(state, None)
    state = handlers.optimize(state, None)
    if not state["feasible"]:
        state = handlers.negotiate(state, None)
    return state, store.get(GID, models.SK.planset(state["planSetId"]))


def assert_shape_matches(plan_set, expected):
    body = {k: v for k, v in plan_set.items() if k not in ("PK", "SK", "ttl")}
    assert set(body) == set(expected)
    assert {k: kind(v) for k, v in body.items()} == {k: kind(v) for k, v in expected.items()}
    json.dumps(body, allow_nan=False)


# ------------------------------------------------------------------ full pipeline
def test_infeasible_group_gets_offers(seeded):
    state, ps = run_pipeline()
    assert (state["feasible"], state["blocked"], state["planSetId"]) == (False, ["sana"], RUN)
    assert state["offerCount"] >= 1
    assert_shape_matches(ps, fixture("plans_infeasible")["planSet"])
    first = ps["offers"][0]
    assert set(first) == set(fixture("plans_infeasible")["planSet"]["offers"][0]) | {"concessions", "cost", "chipIn"}  # C3
    assert (first["member"], first["concession"], first["gain"]) == ("sana", "noOvernight", "unlocks a plan")
    assert first["concessions"] == [{"member": "sana", "concession": "noOvernight"}]
    assert "Sana" in ps["explanation"] and ps["explanationFallback"] is True


def test_feasible_group_gets_four_labelled_plans(seeded):
    relax_sana(seeded)
    state, ps = run_pipeline()
    assert state["feasible"] is True and "offerCount" not in state           # Negotiate skipped
    rungs = ps.pop("dayPlans")                                                  # C3 optional field (day ladder)
    assert rungs and all(r["plan"]["risk"]["pAllByTarget"] >= 0.5 for r in rungs)
    assert [r["score"] for r in rungs] == sorted((r["score"] for r in rungs), reverse=True)
    assert_shape_matches(ps, fixture("plans_ready")["planSet"])
    assert [p["label"] for p in ps["plans"]] == list(models.PLAN_LABELS)
    assert (ps["offers"], ps["weatherConfidence"], ps["planSetId"]) == ([], "live", RUN)


def test_state_carries_ids_not_option_lists(seeded):
    state, _ = run_pipeline()
    assert len(json.dumps(state)) < 2000                                        # far below the 256 KB limit
    assert "options" not in state and "plans" not in state


# ------------------------------------------------------------------ load_options
def test_load_options_filters_window_seats_and_origins(seeded, group_fixture):
    state = handlers.load_options({"groupId": GID, "runId": RUN}, None)
    opts = store.get(GID, models.SK.run_options(RUN))["options"]
    g = group_fixture["group"]
    origins = {m["origin"] for m in seeded}
    assert opts and all(g["arriveFromEpoch"] <= o["arrive"] <= g["arriveToEpoch"] for o in opts)
    assert all(o["seatsLeft"] > 0 and o["origin"] in origins for o in opts)       # no hub-airport flights
    assert state["memberCount"] == 6 and state["noOptions"] == ["sana"]


def test_load_options_needs_two_submitted_members(seeded):
    for m in seeded[1:]:
        store.put(GID, models.SK.member(m["memberId"]), {**m, "status": "INVITED"})
    with pytest.raises(ValueError, match="Need at least 2 submitted members"):
        handlers.load_options({"groupId": GID, "runId": RUN}, None)


# ------------------------------------------------------------------ weather_risk
def test_fog_mapping():
    assert planning_steps.fog_level(None) is None
    assert planning_steps.fog_level(200) == 1.0 and planning_steps.fog_level(2000) == 0.0
    r = planning_steps.adjust_risk({"mu": 3.0, "sigma": 0.9, "pCancel": 0.04, "fogExposure": 0.9}, 1.0)
    assert r["mu"] == pytest.approx(3.0 + 0.8 * 0.9) and r["pCancel"] == pytest.approx(0.12)
    assert planning_steps.adjust_risk({"mu": 3.0, "pCancel": 0.3, "fogExposure": 1}, 1.0)["pCancel"] == 0.5


def test_live_fog_raises_risk_once_even_if_retried(seeded, monkeypatch):
    monkeypatch.setattr(planning_steps, "_fetch_min_visibility",
                        lambda cities: {c: (200 if c == "DEL" else 10000) for c in cities})
    state = handlers.load_options({"groupId": GID, "runId": RUN}, None)
    before = {o["optionId"]: o["risk"]["mu"] for o in store.get(GID, models.SK.run_options(RUN))["options"]}
    out = handlers.weather_risk(state, None)
    again = handlers.weather_risk(state, None)                                   # Step Functions retry
    after = {o["optionId"]: o for o in store.get(GID, models.SK.run_options(RUN))["options"]}
    assert out["weatherConfidence"] == again["weatherConfidence"] == "live" and out["fogForecast"]["DEL"] == 1.0
    for oid, o in after.items():
        expected = before[oid] + (0.8 * o["risk"]["fogExposure"] if o["origin"] == "DEL" else 0)
        assert o["risk"]["mu"] == pytest.approx(expected, abs=1e-3)


def test_weather_failure_keeps_baseline(seeded, monkeypatch):
    monkeypatch.setattr(planning_steps, "_fetch_min_visibility", lambda cities: {c: None for c in cities})
    state = handlers.load_options({"groupId": GID, "runId": RUN}, None)
    before = store.get(GID, models.SK.run_options(RUN))["options"]
    out = handlers.weather_risk(state, None)
    assert out["weatherConfidence"] == "baseline"
    assert store.get(GID, models.SK.run_options(RUN))["options"] == before
    _, ps = (handlers.optimize(out, None), store.get(GID, models.SK.planset(RUN)))
    assert ps["weatherConfidence"] == "baseline"


def test_fetch_min_visibility_survives_network_errors(monkeypatch):
    def boom(*_a, **_k):
        raise OSError("no network")
    monkeypatch.setattr(planning_steps.urllib.request, "urlopen", boom)
    assert planning_steps._fetch_min_visibility(["DEL", "BOM", "XYZ"]) == {"DEL": None, "BOM": None, "XYZ": None}


# ------------------------------------------------------------------ state machine + template wiring
def test_asl_parses_and_substitutions_exist_in_template():
    text = ASL.read_text(encoding="utf-8")
    asl = json.loads(text)
    tpl = TEMPLATE.read_text(encoding="utf-8")
    block = tpl[tpl.index("PlanningStateMachine:"):]
    subs = block[block.index("DefinitionSubstitutions:"):block.index("Logging:")]
    for name in set(re.findall(r"\$\{(\w+)\}", text)):
        assert re.search(rf"^\s+{name}:", subs, re.M), f"${{{name}}} missing from DefinitionSubstitutions"
    assert asl["States"]["MarkPlanning"]["Parameters"]["UpdateExpression"] == "SET planningExecution = :e"
    failed = asl["States"]["MarkFailed"]["Parameters"]["ExpressionAttributeValues"][":e"]["S.$"]
    assert failed.startswith("States.Format(")
    assert asl["States"]["Mediate"]["Parameters"]["Payload"] == {"mode": "mediate", "groupId.$": "$.groupId",
                                                                 "planSetId.$": "$.planSetId"}


def test_every_core_handler_in_template_exists():
    tpl = TEMPLATE.read_text(encoding="utf-8")
    names = set(re.findall(r"Handler:\s*handlers\.(\w+)", tpl)) - {"handler"}    # AgentFunction is agents/handlers
    assert names and all(callable(getattr(handlers, n, None)) for n in names), names


def test_large_run_options_are_stored_gzipped_and_read_back(ddb_table, options, monkeypatch):
    big = options * 3                                                   # well above GZIP_OVER
    planning_steps.put_run_options(GID, RUN, {"options": big, "weatherConfidence": "live"})
    raw = store.table().get_item(Key={"PK": store.pk(GID), "SK": models.SK.run_options(RUN)})["Item"]
    assert "options" not in raw and "optionsGz" in raw and "ttl" in raw
    item = planning_steps.get_run_options(GID, RUN)
    assert item["options"] == big and item["weatherConfidence"] == "live"
    small = options[:5]                                                 # small runs keep the contract's plain form
    planning_steps.put_run_options(GID, RUN, {"options": small})
    assert store.get(GID, models.SK.run_options(RUN))["options"] == small
    assert planning_steps.get_run_options(GID, RUN)["options"] == small
