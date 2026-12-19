import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Alert, Button, Card, Loader, Stack, Text, Title } from "@mantine/core";
import { ApiError, joinRoom } from "../api/client";

export function JoinByCode() {
  const { code = "" } = useParams();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const cleaned = code.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (cleaned.length !== 6) {
      setError("Invalid room code in link.");
      return;
    }

    let active = true;
    void joinRoom({ roomCode: cleaned })
      .then((res) => {
        if (active) {
          navigate(`/room/${res.groupId}`, { replace: true });
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err.error : "Could not join room.");
        }
      });
    return () => {
      active = false;
    };
  }, [code, navigate]);

  return (
    <Card withBorder p="lg">
      <Stack gap="md">
        <Title order={2}>Joining room {code.toUpperCase()}…</Title>
        {error ? (
          <>
            <Alert color="red">{error}</Alert>
            <Button component={Link} to="/home" variant="light" w="fit-content">
              Back to My rooms
            </Button>
          </>
        ) : (
          <Stack gap="xs" align="flex-start">
            <Loader size="sm" />
            <Text size="sm" c="dimmed">
              Checking room code and starting your travel interview…
            </Text>
          </Stack>
        )}
      </Stack>
    </Card>
  );
}
