import type { Mode, Plan } from "@contracts/types";
import { formatIstAxis, formatIstTime } from "../../utils/format";

interface PlanTimelineProps {
  plan: Plan;
  memberNames: Map<string, string>;
}

const MODE_COLORS: Record<Mode, string> = {
  flight: "#1F4E79",
  train: "#D98A1A",
  bus: "#3C8D5A",
};

const MODE_ICONS: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

export function PlanTimeline({ plan, memberNames }: PlanTimelineProps) {
  const entries = Object.entries(plan.legs).sort((a, b) => a[1].depart - b[1].depart);
  if (entries.length === 0) {
    return null;
  }

  const minDepart = Math.min(...entries.map(([, leg]) => leg.depart));
  const maxArrive = Math.max(...entries.map(([, leg]) => leg.arrive), plan.target);
  const rawSpan = Math.max(maxArrive - minDepart, 3600);
  const pad = Math.round(rawSpan * 0.05);
  const domainStart = minDepart - pad;
  const domainEnd = maxArrive + pad;
  const domainSpan = Math.max(domainEnd - domainStart, 1);

  const width = 640;
  const leftPad = 76;
  const rightPad = 76;
  const topPad = 32;
  const rowHeight = 32;
  const bottomPad = 42;
  const plotWidth = width - leftPad - rightPad;
  const plotHeight = entries.length * rowHeight;
  const height = topPad + plotHeight + bottomPad;

  const xFor = (epoch: number) => leftPad + ((epoch - domainStart) / domainSpan) * plotWidth;

  const winX1 = xFor(plan.window.start);
  const winX2 = xFor(plan.window.end);
  const targetX = xFor(plan.target);

  const tickCount = 4;
  const ticks = Array.from({ length: tickCount + 1 }, (_, i) =>
    Math.round(domainStart + (domainSpan * i) / tickCount)
  );

  return (
    <div className="stack-sm">
      <div className="row-between">
        <h3 style={{ fontSize: "0.98rem" }}>Arrival timeline (IST)</h3>
        <span className="muted" style={{ fontSize: "0.8rem" }}>
          ✈ Flight · 🚆 Train · 🚌 Bus · Shaded = arrival window
        </span>
      </div>

      <div className="timeline-scroll">
        <svg
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`Travel timeline for ${plan.label} plan`}
        >
          {/* Arrival window band */}
          <rect
            x={winX1}
            y={topPad - 4}
            width={Math.max(winX2 - winX1, 4)}
            height={plotHeight + 8}
            fill="#1F4E79"
            fillOpacity={0.12}
          />
          <text x={winX1 + 2} y={14} fontSize={10} fill="#1F4E79" fontWeight={600}>
            Window
          </text>

          {/* Grid ticks */}
          {ticks.map((tick) => {
            const tx = xFor(tick);
            return (
              <g key={tick}>
                <line
                  x1={tx}
                  y1={topPad}
                  x2={tx}
                  y2={topPad + plotHeight}
                  stroke="#CBD6E4"
                  strokeDasharray="2 3"
                />
                <text
                  x={tx}
                  y={topPad + plotHeight + 18}
                  textAnchor="middle"
                  fontSize={10}
                  fill="#52637A"
                >
                  {formatIstAxis(tick)}
                </text>
              </g>
            );
          })}

          {/* Meetup target vertical line */}
          <line
            x1={targetX}
            y1={topPad - 8}
            x2={targetX}
            y2={topPad + plotHeight + 4}
            stroke="#C8433A"
            strokeWidth={2}
            strokeDasharray="4 3"
          />
          <text
            x={Math.min(targetX + 4, width - 85)}
            y={24}
            fontSize={10}
            fill="#C8433A"
            fontWeight={700}
          >
            Target {formatIstTime(plan.target)}
          </text>

          {/* Member bars */}
          {entries.map(([memberId, leg], idx) => {
            const y = topPad + idx * rowHeight + 6;
            const barH = 18;
            const x1 = xFor(leg.depart);
            const x2 = xFor(leg.arrive);
            const barW = Math.max(x2 - x1, 6);
            const name = memberNames.get(memberId) ?? memberId;

            return (
              <g key={memberId}>
                <text
                  x={leftPad - 8}
                  y={y + 13}
                  textAnchor="end"
                  fontSize={12}
                  fontWeight={600}
                  fill="#132235"
                >
                  {name.slice(0, 12)}
                </text>
                <rect
                  x={x1}
                  y={y}
                  width={barW}
                  height={barH}
                  rx={4}
                  fill={MODE_COLORS[leg.mode]}
                >
                  <title>{`${name}: ${leg.origin} ${leg.mode} (${formatIstAxis(leg.depart)} → ${formatIstAxis(leg.arrive)})`}</title>
                </rect>
                <text
                  x={x2 + 6}
                  y={y + 13}
                  fontSize={11}
                  fill="#52637A"
                  style={{ paintOrder: "stroke", stroke: "#F5F8FC", strokeWidth: 3 }}
                >
                  {MODE_ICONS[leg.mode]} {formatIstTime(leg.arrive)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
