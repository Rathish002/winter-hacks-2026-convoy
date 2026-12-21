import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  Badge,
  Box,
  Button,
  Card,
  Group,
  Loader,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  useComputedColorScheme,
} from "@mantine/core";
import {
  CHAT_TEXT_MAX,
  type ChatMessage,
  type ChatPhase,
  type GroupSummaryEntry,
  type RoomMemberSummary,
} from "@contracts/types";
import citiesData from "@contracts/cities.json";
import { formatInr, formatIstDate, formatIstDateTime } from "../../utils/format";
import { useSpeechInput } from "../../utils/useSpeechInput";

const CITIES: Record<string, { name: string }> = citiesData;

interface ChatThreadProps {
  channel: "group" | "private";
  messages: ChatMessage[];
  meId: string;
  members: RoomMemberSummary[];
  chatPhase: ChatPhase;
  waitingForAgent: boolean;
  sending: boolean;
  finalizing?: boolean;
  disabled?: boolean;
  placeholder: string;
  inputLabel: string;
  emptyText: string;
  onSend: (text: string) => Promise<void>;
  onFinalize?: () => Promise<void>;
}

/** C3: a suggestion with data.chipInInr asks this member to chip in that many rupees. */
function readChipIn(data: unknown): number | null {
  if (!data || typeof data !== "object") return null;
  const v = (data as { chipInInr?: unknown }).chipInInr;
  return typeof v === "number" && v > 0 ? v : null;
}

function readChoices(data: Record<string, unknown> | null): string[] {
  if (!data || !Array.isArray(data.choices)) {
    return [];
  }
  return data.choices.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

function readSummaryMembers(data: Record<string, unknown> | null): GroupSummaryEntry[] {
  if (!data || !Array.isArray(data.members)) {
    return [];
  }
  return data.members.filter(
    (m): m is GroupSummaryEntry =>
      Boolean(m && typeof m === "object" && typeof (m as GroupSummaryEntry).name === "string")
  );
}

export function ChatThread({
  channel,
  messages,
  meId,
  members,
  chatPhase,
  waitingForAgent,
  sending,
  finalizing = false,
  disabled = false,
  placeholder,
  inputLabel,
  emptyText,
  onSend,
  onFinalize,
}: ChatThreadProps) {
  const [draft, setDraft] = useState("");
  const voice = useSpeechInput((text) => setDraft(text.slice(0, CHAT_TEXT_MAX)));
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const atBottomRef = useRef(true);
  const colorScheme = useComputedColorScheme("light", { getInitialValueInEffect: true });
  const isDark = colorScheme === "dark";

  const visibleMessages =
    channel === "group" ? messages.filter((m) => m.kind !== "suggestion") : messages;

  const memberNames = new Map(members.map((m) => [m.memberId, m.name]));
  const meMember = members.find((m) => m.memberId === meId);
  const waitingFinalizers = members.filter((m) => !m.finalized).map((m) => m.name);

  let latestAgentChoiceMsgId: string | null = null;
  for (let i = visibleMessages.length - 1; i >= 0; i -= 1) {
    const m = visibleMessages[i];
    if (m.author === "agent" && readChoices(m.data).length > 0) {
      latestAgentChoiceMsgId = m.msgId;
      break;
    }
  }
  const lastMsg = visibleMessages[visibleMessages.length - 1];
  const canClickLatestChips = Boolean(
    latestAgentChoiceMsgId &&
      lastMsg &&
      lastMsg.msgId === latestAgentChoiceMsgId &&
      !waitingForAgent &&
      !sending &&
      !disabled
  );

  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !atBottomRef.current) {
      return;
    }
    el.scrollTop = el.scrollHeight;
  }, [visibleMessages.length, waitingForAgent]);

  function handleScroll() {
    const el = scrollRef.current;
    if (!el) {
      return;
    }
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    atBottomRef.current = distanceFromBottom < 64;
  }

  async function submitText(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending || disabled) {
      return;
    }
    atBottomRef.current = true;
    await onSend(trimmed);
  }

  async function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!text) {
      return;
    }
    voice.stop();                     // late speech results must not refill the emptied box
    setDraft("");
    await submitText(text);
  }

  const hasFinalizeCard = visibleMessages.some((m) => m.kind === "finalize");

  return (
    <Stack gap="sm" h="100%" style={{ minHeight: 0 }}>
      <Box
        ref={scrollRef}
        onScroll={handleScroll}
        aria-live="polite"
        style={{
          flex: 1,
          minHeight: 280,
          maxHeight: "calc(100vh - 280px)",
          overflowY: "auto",
          padding: "8px 4px",
        }}
      >
        {visibleMessages.length === 0 ? (
          <Text size="md" c="dimmed" ta="center" py="xl">
            {emptyText}
          </Text>
        ) : (
          <Stack gap="sm">
            {visibleMessages.map((msg) => {
              const isUser = msg.author === meId;
              const isSystem = msg.kind === "system";
              const isSuggestion = msg.kind === "suggestion";
              const isFinalize = msg.kind === "finalize";
              const choices = readChoices(msg.data);
              const summaryMembers =
                msg.kind === "summary" && channel === "group" ? readSummaryMembers(msg.data) : [];

              if (isSystem) {
                return (
                  <Box key={msg.msgId} ta="center" px="sm" py={4}>
                    <Text size="sm" c="dimmed" fw={500}>
                      {msg.text}
                    </Text>
                  </Box>
                );
              }

              const authorLabel = isUser
                ? "You"
                : msg.author === "agent"
                ? "Converge AI"
                : memberNames.get(msg.author) ?? msg.author;

              const bubbleBg = isUser
                ? "#1F4E79"
                : isSuggestion
                ? isDark
                  ? "#332811"
                  : "#FFF8EB"
                : isFinalize
                ? isDark
                  ? "#173324"
                  : "#EEF8F1"
                : isDark
                ? "#1E2630"
                : "#F4F7FB";

              const bubbleBorder = isSuggestion
                ? "1px solid #F2A93B"
                : isFinalize
                ? "1px solid #3C8D5A"
                : isUser
                ? "none"
                : isDark
                ? "1px solid rgba(255,255,255,0.12)"
                : "1px solid #D5E0EC";

              return (
                <Box
                  key={msg.msgId}
                  style={{
                    display: "flex",
                    justifyContent: isUser ? "flex-end" : "flex-start",
                  }}
                >
                  <Card
                    p="sm"
                    radius="md"
                    style={{
                      maxWidth: summaryMembers.length > 0 ? "100%" : "88%",
                      width: summaryMembers.length > 0 ? "100%" : undefined,
                      backgroundColor: bubbleBg,
                      color: isUser ? "#FFFFFF" : undefined,
                      border: bubbleBorder,
                    }}
                  >
                    <Stack gap={6}>
                      <Group justify="space-between" gap="xs" wrap="nowrap">
                        <Text size="xs" fw={700} c={isUser ? "#E8EEF6" : "dimmed"}>
                          {authorLabel}
                        </Text>
                        <Text size="xs" c={isUser ? "#E8EEF6" : "dimmed"}>
                          {formatIstDateTime(msg.ts)}
                        </Text>
                      </Group>

                      {isSuggestion ? (
                        <Badge color="yellow" variant="light" w="fit-content">
                          {readChipIn(msg.data) !== null
                            ? `Chip-in request · ${formatInr(readChipIn(msg.data) ?? 0)}`
                            : "Private suggestion"}
                        </Badge>
                      ) : null}

                      <Text size="md" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                        {msg.text}
                      </Text>

                      {summaryMembers.length > 0 ? (
                        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="xs" mt={4}>
                          {summaryMembers.map((entry) => (
                            <Card key={entry.memberId} withBorder p="xs" radius="sm">
                              <Stack gap={2}>
                                <Text size="sm" fw={700}>
                                  {entry.name}
                                </Text>
                                <Text size="sm">
                                  From {CITIES[entry.origin]?.name ?? entry.origin} ({entry.origin})
                                </Text>
                                <Text size="xs" c="dimmed">
                                  Modes: {entry.modes.join(", ")} · Budget: {formatInr(entry.budget)}
                                </Text>
                                <Text size="xs" c="dimmed">
                                  {entry.earliestDepart
                                    ? `Earliest: ${formatIstDate(entry.earliestDepart)}`
                                    : "Flexible start"}
                                  {entry.noOvernight ? " · No overnight" : ""}
                                </Text>
                              </Stack>
                            </Card>
                          ))}
                        </SimpleGrid>
                      ) : null}

                      {choices.length > 0 ? (
                        <Group gap="xs" mt={4}>
                          {choices.map((choice) => (
                            <Button
                              key={choice}
                              size="sm"
                              variant="light"
                              color={isSuggestion ? "yellow" : "converge"}
                              mih={40}
                              disabled={!canClickLatestChips || msg.msgId !== latestAgentChoiceMsgId}
                              onClick={() => void submitText(choice)}
                            >
                              {choice}
                            </Button>
                          ))}
                        </Group>
                      ) : null}

                      {isFinalize && onFinalize ? (
                        <Stack gap="xs" mt={4}>
                          {meMember?.finalized ? (
                            <Text size="sm" fw={600} c="green">
                              {waitingFinalizers.length > 0
                                ? `You finalized · waiting for ${waitingFinalizers.join(", ")}`
                                : "All finalized! Locking trip…"}
                            </Text>
                          ) : (
                            <Button
                              size="md"
                              color="green"
                              mih={44}
                              loading={finalizing}
                              disabled={chatPhase !== "FINALIZING"}
                              onClick={() => void onFinalize()}
                            >
                              FINALIZE
                            </Button>
                          )}
                        </Stack>
                      ) : null}
                    </Stack>
                  </Card>
                </Box>
              );
            })}

            {!hasFinalizeCard && channel === "group" && chatPhase === "FINALIZING" && onFinalize ? (
              <Card withBorder p="sm" radius="md">
                <Stack gap="xs">
                  <Text size="md" fw={600}>
                    Everyone&apos;s on board — press FINALIZE to lock the trip.
                  </Text>
                  {meMember?.finalized ? (
                    <Text size="sm" fw={600} c="green">
                      {waitingFinalizers.length > 0
                        ? `You finalized · waiting for ${waitingFinalizers.join(", ")}`
                        : "All finalized! Locking trip…"}
                    </Text>
                  ) : (
                    <Button size="md" color="green" mih={44} loading={finalizing} onClick={() => void onFinalize()}>
                      FINALIZE
                    </Button>
                  )}
                </Stack>
              </Card>
            ) : null}

            {waitingForAgent ? (
              <Group gap="xs" px="sm" py={4}>
                <Loader size="xs" type="dots" />
                <Text size="sm" c="dimmed">
                  Converge AI is typing…
                </Text>
              </Group>
            ) : null}
          </Stack>
        )}
      </Box>

      <form onSubmit={(e) => void handleFormSubmit(e)}>
        <Group align="flex-end" gap="xs" wrap="nowrap">
          <TextInput
            label={inputLabel}
            aria-label={inputLabel}
            placeholder={placeholder}
            value={draft}
            onChange={(e) => setDraft(e.currentTarget.value)}
            maxLength={CHAT_TEXT_MAX}
            disabled={disabled || sending}
            style={{ flex: 1 }}
            styles={{ input: { fontSize: "16px", minHeight: "42px" } }}
          />
          {voice.supported ? (
            <Button
              type="button"
              mih={42}
              variant={voice.listening ? "filled" : "light"}
              color={voice.listening ? "red" : undefined}
              disabled={disabled || sending}
              onClick={() => (voice.listening ? voice.stop() : voice.start(draft))}
              aria-label={voice.listening ? "Stop voice input" : "Speak your message"}
              title={voice.listening ? "Listening… tap to stop" : "Speak your message"}
            >
              {voice.listening ? "■" : "🎤"}
            </Button>
          ) : null}
          <Button type="submit" mih={42} loading={sending} disabled={disabled || !draft.trim()}>
            Send
          </Button>
        </Group>
        {voice.listening ? (
          <Text size="xs" c="red" mt={4}>
            Listening… speak, then check the text and press Send.
          </Text>
        ) : voice.error ? (
          <Text size="xs" c="dimmed" mt={4}>
            {voice.error}
          </Text>
        ) : null}
      </form>
    </Stack>
  );
}
