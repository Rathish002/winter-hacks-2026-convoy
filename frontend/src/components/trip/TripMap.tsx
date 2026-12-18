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
      const city = citiesData[j.origin];
      if (city) {
        list.push({ code: j.origin, name: city.name, pos: [city.lat, city.lon] });
      }
    }
    return list;
  }, [journeys]);

  const boundCoords = useMemo<Array<[number, number]>>(
    () => [goaPos, ...origins.map((o) => o.pos)],
    [goaPos, origins]
  );

  return (
    <section className="card stack-sm">
      <div className="row-between">
        <h2 style={{ fontSize: "1.1rem" }}>Live route map</h2>
        <span className="muted" style={{ fontSize: "0.82rem" }}>
          Shaded circle = ETA uncertainty · Dots = route hubs
        </span>
      </div>

      <div className="trip-map-wrap">
        <MapContainer center={[21.0, 78.0]} zoom={5} scrollWheelZoom={false}>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitBounds coords={boundCoords} />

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
            const origin = citiesData[j.origin];
            if (!origin) {
              return null;
            }
            const originPos: [number, number] = [origin.lat, origin.lon];
            const color = riskColor(j.pMiss);
            const hubs = routeHubsFor(j.origin, j.mode);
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
            const estPos: [number, number] = [
              origin.lat + (goa.lat - origin.lat) * progress,
              origin.lon + (goa.lon - origin.lon) * progress,
            ];

            const sdMin = j.forecast?.sdMin ?? j.estimate?.sdMin ?? 0;
            const radiusKm = Math.min((sdMin / 60) * SPEED_KMH[j.mode], 400);
            const pMissPct = j.pMiss !== null ? `${Math.round(j.pMiss * 100)}%` : "—";

            return (
              <span key={j.memberId}>
                <Polyline
                  positions={routePath}
                  pathOptions={{ color, weight: 2, dashArray: "6 6", opacity: 0.65 }}
                />
                {hubMarkers}
                {radiusKm > 0 ? (
                  <Circle
                    center={estPos}
                    radius={radiusKm * 1000}
                    pathOptions={{ color, fillColor: color, fillOpacity: 0.2, weight: 2 }}
                  />
                ) : null}
                <Marker
                  position={estPos}
                  icon={makeDivIcon(
                    `<span class="map-pin map-pin-est" style="border-color:${color}">${MODE_ICON[j.mode]}</span>`
                  )}
                >
                  <Popup>
                    <strong>{j.name}</strong> ({j.origin} {j.mode})
                    <br />
                    {j.etaEpoch ? `ETA ${formatIstTime(j.etaEpoch)} IST` : `Sched ${formatIstTime(j.scheduledArrive)} IST`}
                    <br />
                    Miss meetup risk: {pMissPct}
                    {radiusKm > 0 ? ` · ±${Math.round(radiusKm)} km` : ""}
                  </Popup>
                </Marker>
              </span>
            );
          })}
        </MapContainer>
      </div>
    </section>
  );
}
