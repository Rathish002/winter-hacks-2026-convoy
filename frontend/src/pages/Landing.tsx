import { Link } from "react-router-dom";
import { Badge, Button, Card, Group, SimpleGrid, Stack, Text, Title } from "@mantine/core";
import { isMockAuth } from "../auth";

export function Landing() {
  const ctaTarget = isMockAuth() ? "/home" : "/login";

  return (
    <Stack gap="lg">
      <Card withBorder shadow="sm" p={{ base: "md", sm: "xl" }}>
        <Stack gap="md">
          <Badge color="converge" variant="light" w="fit-content">
            Goa winter group planner
          </Badge>
          <Title order={1}>Plan a group trip to Goa that survives winter fog</Title>
          <Text size="md" c="dimmed">
            Friends starting from six Indian cities? Share one 6-character room code. Everyone chats
            privately with our AI planner, negotiates fair compromises together, and gets live delay
            forecasts and Plan B reroutes if winter fog slows a train or flight.
          </Text>
          <Group>
            <Button component={Link} to={ctaTarget} size="md" mih={44}>
              Get started
            </Button>
            <Button component={Link} to="/new" size="md" variant="default">
              Classic form flow
            </Button>
          </Group>
        </Stack>
      </Card>

      <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
        <Card withBorder shadow="xs" p="md">
          <Stack gap="xs">
            <Badge variant="filled" color="converge" circle size="lg">
              1
            </Badge>
            <Title order={3}>Create or join a room</Title>
            <Text size="sm" c="dimmed">
              Sign in, set trip dates and a target budget for Goa, and share your 6-character room code.
            </Text>
          </Stack>
        </Card>

        <Card withBorder shadow="xs" p="md">
          <Stack gap="xs">
            <Badge variant="filled" color="converge" circle size="lg">
              2
            </Badge>
            <Title order={3}>Private AI interview</Title>
            <Text size="sm" c="dimmed">
              Each friend chats privately with the planner about their starting city, budget, and timing.
            </Text>
          </Stack>
        </Card>

        <Card withBorder shadow="xs" p="md">
          <Stack gap="xs">
            <Badge variant="filled" color="converge" circle size="lg">
              3
            </Badge>
            <Title order={3}>Converge &amp; monitor</Title>
            <Text size="sm" c="dimmed">
              Review fog-scored plans together, press Finalize, and track live delays &amp; hub reroutes.
            </Text>
          </Stack>
        </Card>
      </SimpleGrid>
    </Stack>
  );
}
