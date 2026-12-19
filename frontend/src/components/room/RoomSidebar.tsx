import { Link } from "react-router-dom";
import {
  Avatar,
  Badge,
  Button,
  CopyButton,
  Divider,
  Group,
  Progress,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import type { RoomView } from "@contracts/types";
import citiesData from "@contracts/cities.json";
import { formatInr, formatIstDate } from "../../utils/format";

const CITIES: Record<string, { name: string }> = citiesData;

interface RoomSidebarProps {
  room: RoomView;
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return (parts[0] ?? "?").slice(0, 2).toUpperCase();
}

export function RoomSidebar({ room }: RoomSidebarProps) {
  const readyCount = room.members.filter((m) => m.status === "SUBMITTED").length;
  const totalCount = room.members.length;
  const progressPct = totalCount > 0 ? Math.round((readyCount / totalCount) * 100) : 0;
  const shareUrl =
    typeof window !== "undefined" ? `${window.location.origin}/join/${room.roomCode}` : `/join/${room.roomCode}`;

  return (
    <Stack gap="md">
      <div>
        <Group justify="space-between" align="flex-start" wrap="nowrap" gap="xs">
          <Title order={3} style={{ wordBreak: "break-word" }}>
            {room.group.name}
          </Title>
          <Badge color="converge" variant="light" style={{ flexShrink: 0 }}>
            {room.chatPhase}
          </Badge>
        </Group>

        <Text size="sm" c="dimmed" mt={4}>
          {formatIstDate(room.tripStartEpoch)} – {formatIstDate(room.tripEndEpoch)}
        </Text>
        <Text size="sm" c="dimmed">
          ~{formatInr(room.budgetPerPerson)}/person · Goa (GOA)
        </Text>
        <Text size="xs" c="dimmed">
          Demo timetables are mocked for Goa.
        </Text>
      </div>

      <Group gap="xs" wrap="wrap">
        <Badge size="lg" variant="outline" color="converge" styles={{ label: { letterSpacing: "0.08em" } }}>
          {room.roomCode}
        </Badge>
        <CopyButton value={room.roomCode}>
          {({ copied, copy }) => (
            <Button size="xs" variant={copied ? "filled" : "light"} color={copied ? "teal" : "converge"} onClick={copy}>
              {copied ? "Code copied" : "Copy code"}
            </Button>
          )}
        </CopyButton>
        <CopyButton value={shareUrl}>
          {({ copied, copy }) => (
            <Button size="xs" variant="subtle" color={copied ? "teal" : "converge"} onClick={copy}>
              {copied ? "Link copied" : "Copy link"}
            </Button>
          )}
        </CopyButton>
      </Group>

      <Divider />

      <Stack gap={6}>
        <Group justify="space-between">
          <Text size="sm" fw={600}>
            Members ({totalCount})
          </Text>
          <Text size="xs" c="dimmed">
            {readyCount} of {totalCount} ready
          </Text>
        </Group>
        <Progress
          value={progressPct}
          color={readyCount === totalCount && totalCount > 0 ? "teal" : "converge"}
          aria-label={`${readyCount} of ${totalCount} members ready`}
        />
      </Stack>

      <Stack gap="xs">
        {room.members.map((m) => {
          const isMe = m.memberId === room.me;
          const statusLabel = m.finalized
            ? "Finalized ✓"
            : m.status === "SUBMITTED"
            ? "Ready"
            : "Interviewing";
          const statusColor = m.finalized ? "green" : m.status === "SUBMITTED" ? "teal" : "blue";
          const originLabel = m.origin ? CITIES[m.origin]?.name ?? m.origin : null;

          return (
            <Group key={m.memberId} justify="space-between" wrap="nowrap" gap="xs">
              <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                <Avatar size="sm" radius="xl" color={isMe ? "converge" : "gray"}>
                  {initials(m.name)}
                </Avatar>
                <div style={{ minWidth: 0 }}>
                  <Text size="sm" fw={isMe ? 700 : 500} truncate>
                    {m.name} {isMe ? "(you)" : ""}
                  </Text>
                  {m.status === "SUBMITTED" && originLabel ? (
                    <Text size="xs" c="dimmed" truncate>
                      From {originLabel}
                    </Text>
                  ) : null}
                </div>
              </Group>
              <Badge size="sm" variant="light" color={statusColor} style={{ flexShrink: 0 }}>
                {statusLabel}
              </Badge>
            </Group>
          );
        })}
      </Stack>

      {room.chatPhase === "LOCKED" ? (
        <Button component={Link} to={`/g/${room.group.groupId}/trip`} color="green" fullWidth mih={44}>
          Open live trip
        </Button>
      ) : null}
    </Stack>
  );
}
