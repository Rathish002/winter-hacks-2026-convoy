import type {
  CreateGroupRequest,
  CreateGroupResponse,
  CreateRoomRequest,
  CreateRoomResponse,
  FinalizeResponse,
  GetGroupResponse,
  GetMessagesResponse,
  GetPlansResponse,
  JoinRoomRequest,
  JoinRoomResponse,
  LiveView,
  MyRoomsResponse,
  PostMessageRequest,
  PostMessageResponse,
  RecordBookingRequest,
  RespondRequest,
  RoomView,
  SignalRequest,
  StartPlanningResponse,
  SubmitMemberRequest,
  SubmitMemberResponse,
  VoteRequest,
  VoteResponse,
} from "@contracts/types";
import { getIdToken } from "../auth";
import { getSession } from "../session";
import { ApiError } from "./errors";
import {
  mockCreateGroup,
  mockCreateRoom,
  mockFinalizeRoom,
  mockGetGroup,
  mockGetLive,
  mockGetMessages,
  mockGetMyRooms,
  mockGetPlans,
  mockGetRoom,
  mockJoinRoom,
  mockPostMessage,
  mockRecordBooking,
  mockRespondProposal,
  mockSendSignal,
  mockStartPlanning,
  mockSubmitMember,
  mockVote,
} from "./mock";

export { ApiError };

const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "true";

function apiBaseUrl(): string {
  return (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");
}

function parseErrorPayload(raw: unknown): { error: string; details?: unknown } {
  if (raw && typeof raw === "object") {
    const rec = raw as Record<string, unknown>;
    if (typeof rec.error === "string") {
      return { error: rec.error, details: rec.details };
    }
    if (typeof rec.message === "string") {
      return { error: rec.message };
    }
  }
  return { error: "Request failed" };
}

async function request<T>(
  path: string,
  options: {
    method: "GET" | "POST" | "PUT";
    groupId?: string;
    auth?: "invite" | "cognito";
    body?: unknown;
  }
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (options.auth === "cognito") {
    const idToken = await getIdToken();
    if (!idToken) {
      throw new ApiError(401, "Please sign in to continue.");
    }
    headers.Authorization = `Bearer ${idToken}`;
  } else if (options.groupId) {
    const session = getSession(options.groupId);
    if (session?.token) {
      headers["X-Invite-Token"] = session.token;
    } else {
      const idToken = await getIdToken();
      if (idToken) {
        headers.Authorization = `Bearer ${idToken}`;
      }
    }
  }

  const res = await fetch(`${apiBaseUrl()}${path}`, {
    method: options.method,
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text) as unknown;
    } catch {
      parsed = null;
    }
  }

  if (!res.ok) {
    const errPayload = parseErrorPayload(parsed);
    throw new ApiError(res.status, errPayload.error, errPayload.details);
  }

  return parsed as T;
}

export function createGroup(req: CreateGroupRequest): Promise<CreateGroupResponse> {
  if (USE_MOCKS) {
    return mockCreateGroup(req);
  }
  return request<CreateGroupResponse>("/groups", { method: "POST", body: req });
}

export function getGroup(groupId: string): Promise<GetGroupResponse> {
  if (USE_MOCKS) {
    return mockGetGroup(groupId);
  }
  return request<GetGroupResponse>(`/groups/${groupId}`, { method: "GET", groupId });
}

export function submitMember(groupId: string, req: SubmitMemberRequest): Promise<SubmitMemberResponse> {
  if (USE_MOCKS) {
    return mockSubmitMember(groupId, req);
  }
  return request<SubmitMemberResponse>(`/groups/${groupId}/members`, {
    method: "POST",
    groupId,
    body: req,
  });
}

export function startPlanning(groupId: string): Promise<StartPlanningResponse> {
  if (USE_MOCKS) {
    return mockStartPlanning(groupId);
  }
  return request<StartPlanningResponse>(`/groups/${groupId}/plan`, {
    method: "POST",
    groupId,
    body: {},
  });
}

export function getPlans(groupId: string): Promise<GetPlansResponse> {
  if (USE_MOCKS) {
    return mockGetPlans(groupId);
  }
  return request<GetPlansResponse>(`/groups/${groupId}/plans`, {
    method: "GET",
    groupId,
  });
}

export function vote(groupId: string, req: VoteRequest): Promise<VoteResponse> {
  if (USE_MOCKS) {
    return mockVote(groupId, req);
  }
  return request<VoteResponse>(`/groups/${groupId}/votes`, {
    method: "POST",
    groupId,
    body: req,
  });
}

export function recordBooking(
  groupId: string,
  memberId: string,
  req: RecordBookingRequest
): Promise<{ ok: boolean }> {
  if (USE_MOCKS) {
    return mockRecordBooking(groupId, memberId, req);
  }
  return request<{ ok: boolean }>(`/groups/${groupId}/journeys/${memberId}`, {
    method: "PUT",
    groupId,
    body: req,
  });
}

export function sendSignal(
  groupId: string,
  memberId: string,
  req: SignalRequest
): Promise<{ ok: boolean }> {
  if (USE_MOCKS) {
    return mockSendSignal(groupId, memberId, req);
  }
  return request<{ ok: boolean }>(`/groups/${groupId}/journeys/${memberId}/signals`, {
    method: "POST",
    groupId,
    body: req,
  });
}

export function getLive(groupId: string): Promise<LiveView> {
  if (USE_MOCKS) {
    return mockGetLive(groupId);
  }
  return request<LiveView>(`/groups/${groupId}/live`, {
    method: "GET",
    groupId,
  });
}

export function respondProposal(
  groupId: string,
  proposalId: string,
  req: RespondRequest
): Promise<{ recorded: boolean }> {
  if (USE_MOCKS) {
    return mockRespondProposal(groupId, proposalId, req);
  }
  return request<{ recorded: boolean }>(`/groups/${groupId}/proposals/${proposalId}/respond`, {
    method: "POST",
    groupId,
    body: req,
  });
}

export function createRoom(req: CreateRoomRequest): Promise<CreateRoomResponse> {
  if (USE_MOCKS) {
    return mockCreateRoom(req);
  }
  return request<CreateRoomResponse>("/rooms", {
    method: "POST",
    auth: "cognito",
    body: req,
  });
}

export function joinRoom(req: JoinRoomRequest): Promise<JoinRoomResponse> {
  if (USE_MOCKS) {
    return mockJoinRoom(req);
  }
  return request<JoinRoomResponse>("/rooms/join", {
    method: "POST",
    auth: "cognito",
    body: req,
  });
}

export function getMyRooms(): Promise<MyRoomsResponse> {
  if (USE_MOCKS) {
    return mockGetMyRooms();
  }
  return request<MyRoomsResponse>("/me/rooms", {
    method: "GET",
    auth: "cognito",
  });
}

export function getRoom(groupId: string): Promise<RoomView> {
  if (USE_MOCKS) {
    return mockGetRoom(groupId);
  }
  return request<RoomView>(`/rooms/${groupId}`, {
    method: "GET",
    auth: "cognito",
  });
}

export function getMessages(
  groupId: string,
  channel: "group" | "private",
  since?: string
): Promise<GetMessagesResponse> {
  if (USE_MOCKS) {
    return mockGetMessages(groupId, channel, since);
  }
  const qs = new URLSearchParams({ channel });
  if (since) {
    qs.set("since", since);
  }
  return request<GetMessagesResponse>(`/rooms/${groupId}/messages?${qs.toString()}`, {
    method: "GET",
    auth: "cognito",
  });
}

export function postMessage(groupId: string, req: PostMessageRequest): Promise<PostMessageResponse> {
  if (USE_MOCKS) {
    return mockPostMessage(groupId, req);
  }
  return request<PostMessageResponse>(`/rooms/${groupId}/messages`, {
    method: "POST",
    auth: "cognito",
    body: req,
  });
}

export function finalizeRoom(groupId: string): Promise<FinalizeResponse> {
  if (USE_MOCKS) {
    return mockFinalizeRoom(groupId);
  }
  return request<FinalizeResponse>(`/rooms/${groupId}/finalize`, {
    method: "POST",
    auth: "cognito",
    body: {},
  });
}
