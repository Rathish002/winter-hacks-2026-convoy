export interface GroupSession {
  token: string;
  memberId?: string;
  isOrganiser?: boolean;
}

const memoryFallback = new Map<string, GroupSession>();

function storageKey(groupId: string): string {
  return `converge:group:${groupId}`;
}

export function getSession(groupId: string): GroupSession | null {
  try {
    const raw = window.localStorage.getItem(storageKey(groupId));
    if (raw) {
      const parsed = JSON.parse(raw) as unknown;
      if (parsed && typeof parsed === "object" && "token" in parsed && typeof parsed.token === "string") {
        const session: GroupSession = {
          token: parsed.token,
          memberId: "memberId" in parsed && typeof parsed.memberId === "string" ? parsed.memberId : undefined,
          isOrganiser: "isOrganiser" in parsed && typeof parsed.isOrganiser === "boolean" ? parsed.isOrganiser : undefined,
        };
        memoryFallback.set(groupId, session);
        return session;
      }
    }
  } catch {
    // Fall back to in-memory store when localStorage is unavailable or malformed.
  }
  return memoryFallback.get(groupId) ?? null;
}

export function setSession(groupId: string, session: GroupSession): void {
  memoryFallback.set(groupId, session);
  try {
    window.localStorage.setItem(storageKey(groupId), JSON.stringify(session));
  } catch {
    // Ignore storage quota / privacy mode errors; memoryFallback still holds the session.
  }
}

export function updateSession(groupId: string, patch: Partial<GroupSession>): GroupSession {
  const existing = getSession(groupId);
  const merged: GroupSession = {
    token: patch.token ?? existing?.token ?? "",
    memberId: patch.memberId ?? existing?.memberId,
    isOrganiser: patch.isOrganiser ?? existing?.isOrganiser,
  };
  setSession(groupId, merged);
  return merged;
}

export function captureTokenFromUrl(groupId: string): string | null {
  const url = new URL(window.location.href);
  const tokenFromQuery = url.searchParams.get("t");
  if (tokenFromQuery) {
    updateSession(groupId, { token: tokenFromQuery });
    url.searchParams.delete("t");
    const nextSearch = url.searchParams.toString();
    const cleanUrl = `${url.pathname}${nextSearch ? `?${nextSearch}` : ""}${url.hash}`;
    window.history.replaceState({}, "", cleanUrl);
    return tokenFromQuery;
  }
  return getSession(groupId)?.token ?? null;
}
