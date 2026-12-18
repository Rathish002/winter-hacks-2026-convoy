import type { AlertLevel, GroupStatus, JourneyStatus, MemberStatus } from "@contracts/types";

type AnyStatus = GroupStatus | MemberStatus | JourneyStatus | AlertLevel | string;

function toneForStatus(status: AnyStatus): "ice" | "green" | "amber" | "red" {
  switch (status) {
    case "SUBMITTED":
    case "PLANS_READY":
    case "LOCKED":
    case "ARRIVED":
    case "BOOKED":
    case "REPLANNED":
      return "green";
    case "NEEDS_INFO":
    case "PLANNING":
    case "STALE_PLANS":
    case "HEADS_UP":
    case "TRAVELLING":
      return "amber";
    case "PLANNING_FAILED":
    case "ACT":
    case "CANCELLED":
      return "red";
    default:
      return "ice";
  }
}

interface StatusPillProps {
  status: AnyStatus;
}

export function StatusPill({ status }: StatusPillProps) {
  const tone = toneForStatus(status);
  return <span className={`pill pill-${tone}`}>{status.replace(/_/g, " ")}</span>;
}
