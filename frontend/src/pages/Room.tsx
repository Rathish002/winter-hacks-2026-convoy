import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  Alert,
  AppShell,
  Badge,
  Button,
  Card,
  Group,
  Loader,
  Paper,
  Stack,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import type { ChatMessage, RoomView } from "@contracts/types";
import { ApiError, finalizeRoom, getMessages, getRoom, postMessage } from "../api/client";
import { AppHeader } from "../components/Layout";
import { ChatThread } from "../components/room/ChatThread";
import { RoomSidebar } from "../components/room/RoomSidebar";
import { updateSession } from "../session";

function mergeMessages(prev: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  if (incoming.length === 0) {
    return prev;
  }
  const byId = new Map(prev.map((m) => [m.msgId, m]));
  for (const m of incoming) {
    byId.set(m.msgId, m);
  }
  return Array.from(byId.values()).sort((a, b) =>
    a.msgId < b.msgId ? -1 : a.msgId > b.msgId ? 1 : 0
  );
}

export function Room() {
  const { groupId = "" } = useParams();
  const navigate = useNavigate();

  const [room, setRoom] = useState<RoomView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [privateMsgs, setPrivateMsgs] = useState<ChatMessage[]>([]);
  const [groupMsgs, setGroupMsgs] = useState<ChatMessage[]>([]);
  const [sendingChannel, setSendingChannel] = useState<"group" | "private" | null>(null);
  const [finalizing, setFinalizing] = useState(false);

  const [privateWaiting, setPrivateWaiting] = useState(false);
  const [groupWaiting, setGroupWaiting] = useState(false);
  const [mobileTab, setMobileTab] = useState<string | null>("chat");

  const privateSinceRef = useRef<string | undefined>(undefined);
  const groupSinceRef = useRef<string | undefined>(undefined);
  const privateWaitTimerRef = useRef<number | null>(null);
  const groupWaitTimerRef = useRef<number | null>(null);
  const redirectedRef = useRef(false);

  const clearPrivateTyping = useCallback(() => {
    if (privateWaitTimerRef.current !== null) {
      window.clearTimeout(privateWaitTimerRef.current);
      privateWaitTimerRef.current = null;
    }
    setPrivateWaiting(false);
  }, []);

  const clearGroupTyping = useCallback(() => {
    if (groupWaitTimerRef.current !== null) {
      window.clearTimeout(groupWaitTimerRef.current);
      groupWaitTimerRef.current = null;
    }
    setGroupWaiting(false);
  }, []);

  const startTyping = useCallback(
    (channel: "group" | "private") => {
      if (channel === "private") {
        clearPrivateTyping();
        setPrivateWaiting(true);
        privateWaitTimerRef.current = window.setTimeout(() => {
          setPrivateWaiting(false);
          privateWaitTimerRef.current = null;
        }, 20000);
      } else {
        clearGroupTyping();
        setGroupWaiting(true);
        groupWaitTimerRef.current = window.setTimeout(() => {
          setGroupWaiting(false);
          groupWaitTimerRef.current = null;
        }, 20000);
      }
    },
    [clearGroupTyping, clearPrivateTyping]
  );

  const goToTrip = useCallback(
    (meId: string) => {
      if (redirectedRef.current || !groupId) {
        return;
      }
      redirectedRef.current = true;
      updateSession(groupId, { memberId: meId });
      notifications.show({
        color: "green",
        title: "Trip locked!",
        message: "Opening the live trip monitor.",
      });
      navigate(`/g/${groupId}/trip`, { replace: true });
    },
    [groupId, navigate]
  );

  const fetchRoomState = useCallback(async () => {
    if (!groupId) {
      return null;
    }
    try {
      const data = await getRoom(groupId);
      setRoom(data);
      setError(null);
      updateSession(groupId, { memberId: data.me });
      if (data.chatPhase === "LOCKED") {
        goToTrip(data.me);
      }
      return data;
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not load room.");
      return null;
    } finally {
      setLoading(false);
    }
  }, [goToTrip, groupId]);

  const fetchChannelMessages = useCallback(
    async (channel: "group" | "private") => {
      if (!groupId) {
        return;
      }
      const since = channel === "private" ? privateSinceRef.current : groupSinceRef.current;
      try {
        const res = await getMessages(groupId, channel, since);
        if (res.messages.length > 0) {
          const newestId = res.messages[res.messages.length - 1].msgId;
          const hasAgentReply = res.messages.some((m) => m.author === "agent");
          if (channel === "private") {
            privateSinceRef.current = newestId;
            setPrivateMsgs((prev) => mergeMessages(prev, res.messages));
            if (hasAgentReply) {
              clearPrivateTyping();
            }
          } else {
            groupSinceRef.current = newestId;
            setGroupMsgs((prev) => mergeMessages(prev, res.messages));
            if (hasAgentReply) {
              clearGroupTyping();
            }
          }
        }
        let phaseChanged = false;
        setRoom((prev) => {
          if (prev && prev.chatPhase !== res.chatPhase) {
            phaseChanged = true;
            return { ...prev, chatPhase: res.chatPhase };
          }
          return prev;
        });
        if (phaseChanged) {
          void fetchRoomState();
        }
      } catch {
        // Ignore transient polling errors; room poll reports persistent failures
      }
    },
    [clearGroupTyping, clearPrivateTyping, fetchRoomState, groupId]
  );

  useEffect(() => {
    privateSinceRef.current = undefined;
    groupSinceRef.current = undefined;
    redirectedRef.current = false;
    setPrivateMsgs([]);
    setGroupMsgs([]);
    setLoading(true);
    void fetchRoomState().then((data) => {
      if (!data) {
        return;
      }
      void fetchChannelMessages("private");
      if (data.chatPhase !== "INTERVIEW") {
        void fetchChannelMessages("group");
      }
    });
    return () => {
      clearPrivateTyping();
      clearGroupTyping();
    };
  }, [clearGroupTyping, clearPrivateTyping, fetchChannelMessages, fetchRoomState, groupId]);

  const chatPhase = room?.chatPhase ?? "INTERVIEW";

  useEffect(() => {
    if (!groupId || !room) {
      return undefined;
    }

    const pollRoom = () => {
      if (document.visibilityState === "hidden") {
        return;
      }
      void fetchRoomState();
    };

    const pollMsgs = () => {
      if (document.visibilityState === "hidden") {
        return;
      }
      void fetchChannelMessages("private");
      if (chatPhase !== "INTERVIEW") {
        void fetchChannelMessages("group");
      }
    };

    if (chatPhase !== "INTERVIEW" && groupMsgs.length === 0) {
      void fetchChannelMessages("group");
    }

    const roomTimer = window.setInterval(pollRoom, 5000);
    const msgTimer = window.setInterval(pollMsgs, 2500);
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        pollRoom();
        pollMsgs();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      window.clearInterval(roomTimer);
      window.clearInterval(msgTimer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [chatPhase, fetchChannelMessages, fetchRoomState, groupId, groupMsgs.length, room]);

  async function handleSend(channel: "group" | "private", text: string) {
    if (!groupId) {
      return;
    }
    setSendingChannel(channel);
    try {
      await postMessage(groupId, { channel, text });
      startTyping(channel);
      await fetchChannelMessages(channel);
    } catch (err) {
      notifications.show({
        color: "red",
        title: "Message not sent",
        message: err instanceof ApiError ? err.error : "Could not send message.",
      });
    } finally {
      setSendingChannel(null);
    }
  }

  async function handleFinalize() {
    if (!groupId || !room) {
      return;
    }
    setFinalizing(true);
    try {
      const res = await finalizeRoom(groupId);
      setRoom((prev) =>
        prev
          ? {
              ...prev,
              members: prev.members.map((m) =>
                res.finalizedBy.includes(m.memberId) ? { ...m, finalized: true } : m
              ),
              chatPhase: res.locked ? "LOCKED" : prev.chatPhase,
            }
          : prev
      );
      if (res.locked) {
        goToTrip(room.me);
      } else {
        notifications.show({
          color: "teal",
          title: "Finalized",
          message: `${res.finalizedBy.length} of ${res.of} members finalized.`,
        });
      }
    } catch (err) {
      notifications.show({
        color: "red",
        title: "Could not finalize",
        message: err instanceof ApiError ? err.error : "Please try again.",
      });
    } finally {
      setFinalizing(false);
    }
  }

  if (loading) {
    return (
      <AppShell header={{ height: { base: 72, sm: 64 } }} padding="md">
        <AppHeader />
        <AppShell.Main>
          <Card withBorder p="lg" maw={600} mx="auto">
            <Group gap="sm">
              <Loader size="sm" />
              <Text>Loading room…</Text>
            </Group>
          </Card>
        </AppShell.Main>
      </AppShell>
    );
  }

  if (!room) {
    return (
      <AppShell header={{ height: { base: 72, sm: 64 } }} padding="md">
        <AppHeader />
        <AppShell.Main>
          <Card withBorder p="lg" maw={600} mx="auto">
            <Stack gap="md">
              <Alert color="red">{error ?? "Room not found."}</Alert>
              <Button component={Link} to="/home" variant="light" w="fit-content">
                Back to My rooms
              </Button>
            </Stack>
          </Card>
        </AppShell.Main>
      </AppShell>
    );
  }

  const showPrivateAside = room.chatPhase !== "INTERVIEW";
  const meMember = room.members.find((m) => m.memberId === room.me);
  const waitingFriends = room.members.filter((m) => m.status !== "SUBMITTED" && m.memberId !== room.me);

  const mainThread =
    room.chatPhase === "INTERVIEW" ? (
      <Stack gap="sm" h="100%">
        <Group justify="space-between" align="center">
          <div>
            <Title order={4}>Private AI Interview</Title>
            <Text size="xs" c="dimmed">
              Only you and Converge AI can see this interview.
            </Text>
          </div>
          <Badge color="blue" variant="light">
            Private
          </Badge>
        </Group>

        {meMember?.status === "SUBMITTED" ? (
          <Alert color="teal" title={`Waiting for ${waitingFriends.length} friend${waitingFriends.length === 1 ? "" : "s"} to finish`}>
            Your preferences are saved. Group chat opens as soon as{" "}
            {waitingFriends.length > 0 ? waitingFriends.map((m) => m.name).join(", ") : "everyone"} finishes.
          </Alert>
        ) : null}

        <ChatThread
          channel="private"
          messages={privateMsgs}
          meId={room.me}
          members={room.members}
          chatPhase={room.chatPhase}
          waitingForAgent={privateWaiting}
          sending={sendingChannel === "private"}
          placeholder="Reply to Converge AI…"
          inputLabel="Message Converge AI"
          emptyText="Connecting to Converge AI for your quick trip interview…"
          onSend={(text) => handleSend("private", text)}
        />
      </Stack>
    ) : (
      <Stack gap="sm" h="100%">
        <Group justify="space-between" align="center">
          <div>
            <Title order={4}>Group Chat</Title>
            <Text size="xs" c="dimmed">
              Shared trip planning &amp; agreement with your friends.
            </Text>
          </div>
          <Badge color={room.chatPhase === "FINALIZING" ? "green" : "converge"} variant="light">
            {room.chatPhase}
          </Badge>
        </Group>

        <ChatThread
          channel="group"
          messages={groupMsgs}
          meId={room.me}
          members={room.members}
          chatPhase={room.chatPhase}
          waitingForAgent={groupWaiting}
          sending={sendingChannel === "group"}
          finalizing={finalizing}
          placeholder="Message the group…"
          inputLabel="Message group chat"
          emptyText="Opening group summary and best travel plan…"
          onSend={(text) => handleSend("group", text)}
          onFinalize={handleFinalize}
        />
      </Stack>
    );

  const privateAiPanel = (
    <Stack gap="sm" h="100%">
      <div>
        <Title order={5}>Your private AI</Title>
        <Text size="xs" c="dimmed">
          Private suggestions and side-notes just for you.
        </Text>
      </div>
      <ChatThread
        channel="private"
        messages={privateMsgs}
        meId={room.me}
        members={room.members}
        chatPhase={room.chatPhase}
        waitingForAgent={privateWaiting}
        sending={sendingChannel === "private"}
        placeholder="Reply privately (e.g. ok, night train works)…"
        inputLabel="Message your private AI"
        emptyText="No private suggestions yet."
        onSend={(text) => handleSend("private", text)}
      />
    </Stack>
  );

  return (
    <AppShell
      header={{ height: { base: 72, sm: 64 } }}
      navbar={{ width: 290, breakpoint: "md", collapsed: { mobile: true } }}
      aside={{
        width: 340,
        breakpoint: "md",
        collapsed: { desktop: !showPrivateAside, mobile: true },
      }}
      padding="md"
    >
      <AppHeader />

      <AppShell.Navbar p="md">
        <RoomSidebar room={room} />
      </AppShell.Navbar>

      <AppShell.Main>
        <Stack gap="sm" hiddenFrom="md" mb="sm">
          <Tabs value={mobileTab} onChange={setMobileTab} variant="pills">
            <Tabs.List grow>
              <Tabs.Tab value="chat">Chat</Tabs.Tab>
              <Tabs.Tab value="members">Members ({room.members.length})</Tabs.Tab>
              {showPrivateAside ? <Tabs.Tab value="ai">My AI</Tabs.Tab> : null}
            </Tabs.List>
          </Tabs>

          {mobileTab === "members" ? (
            <Paper withBorder p="md" radius="md">
              <RoomSidebar room={room} />
            </Paper>
          ) : mobileTab === "ai" && showPrivateAside ? (
            <Paper withBorder p="md" radius="md">
              {privateAiPanel}
            </Paper>
          ) : (
            <Paper withBorder p="md" radius="md">
              {mainThread}
            </Paper>
          )}
        </Stack>

        <Paper withBorder p="md" radius="md" visibleFrom="md" mih="calc(100vh - 104px)">
          {mainThread}
        </Paper>
      </AppShell.Main>

      {showPrivateAside ? (
        <AppShell.Aside p="md">
          {privateAiPanel}
        </AppShell.Aside>
      ) : null}
    </AppShell>
  );
}
