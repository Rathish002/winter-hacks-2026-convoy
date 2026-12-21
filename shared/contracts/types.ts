// Converge contracts v2 — mirrors shared/contracts/CONTRACTS.md. Do not edit without a contracts/* PR.
// Times are epoch seconds (UTC); money is integer INR; durations are seconds unless named *Min.

export type CityCode = "DEL" | "CCU" | "BOM" | "BLR" | "HYD" | "MAA";
export type Mode = "flight" | "train" | "bus";
export type Relaxation = "noOvernight" | "budget+15%" | "modes+flight" | "modes+bus" | "modes+train";
/** C3: what a deal (Offer) may ask for: the declared relaxations plus date shifts and a bigger budget step. */
export type DealConcession = Relaxation | "budget+30%" | "dates-1d" | "dates-2d" | "later+1d" | "later+2d";
export type GroupStatus =
  | "COLLECTING" | "PLANNING" | "PLANS_READY" | "STALE_PLANS" | "PLANNING_FAILED"
  | "LOCKED" | "TRAVELLING" | "ARRIVED";
export type MemberStatus = "SUBMITTED" | "NEEDS_INFO" | "INTERVIEWING";   // INTERVIEWING: v2 rooms only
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

/** v2.4: where an Option comes from: real flights API, real train timetable (datameet), or the mock dataset. */
export type OptionSource = "api" | "timetable" | "mock";

export interface Option {
  optionId: string; origin: CityCode | string; destination: "GOA"; mode: Mode;   // origin may be a hub airport code (v1.1)
  depart: number; arrive: number; departLocal: string; arriveLocal: string;
  duration: number; price: number; overnight: boolean; arrivalPoint: string; seatsLeft: number; risk: Risk;
  source?: OptionSource;   // v2.4: absent = "mock"
}

export interface Weights { cost: number; time: number; comfort: number }
export interface HardConstraints { modes: Mode[]; noOvernight: boolean; earliestDepart?: number; latestArrive?: number;
  /** C3: journeys this member declined in the chat: that mode on that IST departure day only. */
  avoid?: { mode: Mode; date: string }[] }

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
  member: string; concession: DealConcession; gain: number | "unlocks a plan";
  compensationPerOther: number | null; plan: Plan;
  /** C3: every change the deal needs (the first one is member/concession above), its total ask (lower = smaller)
   *  and the exact chip-in asked of each other member. */
  concessions?: { member: string; concession: DealConcession }[]; cost?: number;
  chipIn?: { member: string; amountInr: number; overBudgetInr: number }[];
}

export interface PlanSet {
  planSetId: string; feasible: boolean; blocked: string[]; plans: Plan[]; offers: Offer[];
  explanation?: string; explanationFallback?: boolean; weatherConfidence?: "live" | "baseline"; createdAt?: number;
  /** C3: arrival days ranked best first (fog safety 60%, MOCK tourism calendar 25%, cost 15%), each with its best plan. */
  dayPlans?: { date: string; score: number; onTimePct: number; tourism: number; plan: Plan }[];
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
export interface FogPoint {
  hub: string; at: number; fog: number; source: FogSource;
  name?: string; lat?: number; lon?: number;   // v2.2: present when the stop is known (real routes.json or hubs.json)
}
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
  lastFix?: { lat: number; lon: number; ts: number } | null;   // v2.3: newest GPS ping (≤6 h old)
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

// ---------------------------------------------------------------- v2 rooms, login and chat (CONTRACTS.md §8)
export type ChatPhase = "INTERVIEW" | "GROUP_CHAT" | "FINALIZING" | "LOCKED";
export type MessageKind = "text" | "welcome" | "question" | "summary" | "suggestion" | "finalize" | "system";
export type Stance = "OK" | "NOT_OK" | "UNKNOWN";
export type InterviewSlot = "origin" | "modes" | "budget" | "availability" | "noOvernight" | "weights" | "relaxable";
export type ProposalChoice = PlanLabel | `offer:${number}` | `day:${number}`;   // day:<i> = PlanSet.dayPlans[i] (C3)
export type ChatChannel = "group" | `private:${string}`;

export const ROOM_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
export const ROOM_CODE_LENGTH = 6;
export const CHAT_TEXT_MAX = 1000;

export interface CurrentProposal { planSetId: string; choice: ProposalChoice }

export interface ChatMessage {
  msgId: string;                 // "<epoch ms 13 digits>-<rand4>", sorts by time
  ts: number;                    // epoch seconds
  channel: ChatChannel;
  author: string;                // memberId or "agent"
  kind: MessageKind;
  text: string;
  data: Record<string, unknown> | null;   // per-kind shapes: CONTRACTS.md §8.5
}

export interface GroupSummaryEntry {
  memberId: string; name: string; origin: CityCode; modes: Mode[]; budget: number;
  earliestDepart?: number; latestArrive?: number; noOvernight: boolean;
}

export interface RoomMemberSummary extends MemberSummary { finalized: boolean }

export interface RoomView {
  group: GroupView; roomCode: string; tripStartEpoch: number; tripEndEpoch: number; budgetPerPerson: number;
  chatPhase: ChatPhase; currentProposal: CurrentProposal | null; members: RoomMemberSummary[]; me: string;
}

export interface CreateRoomRequest {
  name: string; destination?: "GOA"; tripStart: string; tripEnd: string; budgetPerPerson: number;   // dates "YYYY-MM-DD"
}
export interface CreateRoomResponse { groupId: string; roomCode: string }
export interface JoinRoomRequest { roomCode: string }
export interface JoinRoomResponse { groupId: string; memberId: string }
export interface MyRoomsResponse { rooms: { groupId: string; name: string; roomCode: string; chatPhase: ChatPhase; memberId: string }[] }
export interface GetMessagesResponse { messages: ChatMessage[]; chatPhase: ChatPhase }
export interface PostMessageRequest { channel: "group" | "private"; text: string }
export interface PostMessageResponse { msgId: string }
export interface FinalizeResponse { finalizedBy: string[]; of: number; locked: boolean }

// ---------------------------------------------------------------- v2.1 Moments feed (CONTRACTS.md §9)
export type MomentSource = "member" | "converge";
export type MomentEvent = "hub" | "delay" | "fog" | "reroute" | "arrived";
export type MomentImageType = "image/jpeg" | "image/png";

export interface Moment {
  momentId: string; memberId: string; name: string; source: MomentSource;
  text: string; stop: string | null; ts: number;
  photoKey: string | null; photoUrl: string | null;   // photoUrl: presigned GET, only in API responses
  event: MomentEvent | null;                          // auto moments only
}
export interface GetMomentsResponse { moments: Moment[] }
export interface MomentUploadRequest { memberId: string; contentType: MomentImageType }
export interface MomentUploadResponse {
  momentId: string; photoKey: string; upload: { url: string; fields: Record<string, string> };
  maxBytes: number; expiresIn: number;
}
export interface PostMomentRequest {
  memberId: string; text: string; stop?: string | null; momentId?: string; photoKey?: string | null;
}
