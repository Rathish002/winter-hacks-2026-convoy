import { useEffect, useMemo } from "react";
import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { Circle, MapContainer, Marker, Polyline, Popup, TileLayer, Tooltip, useMap } from "react-leaflet";
import citiesData from "@contracts/cities.json";
import hubsData from "@contracts/hubs.json";
import type { FogPoint, Hub, LiveJourney, Mode } from "@contracts/types";
import { formatIstTime } from "../../utils/format";

interface TripMapProps {
  journeys: LiveJourney[];
  nowEpoch: number;
}

const SPEED_KMH: Record<Mode, number> = {
  flight: 600,
  train: 55,
  bus: 45,
};

const MODE_ICON: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

function riskColor(pMiss: number | null): string {
  if (pMiss === null || pMiss < 0.3) {
    return "#3C8D5A";
  }
  if (pMiss < 0.6) {
    return "#F2A93B";
  }
  return "#C8433A";
}

function fogColor(fog: number | null, fallbackZone: Hub["fogZone"]): string {
  if (fog !== null) {
    if (fog >= 0.8) {
      return "#C8433A";
    }
    if (fog >= 0.4) {
      return "#F2A93B";
    }
    return "#3C8D5A";
  }
  if (fallbackZone === "high") {
    return "#C8433A";
  }
  if (fallbackZone === "medium") {
    return "#F2A93B";
  }
  return "#3C8D5A";
}

/** A GPS fix newer than this is trusted as "where they are now"; older ones are drawn as "last seen". */
const GPS_FRESH_S = 60 * 60;

/** Point at fraction `frac` (0..1) of the path's length, so the estimate follows the route instead of a straight line. */
function pointAlong(path: Array<[number, number]>, frac: number): [number, number] {
  const seg = (a: [number, number], b: [number, number]) => Math.hypot(b[0] - a[0], (b[1] - a[1]) * Math.cos((a[0] * Math.PI) / 180));
  const lengths = path.slice(1).map((p, i) => seg(path[i], p));
  const total = lengths.reduce((sum, d) => sum + d, 0);
  let left = Math.max(0, Math.min(1, frac)) * total;
  for (let i = 0; i < lengths.length; i += 1) {
    if (left <= lengths[i] || i === lengths.length - 1) {
      const t = lengths[i] > 0 ? Math.min(1, left / lengths[i]) : 1;
      const [a, b] = [path[i], path[i + 1]];
      return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
    }
    left -= lengths[i];
  }
  return path[path.length - 1];
}

function minutesAgo(ts: number, nowEpoch: number): string {
  const min = Math.max(0, Math.round((nowEpoch - ts) / 60));
  return min < 1 ? "just now" : min < 60 ? `${min} min ago` : `${Math.floor(min / 60)} h ${min % 60} min ago`;
}

function makeDivIcon(html: string): L.DivIcon {
  return L.divIcon({
    html,
    className: "",
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function hubIcon(color: string): L.DivIcon {
  return L.divIcon({
    html: `<span class="map-pin-hub" style="display:block;background:${color}"></span>`,
    className: "",
    iconSize: [14, 14],
    iconAnchor: [7, 7],
    popupAnchor: [0, -8],
  });
}

function cityIcon(label: string, isGoa = false): L.DivIcon {
  return L.divIcon({
    html: `<span class="map-pin ${isGoa ? "map-pin-goa" : "map-pin-city"}">${label}</span>`,
    className: "",
    iconSize: [44, 22],
    iconAnchor: [22, -10],
  });
}

/** Real stops ahead (live mode: fogAhead carries name + position from routes.json), else the MOCK hubs.json route. */
function journeyHubs(j: LiveJourney): Hub[] {
  const real = (j.fogAhead ?? []).filter((fp) => fp.lat !== undefined && fp.lon !== undefined);
  if (real.length > 0) {
    return real.map((fp) => ({
      code: fp.hub,
      name: fp.name ?? fp.hub,
      lat: fp.lat as number,
      lon: fp.lon as number,
      progress: 0,
      airport: null,
      metarIcao: null,
      roadKmToGoa: 0,
      transferMinToAirport: null,
      fogZone: "low",
    }));
  }
  return routeHubsFor(j.origin, j.mode);
}

/** A journey's start: a home city (cities.json), or, after a reroute, the airport / station it now starts from
 * (e.g. BDQ = Vadodara airport, BRC = Vadodara Jn), found in hubs.json. */
function placeFor(code: string): { name: string; pos: [number, number] } | null {
  const city = (citiesData as Record<string, { name: string; lat: number; lon: number }>)[code];
  if (city) {
    return { name: city.name, pos: [city.lat, city.lon] };
  }
  for (const route of Object.values(hubsData.routes as Record<string, Hub[]>)) {
    const hub = route.find((h) => h.airport === code || h.code === code);
    if (hub) {
      const name = hub.name.replace(/\s+Jn$/i, "");
      return { name: hub.airport === code ? `${name} airport` : name, pos: [hub.lat, hub.lon] };
    }
  }
  return null;
}

function routeHubsFor(origin: string, mode: Mode): Hub[] {
  const key = `${origin}-${mode}`;
  const routes = hubsData.routes as Record<string, Hub[]>;
  return routes[key] ?? [];
}

function FitBounds({ coords }: { coords: Array<[number, number]> }) {
  const map = useMap();
  const key = coords.map(([lat, lon]) => `${lat.toFixed(2)},${lon.toFixed(2)}`).join("|");

  useEffect(() => {
    if (coords.length === 0) {
      return;
    }
    const bounds = L.latLngBounds(coords);
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 7 });
  }, [key, map, coords]);

  return null;
}

// Leaflet measures its container once; re-measure whenever the dashboard panel resizes.
function AutoResize() {
  const map = useMap();
  useEffect(() => {
    const el = map.getContainer();
    const observer = new ResizeObserver(() => map.invalidateSize());
    observer.observe(el);
    return () => observer.disconnect();
  }, [map]);
  return null;
}

export function TripMap({ journeys, nowEpoch }: TripMapProps) {
  const goa = citiesData.GOA;
  const goaPos: [number, number] = [goa.lat, goa.lon];

  const origins = useMemo(() => {
    const seen = new Set<string>();
    const list: Array<{ code: string; name: string; pos: [number, number] }> = [];
    for (const j of journeys) {
      if (seen.has(j.origin)) {
        continue;
      }
      seen.add(j.origin);
      const place = placeFor(j.origin);
      if (place) {
        list.push({ code: j.origin, ...place });
      }
    }
    return list;
  }, [journeys]);

  const boundCoords = useMemo<Array<[number, number]>>(
    () => [goaPos, ...origins.map((o) => o.pos)],
    [goaPos, origins]
  );

  return (
    <section className="card stack-sm trip-map-card">
      <div className="row-between">
        <h2 style={{ fontSize: "1.1rem" }}>Live route map</h2>
        <div className="map-legend" aria-label="Map legend">
          <span><i style={{ background: "#3C8D5A" }} /> on track / clear</span>
          <span><i style={{ background: "#F2A93B" }} /> watch / fog</span>
          <span><i style={{ background: "#C8433A" }} /> at risk / dense fog</span>
          <span><i className="legend-ring" /> ETA uncertainty</span>
          <span><i className="legend-gps" /> live GPS</span>
        </div>
      </div>

      <div className="trip-map-wrap">
        <MapContainer center={[21.0, 78.0]} zoom={5} scrollWheelZoom>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitBounds coords={boundCoords} />
          <AutoResize />

          {/* Destination: Goa */}
          <Marker position={goaPos} icon={cityIcon("GOA", true)}>
            <Popup>
              <strong>Goa</strong> (Meetup destination)
            </Popup>
          </Marker>

          {/* Origin cities */}
          {origins.map((o) => (
            <Marker key={o.code} position={o.pos} icon={cityIcon(o.code)}>
              <Popup>
                <strong>{o.name}</strong> ({o.code})
              </Popup>
            </Marker>
          ))}

          {/* Journeys: route polyline, hub markers coloured by fog, estimated position + uncertainty */}
          {journeys.map((j) => {
            const origin = placeFor(j.origin);
            if (!origin) {
              return null;
            }
            const originPos = origin.pos;
            const color = riskColor(j.pMiss);
            const hubs = journeyHubs(j);
            const fogByHub = new Map<string, FogPoint>((j.fogAhead ?? []).map((fp) => [fp.hub, fp]));
            const routePath: Array<[number, number]> = [
              originPos,
              ...hubs.map((h): [number, number] => [h.lat, h.lon]),
              goaPos,
            ];

            const hubMarkers = hubs.map((h) => {
              const fp = fogByHub.get(h.code) ?? null;
              const hColor = fogColor(fp ? fp.fog : null, h.fogZone);
              return (
                <Marker key={`${j.memberId}-hub-${h.code}`} position={[h.lat, h.lon]} icon={hubIcon(hColor)}>
                  <Popup>
                    <strong>{h.name}</strong> ({h.code})
                    {h.airport ? ` · Airport ${h.airport}` : ""}
                    <br />
                    {fp
                      ? `Fog: ${Math.round(fp.fog * 100)}% (${fp.source}) at ${formatIstTime(fp.at)} IST`
                      : `Baseline fog zone: ${h.fogZone}`}
                  </Popup>
                </Marker>
              );
            });

            if (j.status === "ARRIVED") {
              return (
                <span key={j.memberId}>
                  <Polyline
                    positions={routePath}
                    pathOptions={{ color: "#3C8D5A", weight: 2, dashArray: "6 6", opacity: 0.7 }}
                  />
                  {hubMarkers}
                  <Marker
                    position={goaPos}
                    icon={makeDivIcon('<span class="map-pin map-pin-arrived">✓</span>')}
                  >
                    <Tooltip>{j.name} arrived in Goa</Tooltip>
                  </Marker>
                </span>
              );
            }

            if (j.status === "CANCELLED") {
              return (
                <span key={j.memberId}>
                  <Polyline
                    positions={routePath}
                    pathOptions={{ color: "#C8433A", weight: 2, dashArray: "6 6", opacity: 0.5 }}
                  />
                  {hubMarkers}
                  <Marker
                    position={originPos}
                    icon={makeDivIcon('<span class="map-pin map-pin-cancelled">✕</span>')}
                  >
                    <Tooltip>{j.name} journey cancelled</Tooltip>
                  </Marker>
                </span>
              );
            }

            const delaySec = (j.estimate?.delayMin ?? 0) * 60;
            const denom = j.scheduledArrive + delaySec - j.depart;
            const rawProgress = denom > 0 ? (nowEpoch - j.depart) / denom : 0;
            const progress = Math.max(0, Math.min(1, rawProgress));
            // Timetable estimate. Live-mode routePath starts at the origin and lists only the stops still ahead,
            // so this is approximate; a fresh GPS fix (below) replaces it.
            const estPos = pointAlong(routePath, progress);
            const fix = j.lastFix ?? null;
            const fixFresh = fix !== null && nowEpoch - fix.ts <= GPS_FRESH_S;
            const fixPos: [number, number] | null = fix ? [fix.lat, fix.lon] : null;
            // Rerouted (e.g. stay on the train to Vadodara, then fly): the GPS fix is still on the old leg, so draw
            // the way from there to the new start, and don't show the fix with the new mode's icon.
            const toNewStart = j.status === "REPLANNED" && fix !== null && fix.ts < j.depart;
            const fixIcon = toNewStart ? "📍" : MODE_ICON[j.mode];

            const sdMin = j.forecast?.sdMin ?? j.estimate?.sdMin ?? 0;
            const radiusKm = Math.min((sdMin / 60) * SPEED_KMH[j.mode], 400);
            const pMissPct = j.pMiss !== null ? `${Math.round(j.pMiss * 100)}%` : "—";

            return (
              <span key={j.memberId}>
                <Polyline
                  positions={routePath}
                  pathOptions={{ color, weight: 2, dashArray: "6 6", opacity: 0.65 }}
                />
                {toNewStart && fixPos ? (
                  <Polyline positions={[fixPos, originPos]} pathOptions={{ color, weight: 3, opacity: 0.8 }}>
                    <Tooltip sticky>
                      {j.name}: on the way to {origin.name}, then {j.mode} at {formatIstTime(j.depart)} IST
                    </Tooltip>
                  </Polyline>
                ) : null}
                {hubMarkers}
                {!fixFresh && radiusKm > 0 ? (
                  <Circle
                    center={estPos}
                    radius={radiusKm * 1000}
                    pathOptions={{ color, fillColor: color, fillOpacity: 0.2, weight: 2 }}
                  />
                ) : null}
                <Marker
                  position={estPos}
                  opacity={fixFresh ? 0.4 : 1}
                  icon={makeDivIcon(
                    `<span class="map-pin map-pin-est" style="border-color:${color}">${MODE_ICON[j.mode]}</span>`
                  )}
                >
                  <Popup>
                    <strong>{j.name}</strong> ({j.origin} {j.mode}){fixFresh ? " · timetable estimate" : ""}
                    <br />
                    {j.etaEpoch ? `ETA ${formatIstTime(j.etaEpoch)} IST` : `Sched ${formatIstTime(j.scheduledArrive)} IST`}
                    <br />
                    Miss meetup risk: {pMissPct}
                    {radiusKm > 0 ? ` · ±${Math.round(radiusKm)} km` : ""}
                    {fix ? null : (
                      <>
                        <br />
                        <em>No GPS yet: position estimated from the timetable</em>
                      </>
                    )}
                  </Popup>
                </Marker>
                {fix && fixPos ? (
                  <Marker
                    position={fixPos}
                    zIndexOffset={1000}
                    icon={makeDivIcon(
                      `<span class="map-pin map-pin-gps${fixFresh ? "" : " is-stale"}">${fixIcon}</span>`
                    )}
                  >
                    <Tooltip direction="top" offset={[0, -14]}>
                      {j.name} · 📍 GPS {minutesAgo(fix.ts, nowEpoch)}
                    </Tooltip>
                    <Popup>
                      <strong>{j.name}</strong> ({j.origin} {j.mode})
                      <br />
                      {fixFresh ? "📍 Live GPS" : "📍 Last seen"} {minutesAgo(fix.ts, nowEpoch)} ({formatIstTime(fix.ts)} IST)
                      <br />
                      {fix.lat.toFixed(4)}, {fix.lon.toFixed(4)}
                      <br />
                      {j.etaEpoch ? `ETA ${formatIstTime(j.etaEpoch)} IST` : `Sched ${formatIstTime(j.scheduledArrive)} IST`}
                      {" · "}risk {pMissPct}
                    </Popup>
                  </Marker>
                ) : null}
              </span>
            );
          })}
        </MapContainer>
      </div>
    </section>
  );
}
