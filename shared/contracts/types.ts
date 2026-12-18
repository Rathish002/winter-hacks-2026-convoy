// Converge contracts v1.1 — mirrors shared/contracts/CONTRACTS.md. Do not edit without a contracts/* PR.
// Times are epoch seconds (UTC); money is integer INR; durations are seconds unless named *Min.

export type CityCode = "DEL" | "CCU" | "BOM" | "BLR" | "HYD" | "MAA";
export type Mode = "flight" | "train" | "bus";
export type Relaxation = "noOvernight" | "budget+15%" | "modes+flight" | "modes+bus" | "modes+train";
export type GroupStatus =
  | "COLLECTING" | "PLANNING" | "PLANS_READY" | "STALE_PLANS" | "PLANNING_FAILED"
  | "LOCKED" | "TRAVELLING" | "ARRIVED";
export type MemberStatus = "SUBMITTED" | "NEEDS_INFO";
export type PlanLabel = "tightest" | "cheapest" | "safest" | "fairest";
export type JourneyStatus = "PLANNED" | "BOOKED" | "TRAVELLING" | "REPLANNED" | "ARRIVED" | "CANCELLED";
export type SignalType = "gps" | "checkin" | "official" | "arrived" | "cancelled";
export type CheckinStatus = "moving" | "crawling" | "stuck";
export type AlertLevel = "WATCH" | "HEADS_UP" | "ACT";
export type ProposalType = "planB" | "shiftMeetup" | "reroute" | "stay";
export type FogSource = "metar" | "forecast" | "baseline" | "demo";
export type AlternativeKind = "stay" | "reroute" | "planB" | "shiftMeetup";
export type SegmentMode = Mode | "taxi";
export type ProposalStatus = "PENDING" | "ACCEPTED" | "REJECTED" | "EXPIRED";

export const CITY_CODES: CityCode[] = ["DEL", "CCU", "BOM", "BLR", "HYD", "MAA"];
export const MODES: Mode[] = ["flight", "train", "bus"];
export const RELAXATIONS: Relaxation[] = ["noOvernight", "budget+15%", "modes+flight", "modes+bus", "modes+train"];
export const MAX_MEMBERS = 12;

export interface Risk { mu: number; sigma: number; pCancel: number; fogExposure: number }

export interface Option {
  optionId: string; origin: CityCode | string; destination: "GOA"; mode: Mode;   // origin may be a hub airport code (v1.1)
  depart: number; arrive: number; departLocal: string; arriveLocal: string;
  duration: number; price: number; overnight: boolean; arrivalPoint: string; seatsLeft: number; risk: Risk;
}

export interface Weights { cost: number; time: number; comfort: number }
export interface HardConstraints { modes: Mode[]; noOvernight: boolean; earliestDepart?: number; latestArrive?: number }

export interface Member {
  memberId: string; name: string; email?: string; origin: CityCode; budget: number;
  hard: HardConstraints; soft: { weights: Weights }; relaxable: Relaxation[];
  status: MemberStatus; version: number;
}
export interface MemberSummary { memberId: string; name: string; origin: CityCode; status: MemberStatus; version: number }

export interface Plan {
  label: PlanLabel;
  legs: Record<string, Option>;
  window: { start: number; end: number; span: number };
  target: number;
  risk: { pAllByTarget: number; pAnyCancelled: number; expectedWaitMin: number | null };
  fair: { regret: Record<string, number>; maxRegret: number; worstOff: string };
  totalCost: number;
}

export interface Offer {
  member: string; concession: Relaxation; gain: number | "unlocks a plan";
  compensationPerOther: number | null; plan: Plan;
}

export interface PlanSet {
  planSetId: string; feasible: boolean; blocked: string[]; plans: Plan[]; offers: Offer[];
  explanation?: string; explanationFallback?: boolean; weatherConfidence?: "live" | "baseline"; createdAt?: number;
}

export interface GroupView {
  groupId: string; name: string; destination: "GOA"; event?: string;
  arriveFromEpoch: number; arriveToEpoch: number; meetupTargetEpoch: number;
  quorum: number; deadlineEpoch: number | null; status: GroupStatus; organiserName: string;
  currentPlanSet: string | null; lockedChoice: string | null; createdAt: number;
}

export interface Segment {
  mode: SegmentMode; from: string; to: string; depart: number; arrive: number; price: number; risk: Risk; label: string;
}
export interface Alternative {
  kind: AlternativeKind; via: string | null; segments: Segment[]; arriveEpoch: number; extraCost: number; pOnTime: number;
  needsConcession: Relaxation | null; newTargetEpoch: number | null; score: number; summary: string;
}
export interface FogPoint { hub: string; at: number; fog: number; source: FogSource }
export interface ProposalMessage { subject: string; text: string; travellerSubject?: string; travellerText?: string }

export interface Proposal {
  proposalId: string; type: ProposalType; member: string; option: Option | null; newTargetEpoch: number | null;
  status: ProposalStatus; confirmId?: string; message?: ProposalMessage; createdAt: number;
  alternatives?: Alternative[]; chosenIndex?: 0 | 1 | null;   // v1.1
}

export interface LiveJourney {
  memberId: string; name: string; origin: CityCode; mode: Mode; optionId: string;
  depart: number; scheduledArrive: number; arrivalPoint: string; status: JourneyStatus;
  estimate: { delayMin: number; sdMin: number; stalenessMin: number; cancelled: boolean } | null;
  pMiss: number | null; etaEpoch: number | null;
  lastSignal: { type: SignalType; ts: number; status?: CheckinStatus } | null;
  forecast?: { delayMin: number; sdMin: number } | null; nextHub?: string | null; fogAhead?: FogPoint[];   // v1.1
}

export interface LiveView {
  status: GroupStatus; meetupTargetEpoch: number;
  alert: { level: AlertLevel; sentAt: number };
  journeys: LiveJourney[]; pendingProposal: Proposal | null; updatedAt: number;
}

// ---------------------------------------------------------------- API request / response bodies
export interface CreateGroupRequest {
  name: string; destination?: "GOA"; event?: string; arriveFrom: string; arriveTo: string; meetupTarget?: string;
  quorum?: number; deadline?: string; organiserEmail: string; organiserName: string; frontendUrl: string;
}
export interface CreateGroupResponse { groupId: string; inviteToken: string; inviteUrl: string }
export interface GetGroupResponse { group: GroupView; members: MemberSummary[] }
export interface SubmitMemberRequest {
  name: string; email?: string; origin: CityCode; budget: number; modes?: Mode[]; noOvernight?: boolean;
  weights?: Weights; relaxable?: Relaxation[]; freeText?: string;
}
export interface SubmitMemberResponse {
  memberId: string; status: MemberStatus; followUp: string | null;
  understood: { hard: HardConstraints; soft: { weights: Weights }; relaxable: Relaxation[] };
}
export interface StartPlanningResponse { runId: string }
export interface GetPlansResponse { status: GroupStatus; planSet: PlanSet | null; lastError?: string }
export type VoteChoice = PlanLabel | `offer:${number}` | "veto";
export interface VoteRequest { memberId: string; choice: VoteChoice }
export interface VoteResponse { tally: Record<string, number>; votes: number; of: number; locked: boolean; winner: string | null }
export interface RecordBookingRequest { optionId: string; arriveEpoch?: number }
export interface SignalRequest { type: SignalType; ts?: number; status?: CheckinStatus; delaySec?: number; lat?: number; lon?: number }
export interface RespondRequest { memberId: string; accept: boolean; alternativeIndex?: 0 | 1 }
export interface ApiError { error: string; details?: unknown }

// ---------------------------------------------------------------- v1.1 route hubs (shared/contracts/hubs.json)
export interface Hub {
  code: string; name: string; lat: number; lon: number; progress: number; airport: string | null; metarIcao: string | null;
  roadKmToGoa: number; transferMinToAirport: number | null; fogZone: "high" | "medium" | "low";
}
