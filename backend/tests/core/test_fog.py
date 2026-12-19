"""R3+ fog sources: demo windows, METAR / Open-Meteo / baseline fall-through, DynamoDB cache, hubs.json loading.
No network: live sources use an injected fake http_get."""
import json
import os
from datetime import datetime

import boto3
import pytest

import fog
from fog import IST

REPO_FIXTURES = os.path.join(os.path.dirname(__file__), "..", "..", "..", "shared", "contracts", "fixtures")


def ist(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=IST).timestamp())


@pytest.fixture
def del_hubs(hubs_doc):
    return hubs_doc["routes"]["DEL-train"]


@pytest.fixture
def baseline(hubs_doc):
    return hubs_doc["fogNightBaseline"]


@pytest.fixture
def bucket(ddb_table, hubs_doc):
    """Moto S3 bucket with hubs.json + fog_scenario.json (inside ddb_table's mock_aws context)."""
    s3 = boto3.client("s3", region_name=os.environ["AWS_DEFAULT_REGION"])
    s3.create_bucket(Bucket=os.environ["DATA_BUCKET"],
                     CreateBucketConfiguration={"LocationConstraint": os.environ["AWS_DEFAULT_REGION"]})
    with open(os.path.join(REPO_FIXTURES, "fog_scenario.json"), encoding="utf-8") as f:
        s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/fog_scenario.json", Body=f.read())
    s3.put_object(Bucket=os.environ["DATA_BUCKET"], Key="data/hubs.json", Body=json.dumps(hubs_doc))
    fog._hubs_cache = fog._scenario_cache = None
    yield s3
    fog._hubs_cache = fog._scenario_cache = None


class FakeHttp:
    """Records URLs; answers METAR and Open-Meteo requests from canned data, or raises."""

    def __init__(self, metar=None, om_vis=None, fail=False):
        self.calls, self.metar, self.om_vis, self.fail = [], metar or [], om_vis, fail

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise TimeoutError("simulated 4 s timeout")
        if "aviationweather" in url:
            return self.metar
        n = url.split("latitude=")[1].split("&")[0].count(",") + 1
        start = ist(2026, 12, 22, 0)
        loc = {"hourly": {"time": [start + i * 3600 for i in range(48)], "visibility": [self.om_vis] * 48}}
        return [loc] * n if n > 1 else loc


# ---------------------------------------------------------------- pure helpers
@pytest.mark.parametrize("visib,metres", [(10, 16093.44), ("10+", 16093.44), ("1/2", 804.672),
                                          ("1 1/2", 2414.016), (0.25, 402.336), (None, None), ("M", None)])
def test_parse_metar_visibility(visib, metres):
    got = fog.parse_metar_visibility_m(visib)
    assert got == pytest.approx(metres) if metres is not None else got is None


def test_baseline_uses_zone_and_ist_hour(del_hubs, baseline):
    kota = next(h for h in del_hubs if h["code"] == "KOTA")
    night = fog.baseline_fog(kota, ist(2026, 12, 22, 4), baseline)
    noon = fog.baseline_fog(kota, ist(2026, 12, 22, 13), baseline)
    zone = baseline["fogZoneFactor"][kota["fogZone"]]
    assert night == pytest.approx(zone * 1.0) and noon == pytest.approx(zone * 0.05)


def test_route_hubs(hubs_doc):
    codes = [h["code"] for h in fog.route_hubs(hubs_doc, {"origin": "DEL", "mode": "train"})]
    assert {"KOTA", "BRC"} <= set(codes)
    assert fog.route_hubs(hubs_doc, {"origin": "BLR", "mode": "bus"}) == []


# ---------------------------------------------------------------- demo
def test_demo_windows_from_s3(bucket, del_hubs):
    fog_at = fog.make_fog_at("demo", del_hubs, now=ist(2026, 12, 21, 22))
    assert fog_at("KOTA", ist(2026, 12, 22, 4)) == (0.95, "demo")
    assert fog_at("KOTA", ist(2026, 12, 22, 10)) == (0.0, "demo")        # after 09:30
    assert fog_at("BRC", ist(2026, 12, 23, 5)) == (0.7, "demo")          # windows repeat every day
    f, src = fog_at("NOPE", ist(2026, 12, 22, 4))
    assert src == "baseline"


def test_demo_without_scenario_falls_back_to_live(ddb_table, del_hubs, baseline):
    http = FakeHttp(fail=True)
    fog._scenario_cache = None
    fog_at = fog.make_fog_at("demo", del_hubs, now=ist(2026, 12, 21, 22), baseline=baseline, http_get=http)
    assert fog_at("KOTA", ist(2026, 12, 22, 4))[1] == "baseline"
    fog._scenario_cache = None


# ---------------------------------------------------------------- live
def test_live_metar_near_now(ddb_table, del_hubs, baseline):
    now = ist(2026, 12, 22, 2)
    icao = next(h for h in del_hubs if h.get("metarIcao"))
    http = FakeHttp(metar=[{"icaoId": icao["metarIcao"], "visib": 0.125}])     # ~200 m -> dense
    fog_at = fog.make_fog_at("live", del_hubs, now=now, baseline=baseline, http_get=http)
    f, src = fog_at(icao["code"], now + 3600)
    assert src == "metar" and f == pytest.approx(1.0, abs=0.01)


def test_live_openmeteo_beyond_two_hours_one_batched_call(ddb_table, del_hubs, baseline):
    now = ist(2026, 12, 22, 0)
    http = FakeHttp(om_vis=1100.0)                                             # -> fog 0.5
    fog_at = fog.make_fog_at("live", del_hubs, now=now, baseline=baseline, http_get=http)
    results = [fog_at(h["code"], now + 6 * 3600 + 900) for h in del_hubs]
    assert all(r == (0.5, "forecast") for r in results)
    om_calls = [u for u in http.calls if "open-meteo" in u]
    assert len(om_calls) == 1 and "timezone=Asia%2FKolkata" in om_calls[0] and "forecast_days=2" in om_calls[0]


def test_live_failure_falls_to_baseline(ddb_table, del_hubs, baseline):
    now = ist(2026, 12, 22, 2)
    fog_at = fog.make_fog_at("live", del_hubs, now=now, baseline=baseline, http_get=FakeHttp(fail=True))
    kota = next(h for h in del_hubs if h["code"] == "KOTA")
    assert fog_at("KOTA", now + 3600) == (fog.baseline_fog(kota, now + 3600, baseline), "baseline")


def test_cache_shared_between_runs_in_same_hour(ddb_table, del_hubs, baseline):
    now = ist(2026, 12, 22, 0, 5)
    first = FakeHttp(om_vis=500.0)
    fog.make_fog_at("live", del_hubs, now=now, baseline=baseline, http_get=first)("KOTA", now + 5 * 3600)
    second = FakeHttp(fail=True)                                               # would fail if it were called
    f, src = fog.make_fog_at("live", del_hubs, now=now + 600, baseline=baseline, http_get=second)("KOTA", now + 5 * 3600)
    assert (f, src) == (pytest.approx(0.833, abs=0.001), "forecast") and second.calls == []
    item = ddb_table.get_item(Key=fog._cache_key(now))["Item"]
    assert "openmeteo" in item and item["ttl"] > now


def test_hubs_loaded_from_s3_and_cached(bucket, hubs_doc):
    assert fog.load_hubs()["routes"].keys() == hubs_doc["routes"].keys()
    bucket.delete_object(Bucket=os.environ["DATA_BUCKET"], Key="data/hubs.json")
    assert fog.load_hubs()["routes"]                                           # served from the container cache
