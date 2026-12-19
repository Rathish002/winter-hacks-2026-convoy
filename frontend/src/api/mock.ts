import {
  MODES,
  ROOM_CODE_ALPHABET,
  ROOM_CODE_LENGTH,
  type CreateGroupRequest,
  type CreateGroupResponse,
  type CreateRoomRequest,
  type CreateRoomResponse,
  type GetGroupResponse,
  type GetPlansResponse,
  type GroupView,
  type JoinRoomRequest,
  type JoinRoomResponse,
  type LiveView,
  type MemberSummary,
  type MyRoomsResponse,
  type PlanSet,
  type RecordBookingRequest,
  type RespondRequest,
  type RoomView,
  type SignalRequest,
  type SubmitMemberRequest,
  type SubmitMemberResponse,
  type StartPlanningResponse,
  type VoteRequest,
  type VoteResponse,
} from "@contracts/types";
import groupFixture from "@contracts/fixtures/group.json";
import liveActFixture from "@contracts/fixtures/live_act.json";
import liveWatchFixture from "@contracts/fixtures/live_watch.json";
import plansInfeasibleFixture from "@contracts/fixtures/plans_infeasible.json";
import plansReadyFixture from "@contracts/fixtures/plans_ready.json";
import roomFixture from "@contracts/fixtures/room.json";
import { ApiError } from "./errors";

declare global {
  interface Window {
    __convergeMock?: {
      setLive: (mode: "watch" | "act") => void;
    };
  }
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function wait(): Promise<void> {
  const ms = 300 + Math.floor(Math.random() * 400);
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function slugify(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 30);
}

const initialGroup = clone(groupFixture.group as GroupView);
initialGroup.status = "COLLECTING";
initialGroup.currentPlanSet = null;
initialGroup.lockedChoice = null;

interface MockState {
  group: GroupView;
  members: MemberSummary[];
  planPhase: "infeasible" | "ready";
  votes: Map<string, string>;
  liveMode: "watch" | "act";
  liveWatch: LiveView;
  liveAct: LiveView;
  planTimer: number | null;
  rooms: Map<string, RoomView>;
  codeToGroup: Map<string, string>;
}

const seededRoom = clone(roomFixture as RoomView);
const initialRooms = new Map<string, RoomView>([[seededRoom.group.groupId, seededRoom]]);
const initialCodes = new Map<string, string>([[seededRoom.roomCode, seededRoom.group.groupId]]);

const state: MockState = {
  group: initialGroup,
  members: clone(groupFixture.members as MemberSummary[]),
  planPhase: "infeasible",
  votes: new Map<string, string>(),
  liveMode: "watch",
  liveWatch: clone(liveWatchFixture as LiveView),
  liveAct: clone(liveActFixture as LiveView),
  planTimer: null,
  rooms: initialRooms,
  codeToGroup: initialCodes,
};

if (typeof window !== "undefined") {
  window.__convergeMock = {
    setLive: (mode: "watch" | "act") => {
      state.liveMode = mode;
      if (mode === "act") {
        state.liveAct = clone(liveActFixture as LiveView);
      }
    },
  };
}

export async function mockCreateGroup(req: CreateGroupRequest): Promise<CreateGroupResponse> {
  await wait();
  if (state.planTimer !== null) {
    window.clearTimeout(state.planTimer);
    state.planTimer = null;
  }
  const arriveFromEpoch = Math.floor(new Date(req.arriveFrom).getTime() / 1000);
  const arriveToEpoch = Math.floor(new Date(req.arriveTo).getTime() / 1000);
  const meetupTargetEpoch = req.meetupTarget
    ? Math.floor(new Date(req.meetupTarget).getTime() / 1000)
    : arriveToEpoch;

  if (!Number.isFinite(arriveFromEpoch) || !Number.isFinite(arriveToEpoch) || arriveToEpoch <= arriveFromEpoch) {
    throw new ApiError(400, "arriveTo must be after arriveFrom");
  }

  const groupId = "a1b2c3d4";
  const inviteToken = "mock-token-a1b2c3d4";
  state.group = {
    groupId,
    name: req.name.trim(),
    destination: req.destination ?? "GOA",
    event: req.event ?? "",
    arriveFromEpoch,
    arriveToEpoch,
    meetupTargetEpoch,
    quorum: req.quorum ?? 2,
    deadlineEpoch: req.deadline ? Math.floor(new Date(req.deadline).getTime() / 1000) : null,
    status: "COLLECTING",
    organiserName: req.organiserName.trim(),
    currentPlanSet: null,
    lockedChoice: null,
    createdAt: Math.floor(Date.now() / 1000),
  };
  state.members = clone(groupFixture.members as MemberSummary[]);
  state.planPhase = "infeasible";
  state.votes.clear();

  const baseUrl = req.frontendUrl.replace(/\/+$/, "");
  return {
    groupId,
    inviteToken,
    inviteUrl: `${baseUrl}/g/${groupId}?t=${inviteToken}`,
  };
}

export async function mockGetGroup(_groupId: string): Promise<GetGroupResponse> {
  await wait();
  return {
    group: clone(state.group),
    members: clone(state.members),
  };
}

export async function mockSubmitMember(_groupId: string, req: SubmitMemberRequest): Promise<SubmitMemberResponse> {
  await wait();
  if (state.group.status === "LOCKED" || state.group.status === "TRAVELLING" || state.group.status === "ARRIVED") {
    throw new ApiError(409, "plan already locked; ask the organiser to reopen");
  }

  const memberId = slugify(req.name);
  if (!memberId) {
    throw new ApiError(400, "name is required");
  }

  const freeText = req.freeText ?? "";
  const needsFollowUp = /\bmaybe\b/i.test(freeText) && !/follow-up answer:/i.test(freeText);
  const followUp = needsFollowUp
    ? "Could you take an overnight train or a flight if daytime options do not line up?"
    : null;
  const status = followUp ? "NEEDS_INFO" : "SUBMITTED";

  const understood: SubmitMemberResponse["understood"] = {
    hard: {
      modes: req.modes && req.modes.length > 0 ? [...req.modes] : [...MODES],
      noOvernight: req.noOvernight ?? false,
    },
    soft: {
      weights: req.weights ?? { cost: 40, time: 30, comfort: 30 },
    },
    relaxable: req.relaxable ? [...req.relaxable] : [],
  };

  const summary: MemberSummary = {
    memberId,
    name: req.name.trim(),
    origin: req.origin,
    status,
    version: Math.floor(Date.now() / 1000),
  };

  const idx = state.members.findIndex((m) => m.memberId === memberId);
  if (idx >= 0) {
    state.members[idx] = summary;
  } else {
    if (state.members.length >= 12) {
      throw new ApiError(400, "group is limited to 12 people");
    }
    state.members.push(summary);
  }

  if (state.group.status === "PLANS_READY") {
    state.group.status = "STALE_PLANS";
  }

  return {
    memberId,
    status,
    followUp,
    understood,
  };
}

export async function mockStartPlanning(_groupId: string): Promise<StartPlanningResponse> {
  await wait();
  if (state.group.status === "PLANNING") {
    throw new ApiError(409, "planning already running");
  }
  const submitted = state.members.filter((m) => m.status === "SUBMITTED");
  const waitingFor = state.members.filter((m) => m.status !== "SUBMITTED").map((m) => m.memberId);
  const effectiveQuorum = state.group.quorum > 0 ? state.group.quorum : state.members.length;
  if (submitted.length < 2 || submitted.length < effectiveQuorum || waitingFor.length > 0) {
    if (submitted.length < 2 || submitted.length < effectiveQuorum) {
      throw new ApiError(400, "waiting for members", { waitingFor });
    }
  }

  if (state.planTimer !== null) {
    window.clearTimeout(state.planTimer);
  }
  state.group.status = "PLANNING";
  state.planPhase = "infeasible";
  state.votes.clear();

  const infeasibleSet = plansInfeasibleFixture.planSet as PlanSet;
  state.planTimer = window.setTimeout(() => {
    state.group.status = "PLANS_READY";
    state.group.currentPlanSet = infeasibleSet.planSetId;
    state.planTimer = null;
  }, 3000);

  return {
    runId: `${state.group.groupId}-${Math.floor(Date.now() / 1000)}`,
  };
}

export async function mockGetPlans(_groupId: string): Promise<GetPlansResponse> {
  await wait();
  if (state.group.status === "PLANNING" || state.group.status === "COLLECTING") {
    return { status: state.group.status, planSet: null };
  }
  const planSet =
    state.planPhase === "ready"
      ? clone(plansReadyFixture.planSet as PlanSet)
      : clone(plansInfeasibleFixture.planSet as PlanSet);
  return {
    status: state.group.status,
    planSet,
  };
}

export async function mockVote(_groupId: string, req: VoteRequest): Promise<VoteResponse> {
  await wait();
  if (state.group.status !== "PLANS_READY") {
    throw new ApiError(409, "no plans open for voting");
  }

  state.votes.set(req.memberId, req.choice);
  const tally: Record<string, number> = {};
  for (const choice of state.votes.values()) {
    tally[choice] = (tally[choice] ?? 0) + 1;
  }

  const totalMembers = Math.max(state.members.filter((m) => m.status === "SUBMITTED").length, 6);
  const vetoed = (tally.veto ?? 0) > 0;
  let winner: string | null = null;
  let bestCount = 0;
  for (const [choice, count] of Object.entries(tally)) {
    if (choice !== "veto" && count > bestCount) {
      winner = choice;
      bestCount = count;
    }
  }

  const votesCast = state.votes.size;
  const reachedThreshold = Boolean(
    winner && !vetoed && (bestCount >= totalMembers || (votesCast >= totalMembers && bestCount > totalMembers / 2))
  );

  if (state.planPhase === "infeasible" && req.choice.startsWith("offer:") && reachedThreshold) {
    state.planPhase = "ready";
    const readySet = plansReadyFixture.planSet as PlanSet;
    state.group.currentPlanSet = readySet.planSetId;
    state.votes.clear();
    return {
      tally,
      votes: votesCast,
      of: totalMembers,
      locked: false,
      winner,
    };
  }

  if (state.planPhase === "ready" && reachedThreshold && winner) {
    state.group.status = "LOCKED";
    state.group.lockedChoice = winner;
    return {
      tally,
      votes: votesCast,
      of: totalMembers,
      locked: true,
      winner,
    };
  }

  return {
    tally,
    votes: votesCast,
    of: totalMembers,
    locked: false,
    winner,
  };
}

export async function mockRecordBooking(
  _groupId: string,
  memberId: string,
  req: RecordBookingRequest
): Promise<{ ok: boolean }> {
  await wait();
  for (const live of [state.liveWatch, state.liveAct]) {
    const j = live.journeys.find((item) => item.memberId === memberId);
    if (j) {
      j.optionId = req.optionId;
      if (req.arriveEpoch) {
        j.scheduledArrive = req.arriveEpoch;
      }
      j.status = "BOOKED";
    }
  }
  return { ok: true };
}

export async function mockSendSignal(
  _groupId: string,
  memberId: string,
  req: SignalRequest
): Promise<{ ok: boolean }> {
  await wait();
  const ts = req.ts ?? Math.floor(Date.now() / 1000);
  for (const live of [state.liveWatch, state.liveAct]) {
    const j = live.journeys.find((item) => item.memberId === memberId);
    if (j) {
      j.lastSignal = {
        type: req.type,
        ts,
        ...(req.status ? { status: req.status } : {}),
      };
      if (req.delaySec !== undefined && j.estimate) {
        j.estimate.delayMin = Math.round(req.delaySec / 60);
        j.estimate.stalenessMin = 0;
        if (j.etaEpoch !== null) {
          j.etaEpoch = j.scheduledArrive + req.delaySec;
        }
      }
      if (req.type === "arrived") {
        j.status = "ARRIVED";
        j.pMiss = 0;
      } else if (req.type === "cancelled") {
        j.status = "CANCELLED";
        j.pMiss = 1;
      }
    }
  }
  return { ok: true };
}

export async function mockGetLive(_groupId: string): Promise<LiveView> {
  await wait();
  const view = state.liveMode === "act" ? clone(state.liveAct) : clone(state.liveWatch);
  view.updatedAt = Math.floor(Date.now() / 1000);
  return view;
}

export async function mockRespondProposal(
  _groupId: string,
  _proposalId: string,
  req: RespondRequest
): Promise<{ recorded: boolean }> {
  await wait();
  const pending = state.liveAct.pendingProposal;
  if (!pending || pending.status !== "PENDING") {
    throw new ApiError(410, "This decision was already made");
  }
  pending.status = req.accept ? "ACCEPTED" : "REJECTED";
  if (req.accept) {
    const altIdx = req.alternativeIndex ?? 0;
    const alt = pending.alternatives?.[altIdx];
    if (alt) {
      pending.chosenIndex = altIdx;
      const j = state.liveAct.journeys.find((item) => item.memberId === pending.member);
      if (alt.kind === "reroute" && j) {
        const lastSeg = alt.segments[alt.segments.length - 1];
        if (lastSeg && lastSeg.mode !== "taxi") {
          j.mode = lastSeg.mode;
          j.optionId = `${lastSeg.from}-${lastSeg.mode}-22`;
        }
        j.scheduledArrive = alt.arriveEpoch;
        j.etaEpoch = alt.arriveEpoch;
        j.status = "REPLANNED";
        j.pMiss = Math.max(0, Math.round((1 - alt.pOnTime) * 100) / 100);
        j.nextHub = null;
        j.fogAhead = [];
        j.forecast = { delayMin: 10, sdMin: 12 };
        if (j.estimate) {
          j.estimate.delayMin = 10;
          j.estimate.sdMin = 12;
          j.estimate.stalenessMin = 0;
        }
      } else if (alt.kind === "shiftMeetup" && alt.newTargetEpoch) {
        state.liveAct.meetupTargetEpoch = alt.newTargetEpoch;
        if (j) {
          j.pMiss = Math.max(0, Math.round((1 - alt.pOnTime) * 100) / 100);
        }
      }
      state.liveAct.alert = { level: "WATCH", sentAt: Math.floor(Date.now() / 1000) };
    } else if (pending.type === "planB" && pending.option) {
      const j = state.liveAct.journeys.find((item) => item.memberId === pending.member);
      if (j) {
        j.optionId = pending.option.optionId;
        j.mode = pending.option.mode;
        j.depart = pending.option.depart;
        j.scheduledArrive = pending.option.arrive;
        j.arrivalPoint = pending.option.arrivalPoint;
        j.status = "REPLANNED";
        j.pMiss = 0.04;
        j.etaEpoch = pending.option.arrive + 600;
        if (j.estimate) {
          j.estimate.delayMin = 10;
          j.estimate.sdMin = 8;
          j.estimate.stalenessMin = 0;
        }
      }
      state.liveAct.alert = { level: "WATCH", sentAt: Math.floor(Date.now() / 1000) };
    }
  }
  state.liveAct.pendingProposal = null;
  return { recorded: true };
}

function randomRoomCode(): string {
  let code = "";
  for (let i = 0; i < ROOM_CODE_LENGTH; i += 1) {
    const idx = Math.floor(Math.random() * ROOM_CODE_ALPHABET.length);
    code += ROOM_CODE_ALPHABET[idx];
  }
  return code;
}

function istDateEpoch(dateStr: string): number {
  return Math.floor(new Date(`${dateStr}T00:00:00+05:30`).getTime() / 1000);
}

export async function mockCreateRoom(req: CreateRoomRequest): Promise<CreateRoomResponse> {
  await wait();
  const startEpoch = istDateEpoch(req.tripStart);
  const endEpoch = istDateEpoch(req.tripEnd);
  if (!Number.isFinite(startEpoch) || !Number.isFinite(endEpoch) || endEpoch < startEpoch) {
    throw new ApiError(400, "tripEnd must be on or after tripStart");
  }

  let roomCode = randomRoomCode();
  while (state.codeToGroup.has(roomCode)) {
    roomCode = randomRoomCode();
  }
  const groupId = Math.random().toString(16).slice(2, 10).padEnd(8, "0");
  const now = Math.floor(Date.now() / 1000);

  const newRoom: RoomView = {
    group: {
      groupId,
      name: req.name.trim(),
      destination: "GOA",
      arriveFromEpoch: startEpoch,
      arriveToEpoch: endEpoch,
      meetupTargetEpoch: endEpoch,
      quorum: 0,
      deadlineEpoch: null,
      status: "COLLECTING",
      organiserName: "Rohan",
      currentPlanSet: null,
      lockedChoice: null,
      createdAt: now,
    },
    roomCode,
    tripStartEpoch: startEpoch,
    tripEndEpoch: endEpoch,
    budgetPerPerson: req.budgetPerPerson,
    chatPhase: "INTERVIEW",
    currentProposal: null,
    members: [
      {
        memberId: "rohan",
        name: "Rohan",
        origin: "DEL",
        status: "SUBMITTED",
        version: now,
        finalized: false,
      },
    ],
    me: "rohan",
  };
  state.rooms.set(groupId, newRoom);
  state.codeToGroup.set(roomCode, groupId);
  return { groupId, roomCode };
}

export async function mockJoinRoom(req: JoinRoomRequest): Promise<JoinRoomResponse> {
  await wait();
  const code = req.roomCode.trim().toUpperCase();
  const groupId = state.codeToGroup.get(code);
  if (!groupId) {
    throw new ApiError(404, "unknown room code");
  }
  const room = state.rooms.get(groupId);
  if (!room) {
    throw new ApiError(404, "unknown room code");
  }
  return { groupId, memberId: room.me };
}

export async function mockGetMyRooms(): Promise<MyRoomsResponse> {
  await wait();
  const rooms = Array.from(state.rooms.values()).map((r) => ({
    groupId: r.group.groupId,
    name: r.group.name,
    roomCode: r.roomCode,
    chatPhase: r.chatPhase,
    memberId: r.me,
  }));
  return { rooms };
}

export async function mockGetRoom(groupId: string): Promise<RoomView> {
  await wait();
  const room = state.rooms.get(groupId) ?? seededRoom;
  return clone(room);
}
