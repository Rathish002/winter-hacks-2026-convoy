import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Alert, Badge, Button, Card, Group, Loader, Stack, Text, Title } from "@mantine/core";
import type { RoomView } from "@contracts/types";
import { ApiError, getRoom } from "../api/client";
import { formatInr, formatIstDate } from "../utils/format";

export function RoomPlaceholder() {
  const { groupId = "" } = useParams();
  const [room, setRoom] = useState<RoomView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!groupId) {
      return;
    }
    let active = true;
    void getRoom(groupId)
      .then((res) => {
        if (active) {
          setRoom(res);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err.error : "Could not load room.");
        }
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [groupId]);

  if (loading) {
    return (
      <Card withBorder p="lg">
        <Group gap="sm">
          <Loader size="sm" />
          <Text>Loading room…</Text>
        </Group>
      </Card>
    );
  }

  if (!room) {
    return (
      <Card withBorder p="lg">
        <Stack gap="md">
          <Alert color="red">{error ?? "Room not found."}</Alert>
          <Button component={Link} to="/home" variant="light" w="fit-content">
            Back to My rooms
          </Button>
        </Stack>
      </Card>
    );
  }

  return (
    <Stack gap="md">
      <Card withBorder p="lg">
        <Stack gap="sm">
          <Group justify="space-between">
            <div>
              <Title order={2}>{room.group.name}</Title>
              <Text size="sm" c="dimmed">
                Code: <strong>{room.roomCode}</strong> · Goa (GOA) ·{" "}
                {formatIstDate(room.tripStartEpoch)} – {formatIstDate(room.tripEndEpoch)} · ~
                {formatInr(room.budgetPerPerson)}/person
              </Text>
            </div>
            <Badge color="converge" variant="light" size="lg">
              {room.chatPhase}
            </Badge>
          </Group>

          <Alert color="blue" title="Room chat UI coming in V7">
            Your private AI interview &amp; 3-pane group chat room will live here in V7.
          </Alert>
        </Stack>
      </Card>

      <Card withBorder p="lg">
        <Stack gap="xs">
          <Title order={3}>Members ({room.members.length})</Title>
          {room.members.map((m) => (
            <Group key={m.memberId} justify="space-between">
              <Text>
                {m.name} {m.memberId === room.me ? <strong>(you)</strong> : null}
              </Text>
              <Badge color={m.finalized ? "green" : m.status === "SUBMITTED" ? "teal" : "blue"} variant="light">
                {m.finalized ? "Finalized ✓" : m.status}
              </Badge>
            </Group>
          ))}
        </Stack>
      </Card>
    </Stack>
  );
}
