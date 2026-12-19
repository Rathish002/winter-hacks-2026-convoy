import { Amplify } from "aws-amplify";
import { fetchAuthSession, getCurrentUser, signOut } from "aws-amplify/auth";

export interface AuthUser {
  sub: string;
  name: string;
  email?: string;
}

const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "true";
const USER_POOL_ID = (import.meta.env.VITE_USER_POOL_ID ?? "").trim();
const USER_POOL_CLIENT_ID = (import.meta.env.VITE_USER_POOL_CLIENT_ID ?? "").trim();

export const isCognitoConfigured = !USE_MOCKS && Boolean(USER_POOL_ID && USER_POOL_CLIENT_ID);

if (isCognitoConfigured) {
  Amplify.configure({
    Auth: {
      Cognito: {
        userPoolId: USER_POOL_ID,
        userPoolClientId: USER_POOL_CLIENT_ID,
      },
    },
  });
}

const MOCK_USER: AuthUser = {
  sub: "mock-rohan",
  name: "Rohan",
  email: "rohan@example.com",
};

export function isMockAuth(): boolean {
  return USE_MOCKS;
}

export async function getIdToken(): Promise<string | null> {
  if (USE_MOCKS) {
    return "mock-id-token";
  }
  if (!isCognitoConfigured) {
    return null;
  }
  try {
    const session = await fetchAuthSession();
    return session.tokens?.idToken?.toString() ?? null;
  } catch {
    return null;
  }
}

export async function getAuthUser(): Promise<AuthUser | null> {
  if (USE_MOCKS) {
    return MOCK_USER;
  }
  if (!isCognitoConfigured) {
    return null;
  }
  try {
    const [session, current] = await Promise.all([fetchAuthSession(), getCurrentUser()]);
    const payload = session.tokens?.idToken?.payload ?? {};
    const email = typeof payload.email === "string" ? payload.email : undefined;
    const rawName = typeof payload.name === "string" && payload.name.trim()
      ? payload.name.trim()
      : email?.split("@")[0] ?? current.username;
    const sub = typeof payload.sub === "string" ? payload.sub : current.userId;
    return { sub, name: rawName, email };
  } catch {
    return null;
  }
}

export async function signOutUser(): Promise<void> {
  if (USE_MOCKS || !isCognitoConfigured) {
    return;
  }
  await signOut();
}
