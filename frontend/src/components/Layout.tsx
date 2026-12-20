import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  ActionIcon,
  AppShell,
  Container,
  Group,
  useComputedColorScheme,
  useMantineColorScheme,
} from "@mantine/core";
import { getAuthUser, isMockAuth, signOutUser, type AuthUser } from "../auth";

interface LayoutProps {
  children: ReactNode;
}

export function AppHeader() {
  const { setColorScheme } = useMantineColorScheme();
  const computedScheme = useComputedColorScheme("light", { getInitialValueInEffect: true });
  const [user, setUser] = useState<AuthUser | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  useEffect(() => {
    let active = true;
    void getAuthUser().then((u) => {
      if (active) {
        setUser(u);
      }
    });
    return () => {
      active = false;
    };
  }, [location.pathname]);

  async function handleSignOut() {
    await signOutUser();
    setUser(null);
    navigate("/");
  }

  const onTrip = /^\/g\/[^/]+\/trip\/?$/.test(location.pathname);
  const momentsOpen = onTrip && searchParams.get("panel") === "moments";

  function toggleMoments() {
    const next = new URLSearchParams(searchParams);
    if (momentsOpen) {
      next.delete("panel");
    } else {
      next.set("panel", "moments");
    }
    setSearchParams(next, { replace: true });
  }

  return (
    <AppShell.Header
      className="app-topbar"
      style={{ background: "linear-gradient(90deg, #163A5C 0%, #1F4E79 55%, #24598A 100%)", color: "#FFFFFF" }}
    >
      <Container size={onTrip ? "100%" : "lg"} h="100%" px={{ base: "sm", sm: "md" }}>
        <Group justify="space-between" align="center" h="100%" wrap="nowrap" gap="md">
          <Group gap="md" wrap="nowrap" style={{ minWidth: 0 }}>
            <Link to="/" className="topbar-brand">
              <span className="topbar-logo" aria-hidden="true">
                ❄
              </span>
              <span className="topbar-brand-text">
                <span className="topbar-name">Converge</span>
                <span className="topbar-tagline">Get the whole group there, even when winter doesn&apos;t cooperate.</span>
              </span>
            </Link>
            {onTrip ? (
              <span className="topbar-context">
                <span className="live-dot" aria-hidden="true" /> Live trip
              </span>
            ) : null}
          </Group>

          <Group gap={6} wrap="nowrap">
            {onTrip ? (
              <button
                type="button"
                className={`topbar-moments${momentsOpen ? " is-open" : ""}`}
                aria-pressed={momentsOpen}
                onClick={toggleMoments}
              >
                {momentsOpen ? "← Live status" : "📸 Moments"}
              </button>
            ) : null}

            {user ? (
              <Link to="/home" className="topbar-link">
                My rooms
              </Link>
            ) : (
              <Link to="/login" className="topbar-link">
                Sign in
              </Link>
            )}

            {user && !isMockAuth() ? (
              <button type="button" className="topbar-link topbar-outline" onClick={() => void handleSignOut()}>
                Sign out
              </button>
            ) : null}

            <ActionIcon
              variant="subtle"
              c="#FFFFFF"
              size="lg"
              radius="xl"
              aria-label={`Switch to ${computedScheme === "dark" ? "light" : "dark"} mode`}
              title={`Switch to ${computedScheme === "dark" ? "light" : "dark"} mode`}
              onClick={() => setColorScheme(computedScheme === "dark" ? "light" : "dark")}
            >
              <span aria-hidden="true">{computedScheme === "dark" ? "☀" : "🌙"}</span>
            </ActionIcon>
          </Group>
        </Group>
      </Container>
    </AppShell.Header>
  );
}

export function Layout({ children }: LayoutProps) {
  // The live trip monitor is a map + side-panel dashboard, so it uses the full screen width.
  const wide = /\/trip\/?$/.test(useLocation().pathname);
  return (
    <AppShell header={{ height: { base: 72, sm: 64 } }} padding="md">
      <AppHeader />
      <AppShell.Main>
        <Container size={wide ? "100%" : "md"} px={{ base: 0, sm: "xs" }}>
          {children}
        </Container>
      </AppShell.Main>
    </AppShell>
  );
}
