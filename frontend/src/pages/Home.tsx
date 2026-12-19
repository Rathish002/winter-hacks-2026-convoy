import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Alert,
  Badge,
  Button,
  Card,
  CopyButton,
  Group,
  NumberInput,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import type { CreateRoomResponse, MyRoomsResponse } from "@contracts/types";
import { ApiError, createRoom, getMyRooms, joinRoom } from "../api/client";

function istTodayIso(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}

function addDaysIso(isoDate: string, days: number): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

const PHASE_COLOR: Record<string, string> = {
  INTERVIEW: "blue",
  GROUP_CHAT: "teal",
  FINALIZING: "orange",
  LOCKED: "green",
};

export function Home() {
  const navigate = useNavigate();
  const todayIst = istTodayIso();

  const [roomName, setRoomName] = useState("NYE in Goa");
  const [tripStart, setTripStart] = useState(() => addDaysIso(todayIst, 4));
  const [tripEnd, setTripEnd] = useState(() => addDaysIso(todayIst, 7));
  const [budgetPerPerson, setBudgetPerPerson] = useState<number>(5000);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreateRoomResponse | null>(null);

  const [joinCode, setJoinCode] = useState("");
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState<string | null>(null);

  const [myRooms, setMyRooms] = useState<MyRoomsResponse["rooms"]>([]);
  const [loadingRooms, setLoadingRooms] = useState(true);
  const [roomsError, setRoomsError] = useState<string | null>(null);

  const loadRooms = useCallback(async () => {
    try {
      const res = await getMyRooms();
      setMyRooms(res.rooms);
      setRoomsError(null);
    } catch (err) {
      setRoomsError(err instanceof ApiError ? err.error : "Could not load your rooms.");
    } finally {
      setLoadingRooms(false);
    }
  }, []);

  useEffect(() => {
    void loadRooms();
  }, [loadRooms]);

  async function handleCreateRoom(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setCreateError(null);

    if (!roomName.trim()) {
      setCreateError("Please enter a room name.");
      return;
    }
    if (!tripStart || !tripEnd || tripEnd < tripStart) {
      setCreateError("Trip end date must be on or after the start date.");
      return;
    }
    if (tripStart < todayIst || tripEnd < todayIst) {
      setCreateError("Trip dates must be today or in the future.");
      return;
    }
    const startMs = Date.parse(`${tripStart}T00:00:00Z`);
    const endMs = Date.parse(`${tripEnd}T00:00:00Z`);
    if ((endMs - startMs) / 86400000 > 10) {
      setCreateError("Trip length cannot exceed 10 days.");
      return;
    }
    if (budgetPerPerson < 1 || budgetPerPerson > 200000) {
      setCreateError("Budget per person must be between ₹1 and ₹2,00,000.");
      return;
    }

    setCreating(true);
    try {
      const res = await createRoom({
        name: roomName.trim(),
        destination: "GOA",
        tripStart,
        tripEnd,
        budgetPerPerson: Math.round(budgetPerPerson),
      });
      setCreated(res);
      notifications.show({
        title: "Room created",
        message: `Share code ${res.roomCode} with your friends.`,
        color: "green",
      });
      void loadRooms();
    } catch (err) {
      setCreateError(err instanceof ApiError ? err.error : "Could not create room.");
    } finally {
      setCreating(false);
    }
  }

  async function handleJoinRoom(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setJoinError(null);
    const cleaned = joinCode.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (cleaned.length !== 6) {
      setJoinError("Enter a 6-character room code.");
      return;
    }

    setJoining(true);
    try {
      const res = await joinRoom({ roomCode: cleaned });
      navigate(`/room/${res.groupId}`);
    } catch (err) {
      setJoinError(err instanceof ApiError ? err.error : "Could not join room.");
    } finally {
      setJoining(false);
    }
  }

  const shareUrl = created ? `${window.location.origin}/join/${created.roomCode}` : "";

  return (
    <Stack gap="lg">
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
        <Card withBorder shadow="sm" p="lg">
          {created ? (
            <Stack gap="md">
              <Title order={2}>Room ready!</Title>
              <Text size="sm" c="dimmed">
                Share this 6-character code or link with your friends:
              </Text>

              <Card withBorder p="md" ta="center">
                <Text fz={32} fw={800} style={{ letterSpacing: "0.2em" }}>
                  {created.roomCode}
                </Text>
              </Card>

              <Group>
                <CopyButton value={created.roomCode}>
                  {({ copied, copy }) => (
                    <Button variant="light" onClick={copy}>
                      {copied ? "Copied code" : "Copy code"}
                    </Button>
                  )}
                </CopyButton>
                <CopyButton value={shareUrl}>
                  {({ copied, copy }) => (
                    <Button variant="default" onClick={copy}>
                      {copied ? "Copied link" : "Copy share link"}
                    </Button>
                  )}
                </CopyButton>
              </Group>

              <Text size="xs" c="dimmed" style={{ wordBreak: "break-all" }}>
                {shareUrl}
              </Text>

              <Group>
                <Button component={Link} to={`/room/${created.groupId}`} size="md">
                  Enter room
                </Button>
                <Button variant="subtle" onClick={() => setCreated(null)}>
                  Create another
                </Button>
              </Group>
            </Stack>
          ) : (
            <form onSubmit={(e) => void handleCreateRoom(e)}>
              <Stack gap="sm">
                <Title order={2}>Create room</Title>
                <Text size="sm" c="dimmed">
                  Start a chat room for your Goa trip and invite friends with a code.
                </Text>

                {createError ? <Alert color="red">{createError}</Alert> : null}

                <TextInput
                  label="Room name"
                  required
                  maxLength={80}
                  value={roomName}
                  onChange={(e) => setRoomName(e.currentTarget.value)}
                />

                <TextInput
                  label="Destination"
                  value="Goa (GOA)"
                  readOnly
                  description="More destinations soon: demo timetables are mocked for Goa."
                />

                <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="sm">
                  <TextInput
                    label="Trip start (IST)"
                    type="date"
                    required
                    min={todayIst}
                    value={tripStart}
                    onChange={(e) => {
                      const next = e.currentTarget.value;
                      setTripStart(next);
                      if (tripEnd && next > tripEnd) {
                        setTripEnd(next);
                      }
                    }}
                  />
                  <TextInput
                    label="Trip end (IST)"
                    type="date"
                    required
                    min={tripStart || todayIst}
                    value={tripEnd}
                    onChange={(e) => setTripEnd(e.currentTarget.value)}
                  />
                </SimpleGrid>

                <NumberInput
                  label="Approx. budget per person (INR)"
                  prefix="₹"
                  thousandSeparator=","
                  min={1}
                  max={200000}
                  required
                  value={budgetPerPerson}
                  onChange={(val) => setBudgetPerPerson(typeof val === "number" ? val : 5000)}
                />

                <Button type="submit" size="md" loading={creating} mt="xs">
                  Create room
                </Button>
              </Stack>
            </form>
          )}
        </Card>

        <Card withBorder shadow="sm" p="lg">
          <form onSubmit={(e) => void handleJoinRoom(e)}>
            <Stack gap="sm">
              <Title order={2}>Join room</Title>
              <Text size="sm" c="dimmed">
                Paste the 6-character code shared by your trip organiser.
              </Text>

              {joinError ? <Alert color="red">{joinError}</Alert> : null}

              <TextInput
                label="Room code"
                placeholder="e.g. K7M2QX"
                required
                maxLength={6}
                value={joinCode}
                onChange={(e) =>
                  setJoinCode(e.currentTarget.value.replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 6))
                }
                styles={{
                  input: {
                    fontSize: "1.25rem",
                    fontWeight: 700,
                    letterSpacing: "0.18em",
                    textTransform: "uppercase",
                  },
                }}
              />

              <Button type="submit" size="md" variant="light" loading={joining} mt="xs">
                Join room
              </Button>
            </Stack>
          </form>
        </Card>
      </SimpleGrid>

      <Card withBorder shadow="xs" p="lg">
        <Stack gap="sm">
          <Group justify="space-between">
            <Title order={2} fz="h3">
              My rooms
            </Title>
            <Button variant="subtle" size="xs" onClick={() => void loadRooms()} loading={loadingRooms}>
              Refresh
            </Button>
          </Group>

          {roomsError ? <Alert color="red">{roomsError}</Alert> : null}

          {!loadingRooms && myRooms.length === 0 ? (
            <Text size="sm" c="dimmed">
              You haven&apos;t joined any trip rooms yet. Create one or enter a code above.
            </Text>
          ) : (
            <Stack gap="xs">
              {myRooms.map((room) => (
                <Card key={room.groupId} withBorder p="sm">
                  <Group justify="space-between" wrap="wrap" gap="xs">
                    <Group gap="sm">
                      <Text fw={600}>{room.name}</Text>
                      <Badge variant="outline">{room.roomCode}</Badge>
                      <Badge color={PHASE_COLOR[room.chatPhase] ?? "gray"} variant="light">
                        {room.chatPhase.replace("_", " ")}
                      </Badge>
                    </Group>
                    <Button component={Link} to={`/room/${room.groupId}`} size="xs">
                      Open
                    </Button>
                  </Group>
                </Card>
              ))}
            </Stack>
          )}
        </Stack>
      </Card>
    </Stack>
  );
}
