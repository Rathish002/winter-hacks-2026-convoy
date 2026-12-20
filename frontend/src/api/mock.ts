import {
  MODES,
  ROOM_CODE_ALPHABET,
  ROOM_CODE_LENGTH,
  type ChatMessage,
  type CreateGroupRequest,
  type CreateGroupResponse,
  type CreateRoomRequest,
  type CreateRoomResponse,
  type FinalizeResponse,
  type GetGroupResponse,
  type GetMessagesResponse,
  type GetMomentsResponse,
  type GetPlansResponse,
  type GroupView,
  type JoinRoomRequest,
  type JoinRoomResponse,
  type LiveView,
  type MemberSummary,
  type Moment,
  type MomentUploadRequest,
  type MomentUploadResponse,
  type MyRoomsResponse,
  type PlanSet,
  type PostMessageRequest,
  type PostMessageResponse,
  type PostMomentRequest,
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
import messagesFixture from "@contracts/fixtures/messages.json";
import momentsFixture from "@contracts/fixtures/moments.json";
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

let mockMsgSeq = 0;
let lastMockMs = 0;

function nextMockMsgId(): { msgId: string; ts: number } {
  const nowMs = Date.now();
  lastMockMs = Math.max(nowMs, lastMockMs + 1);
  const rand4 = ((mockMsgSeq += 1) & 0xffff).toString(16).padStart(4, "0");
  return {
    msgId: `${String(lastMockMs).padStart(13, "0")}-${rand4}`,
    ts: Math.floor(lastMockMs / 1000),
  };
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
  roomMessages: Map<string, ChatMessage[]>;
  interviewStage: Map<string, number>;
}

const seededRoom = clone(roomFixture as RoomView);
const initialRooms = new Map<string, RoomView>([[seededRoom.group.groupId, seededRoom]]);
const initialCodes = new Map<string, string>([[seededRoom.roomCode, seededRoom.group.groupId]]);
const initialMessages = new Map<string, ChatMessage[]>([
  [seededRoom.group.groupId, clone(messagesFixture.messages as ChatMessage[])],
]);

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
  roomMessages: initialMessages,
  interviewStage: new Map<string, number>(),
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
        status: "INTERVIEWING",
        version: now,
        finalized: false,
      },
    ],
    me: "rohan",
  };
  state.rooms.set(groupId, newRoom);
  state.codeToGroup.set(roomCode, groupId);
  state.interviewStage.set(groupId, 0);

  const welcomeId = nextMockMsgId();
  const q1Id = nextMockMsgId();
  state.roomMessages.set(groupId, [
    {
      msgId: welcomeId.msgId,
      ts: welcomeId.ts,
      channel: "private:rohan",
      author: "agent",
      kind: "welcome",
      text: `Hi Rohan! You created '${newRoom.group.name}': Goa, about ₹${req.budgetPerPerson.toLocaleString("en-IN")} each. I'll ask a few quick questions so we can plan a trip that works for everyone.`,
      data: null,
    },
    {
      msgId: q1Id.msgId,
      ts: q1Id.ts,
      channel: "private:rohan",
      author: "agent",
      kind: "question",
      text: "Which city will you start from?",
      data: {
        slot: "origin",
        choices: ["Delhi", "Kolkata", "Mumbai", "Bengaluru", "Hyderabad", "Chennai"],
      },
    },
  ]);

  return { groupId, roomCode };
}

function effectiveRoomMe(room: RoomView): string {
  if (typeof window !== "undefined") {
    const asParam = new URLSearchParams(window.location.search).get("as");
    if (asParam && room.members.some((m) => m.memberId === asParam)) {
      return asParam;
    }
  }
  return room.me;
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
  return { groupId, memberId: effectiveRoomMe(room) };
}

export async function mockGetMyRooms(): Promise<MyRoomsResponse> {
  await wait();
  const rooms = Array.from(state.rooms.values()).map((r) => ({
    groupId: r.group.groupId,
    name: r.group.name,
    roomCode: r.roomCode,
    chatPhase: r.chatPhase,
    memberId: effectiveRoomMe(r),
  }));
  return { rooms };
}

export async function mockGetRoom(groupId: string): Promise<RoomView> {
  await wait();
  const room = state.rooms.get(groupId) ?? seededRoom;
  const copy = clone(room);
  copy.me = effectiveRoomMe(copy);
  return copy;
}

function appendMockMessage(
  groupId: string,
  channel: ChatMessage["channel"],
  author: string,
  kind: ChatMessage["kind"],
  text: string,
  data: Record<string, unknown> | null = null
): ChatMessage {
  const { msgId, ts } = nextMockMsgId();
  const msg: ChatMessage = { msgId, ts, channel, author, kind, text, data };
  const list = state.roomMessages.get(groupId) ?? [];
  list.push(msg);
  state.roomMessages.set(groupId, list);
  return msg;
}

function advanceMockInterview(groupId: string, room: RoomView, meId: string, userText: string): void {
  const stage = state.interviewStage.get(groupId) ?? 0;
  const channel: ChatMessage["channel"] = `private:${meId}`;
  const lower = userText.toLowerCase();

  if (stage === 0) {
    state.interviewStage.set(groupId, 1);
    appendMockMessage(groupId, channel, "agent", "question", "How would you like to travel?", {
      slot: "modes",
      choices: ["Flight", "Train", "Bus", "Any"],
    });
    return;
  }
  if (stage === 1) {
    state.interviewStage.set(groupId, 2);
    appendMockMessage(
      groupId,
      channel,
      "agent",
      "question",
      `Got it. What's the most you can spend on the journey to Goa? The room suggests about ₹${room.budgetPerPerson.toLocaleString("en-IN")}.`,
      { slot: "budget", choices: ["₹3,000", "₹5,000", "₹7,000"] }
    );
    return;
  }
  if (stage === 2) {
    state.interviewStage.set(groupId, 3);
    appendMockMessage(groupId, channel, "agent", "question", "Which days can you travel?", {
      slot: "availability",
    });
    return;
  }
  if (stage === 3) {
    state.interviewStage.set(groupId, 4);
    appendMockMessage(groupId, channel, "agent", "question", "Is an overnight journey fine for you?", {
      slot: "noOvernight",
      choices: ["Overnight is fine", "Prefer no overnight"],
    });
    return;
  }
  if (stage === 4) {
    state.interviewStage.set(groupId, 5);
    appendMockMessage(
      groupId,
      channel,
      "agent",
      "summary",
      "Here's what I understood: from Delhi, trains/flights, within budget, overnight is fine.",
      {
        member: {
          memberId: meId,
          name: "Rohan",
          origin: "DEL",
          budget: room.budgetPerPerson,
          hard: { modes: ["train"], noOvernight: false },
          soft: { weights: { cost: 50, time: 25, comfort: 25 } },
          relaxable: ["budget+15%"],
          status: "SUBMITTED",
        },
        choices: ["Looks right", "Change something"],
      }
    );
    return;
  }
  if (stage === 5 && lower.includes("change")) {
    state.interviewStage.set(groupId, 1);
    appendMockMessage(groupId, channel, "agent", "question", "No problem — how would you like to travel?", {
      slot: "modes",
      choices: ["Flight", "Train", "Bus", "Any"],
    });
    return;
  }

  // Confirmed summary -> mark submitted and soon open GROUP_CHAT
  state.interviewStage.set(groupId, 6);
  const meMember = room.members.find((m) => m.memberId === meId);
  if (meMember) {
    meMember.status = "SUBMITTED";
    meMember.origin = "DEL";
  }
  appendMockMessage(groupId, channel, "agent", "system", "Thanks! Waiting for Rathish and Sana to finish.");

  window.setTimeout(() => {
    const r = state.rooms.get(groupId);
    if (!r || r.chatPhase !== "INTERVIEW") {
      return;
    }
    const now = Math.floor(Date.now() / 1000);
    r.chatPhase = "GROUP_CHAT";
    r.group.status = "PLANS_READY";
    r.currentProposal = { planSetId: `${groupId}-mock-ps`, choice: "offer:0" };
    r.members = [
      { memberId: "rathish", name: "Rathish", origin: "MAA", status: "SUBMITTED", version: now, finalized: false },
      { memberId: "rohan", name: "Rohan", origin: "DEL", status: "SUBMITTED", version: now, finalized: false },
      { memberId: "sana", name: "Sana", origin: "HYD", status: "SUBMITTED", version: now, finalized: false },
    ];
    appendMockMessage(groupId, "group", "agent", "system", "Everyone has shared their preferences. Here's the group:");
    appendMockMessage(
      groupId,
      "group",
      "agent",
      "summary",
      "Rathish: Chennai, flight or train, ₹7,000. Rohan: Delhi, train, ₹5,000. Sana: Hyderabad, train or bus, ₹3,000.",
      {
        members: [
          { memberId: "rathish", name: "Rathish", origin: "MAA", modes: ["flight", "train"], budget: 7000, noOvernight: false },
          { memberId: "rohan", name: "Rohan", origin: "DEL", modes: ["train"], budget: r.budgetPerPerson, noOvernight: false },
          { memberId: "sana", name: "Sana", origin: "HYD", modes: ["train", "bus"], budget: 3000, noOvernight: true },
        ],
      }
    );
    appendMockMessage(
      groupId,
      "group",
      "agent",
      "text",
      "One small adjustment would help everyone arrive closer together. I've messaged privately."
    );
    appendMockMessage(
      groupId,
      `private:${meId}`,
      "agent",
      "suggestion",
      "If you're okay with an overnight train from Delhi, everyone arrives within 2 hours of each other. Would that work for you?",
      {
        offerIndex: 0,
        concession: "noOvernight",
        choice: "offer:0",
        choices: ["Yes, that works", "No, I'd rather not"],
      }
    );
  }, 1200);
}

export async function mockGetMessages(
  groupId: string,
  channel: "group" | "private",
  since?: string
): Promise<GetMessagesResponse> {
  await wait();
  const room = state.rooms.get(groupId) ?? seededRoom;
  const meId = effectiveRoomMe(room);
  const targetChannel: ChatMessage["channel"] = channel === "group" ? "group" : `private:${meId}`;
  const all = state.roomMessages.get(groupId) ?? [];
  const filtered = all
    .filter((m) => m.channel === targetChannel && (!since || m.msgId > since))
    .sort((a, b) => (a.msgId < b.msgId ? -1 : a.msgId > b.msgId ? 1 : 0))
    .slice(0, 100);
  return {
    messages: clone(filtered),
    chatPhase: room.chatPhase,
  };
}

export async function mockPostMessage(
  groupId: string,
  req: PostMessageRequest
): Promise<PostMessageResponse> {
  await wait();
  const room = state.rooms.get(groupId);
  if (!room) {
    throw new ApiError(404, "room not found");
  }
  const text = req.text.trim();
  if (!text) {
    throw new ApiError(400, "text is required");
  }
  if (req.channel === "group" && room.chatPhase === "INTERVIEW") {
    throw new ApiError(409, "group chat opens after every member finishes their interview");
  }

  const meId = effectiveRoomMe(room);
  const targetChannel: ChatMessage["channel"] = req.channel === "group" ? "group" : `private:${meId}`;
  const posted = appendMockMessage(groupId, targetChannel, meId, "text", text);

  window.setTimeout(() => {
    const r = state.rooms.get(groupId);
    if (!r) {
      return;
    }
    if (r.chatPhase === "INTERVIEW" && req.channel === "private") {
      advanceMockInterview(groupId, r, meId, text);
      return;
    }
    const lower = text.toLowerCase();
    if (req.channel === "private") {
      if (lower.includes("yes") || lower.includes("ok") || lower.includes("night train") || lower.includes("works")) {
        if (r.chatPhase === "GROUP_CHAT") {
          r.chatPhase = "FINALIZING";
          r.currentProposal = r.currentProposal ?? { planSetId: `${groupId}-mock-ps`, choice: "offer:0" };
          appendMockMessage(
            groupId,
            "group",
            "agent",
            "text",
            "Everyone now arrives within about 2 hours of each other. Does this plan work for you all?"
          );
          appendMockMessage(
            groupId,
            "group",
            "agent",
            "finalize",
            "Everyone's on board 🎉 Press FINALIZE to lock the trip.",
            r.currentProposal as unknown as Record<string, unknown>
          );
        }
        appendMockMessage(groupId, targetChannel, "agent", "text", "Noted — updated your preference privately.");
      } else {
        appendMockMessage(
          groupId,
          targetChannel,
          "agent",
          "text",
          "Got it! I'll keep that in mind without sharing details in the group chat."
        );
      }
      return;
    }

    if (req.channel === "group" && r.chatPhase === "GROUP_CHAT") {
      if (lower.includes("ok") || lower.includes("works") || lower.includes("agree") || lower.includes("good")) {
        r.chatPhase = "FINALIZING";
        r.currentProposal = r.currentProposal ?? { planSetId: `${groupId}-mock-ps`, choice: "offer:0" };
        appendMockMessage(
          groupId,
          "group",
          "agent",
          "finalize",
          "Everyone's on board 🎉 Press FINALIZE to lock the trip.",
          r.currentProposal as unknown as Record<string, unknown>
        );
      }
    }
  }, 550);

  return { msgId: posted.msgId };
}

export async function mockFinalizeRoom(groupId: string): Promise<FinalizeResponse> {
  await wait();
  const room = state.rooms.get(groupId);
  if (!room) {
    throw new ApiError(404, "room not found");
  }
  if (room.chatPhase !== "FINALIZING") {
    throw new ApiError(409, "room is not ready to finalize");
  }
  const meId = effectiveRoomMe(room);
  const meMember = room.members.find((m) => m.memberId === meId);
  if (meMember) {
    meMember.finalized = true;
  }

  const finalizedBy = room.members.filter((m) => m.finalized).map((m) => m.memberId);
  const allDone = room.members.length > 0 && finalizedBy.length === room.members.length;
  if (allDone) {
    room.chatPhase = "LOCKED";
    room.group.status = "LOCKED";
    room.group.lockedChoice = room.currentProposal?.choice ?? "safest";
    return { finalizedBy, of: room.members.length, locked: true };
  }

  window.setTimeout(() => {
    const r = state.rooms.get(groupId);
    if (!r || r.chatPhase !== "FINALIZING") {
      return;
    }
    for (const m of r.members) {
      m.finalized = true;
    }
    r.chatPhase = "LOCKED";
    r.group.status = "LOCKED";
    r.group.lockedChoice = r.currentProposal?.choice ?? "safest";
  }, 2500);

  return {
    finalizedBy,
    of: room.members.length,
    locked: false,
  };
}

// ---------------------------------------------------------------- Moments feed (MOCK: kept in memory, photos as blob URLs)
const MOMENT_MAX_BYTES = 5 * 1024 * 1024;
const mockMoments: Moment[] = clone((momentsFixture as { moments: Moment[] }).moments);
const mockPhotoUrls = new Map<string, string>();

function mockMomentId(): string {
  return Array.from({ length: 12 }, () => "0123456789abcdef"[Math.floor(Math.random() * 16)]).join("");
}

export async function mockGetMoments(_groupId: string): Promise<GetMomentsResponse> {
  await wait();
  return { moments: clone(mockMoments).sort((a, b) => b.ts - a.ts) };
}

export async function mockCreateMomentUpload(groupId: string, req: MomentUploadRequest): Promise<MomentUploadResponse> {
  await wait();
  if (req.contentType !== "image/jpeg" && req.contentType !== "image/png") {
    throw new ApiError(400, "contentType must be image/jpeg or image/png");
  }
  const momentId = mockMomentId();
  const photoKey = `moments/${groupId}/${momentId}.${req.contentType === "image/png" ? "png" : "jpg"}`;
  return { momentId, photoKey, upload: { url: "mock://s3", fields: { key: photoKey } }, maxBytes: MOMENT_MAX_BYTES, expiresIn: 300 };
}

export async function mockUploadMomentPhoto(upload: MomentUploadResponse, file: File): Promise<void> {
  await wait();
  if (file.size > upload.maxBytes) {
    throw new ApiError(400, "Photo upload failed: use a JPEG or PNG under 5 MB.");
  }
  mockPhotoUrls.set(upload.photoKey, URL.createObjectURL(file));
}

export async function mockPostMoment(_groupId: string, req: PostMomentRequest): Promise<Moment> {
  await wait();
  const text = (req.text ?? "").trim();
  if (!text && !req.photoKey) {
    throw new ApiError(400, "write a note or add a photo");
  }
  if (text.length > 140) {
    throw new ApiError(400, "text must be at most 140 characters");
  }
  if (req.photoKey && !mockPhotoUrls.has(req.photoKey)) {
    throw new ApiError(400, "photo was not uploaded");
  }
  const name = state.liveWatch.journeys.find((j) => j.memberId === req.memberId)?.name ?? req.memberId;
  const moment: Moment = {
    momentId: req.momentId ?? mockMomentId(),
    memberId: req.memberId,
    name,
    source: "member",
    text,
    stop: req.stop?.trim() || null,
    ts: Math.floor(Date.now() / 1000),
    photoKey: req.photoKey ?? null,
    photoUrl: req.photoKey ? mockPhotoUrls.get(req.photoKey) ?? null : null,
    event: null,
  };
  mockMoments.push(moment);
  return clone(moment);
}
