# Fixes for the future

Suggestions and fixes to come back to after the current work. Newest at the bottom.

| # | Date | Area | Fix |
|---|---|---|---|
| 1 | 2026-12-18 | Mock data / risk model | Make `fogExposure` real data instead of hard-coded values |

---

## 1. Make `fogExposure` real data

**Now:** `fogExposure` is a hard-coded, made-up constant per origin city in `tools/mockdata/make_mock_data.py`
(`DEL 0.9, CCU 0.5, HYD 0.2, MAA 0.15, BOM 0.1, BLR 0.1`). It drives each option's base `mu` and `pCancel`, and
`weather_risk` (`backend/src/core/handlers.py`) multiplies the live fog level by it. So the baseline risk of every journey
rests on a guess.

**Want:** derive `fogExposure` from real historical weather, e.g. the share of December hours with low visibility
(< 1 km) at each origin city (and ideally along the route), averaged over several past winters.

**Notes / ideas:**
- Candidate source: Open-Meteo historical data (already used live for the forecast). Check first that the historical
  API actually provides `visibility` for these cities; if not, look for another source (e.g. airport METAR archives).
- Compute it once offline in `tools/mockdata/` and store the result (e.g. in `shared/contracts/cities.json` or a data
  file), with the source and licence credited in README → Credits.
- Changing where the value comes from or adding a field to `cities.json` touches `shared/contracts/**`, so it needs a
  `contracts/*` branch approved by both Vimal and Rathish.
- Until then, keep saying in the writeup that fog exposure is mocked.

**Findings so far (2026-12-18):**
- Open-Meteo `archive-api` has no `visibility` (units come back `"undefined"`).
- Open-Meteo `historical-forecast-api` has `visibility`, but before late 2024 it is a constant 24140 m placeholder
  (every hour, Delhi Dec 2021-2023); only Dec 2025 has real values. One winter is too little.
- **Best source found:** airport METAR archive from Iowa Environmental Mesonet, e.g.
  `https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=VIDP&data=vsby&...` returns half-hourly
  visibility in miles (Delhi VIDP Dec 2023 shows 0.4-0.75 mi = real fog). Stations: VIDP DEL, VECC CCU, VABB BOM,
  VOBL BLR, VOHS HYD, VOMM MAA. Check IEM's attribution terms before using.
