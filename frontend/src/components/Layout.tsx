import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  ActionIcon,
  Anchor,
  AppShell,
  Button,
  Container,
  Group,
  Text,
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

  return (
    <AppShell.Header
      style={{
        backgroundColor: "#1F4E79",
        color: "#FFFFFF",
        borderBottom: "1px solid rgba(255,255,255,0.12)",
      }}
    >
      <Container size="lg" h="100%">
        <Group justify="space-between" align="center" h="100%" wrap="nowrap" gap="xs">
          <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
            <Anchor
              component={Link}
              to="/"
              underline="never"
              c="#FFFFFF"
              fw={700}
              fz="lg"
              style={{ whiteSpace: "nowrap" }}
            >
              Converge
            </Anchor>
            <Text size="xs" c="#E8EEF6" visibleFrom="sm" truncate>
              Get the whole group there, even when winter doesn&apos;t cooperate.
            </Text>
          </Group>

          <Group gap="xs" wrap="nowrap">
            {user ? (
              <Button
                component={Link}
                to="/home"
                size="xs"
                variant="subtle"
                c="#FFFFFF"
              >
                My rooms
              </Button>
            ) : (
              <Button
                component={Link}
                to="/login"
                size="xs"
                variant="subtle"
                c="#FFFFFF"
              >
                Sign in
              </Button>
            )}

            {user && !isMockAuth() ? (
              <Button
                size="xs"
                variant="outline"
                c="#FFFFFF"
                style={{ borderColor: "rgba(255,255,255,0.4)" }}
                onClick={() => void handleSignOut()}
              >
                Sign out
              </Button>
            ) : null}

            <ActionIcon
              variant="subtle"
              c="#FFFFFF"
              size="lg"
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
  return (
    <AppShell header={{ height: { base: 72, sm: 64 } }} padding="md">
      <AppHeader />
      <AppShell.Main>
        <Container size="md" px={{ base: 0, sm: "xs" }}>
          {children}
        </Container>
      </AppShell.Main>
    </AppShell>
  );
}
