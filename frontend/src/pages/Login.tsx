import { useEffect } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Authenticator } from "@aws-amplify/ui-react";
import { Alert, Button, Card, Stack, Text, Title } from "@mantine/core";
import { isCognitoConfigured, isMockAuth } from "../auth";

interface LocationState {
  from?: string;
}

function RedirectOnAuth({ target }: { target: string }) {
  const navigate = useNavigate();
  useEffect(() => {
    navigate(target, { replace: true });
  }, [navigate, target]);
  return <Text>Signed in — taking you to your rooms…</Text>;
}

export function Login() {
  const navigate = useNavigate();
  const location = useLocation();
  const state = (location.state as LocationState | null) ?? null;
  const target = state?.from || "/home";

  useEffect(() => {
    if (isMockAuth()) {
      navigate(target, { replace: true });
    }
  }, [navigate, target]);

  if (isMockAuth()) {
    return (
      <Card withBorder p="lg">
        <Stack gap="md">
          <Title order={2}>Demo sign-in</Title>
          <Text c="dimmed">Mock mode is active — signing you in as Rohan.</Text>
          <Button onClick={() => navigate(target, { replace: true })}>Continue to rooms</Button>
        </Stack>
      </Card>
    );
  }

  if (!isCognitoConfigured) {
    return (
      <Card withBorder p="lg">
        <Alert color="yellow" title="Cognito is not configured">
          Set <code>VITE_USER_POOL_ID</code> and <code>VITE_USER_POOL_CLIENT_ID</code> in{" "}
          <code>frontend/.env</code> (or run with <code>VITE_USE_MOCKS=true</code>).
        </Alert>
      </Card>
    );
  }

  return (
    <Card withBorder shadow="sm" p={{ base: "md", sm: "xl" }}>
      <Stack gap="md">
        <div>
          <Title order={2}>Sign in to Converge</Title>
          <Text size="sm" c="dimmed">
            Use your email to create a trip room or join one with a 6-character code.
          </Text>
        </div>

        <div
          style={
            {
              "--amplify-colors-brand-primary-80": "#1F4E79",
              "--amplify-colors-brand-primary-90": "#163A5C",
              "--amplify-colors-brand-primary-100": "#0D2339",
            } as React.CSSProperties
          }
        >
          <Authenticator signUpAttributes={["name"]}>
            {() => <RedirectOnAuth target={target} />}
          </Authenticator>
        </div>
      </Stack>
    </Card>
  );
}
