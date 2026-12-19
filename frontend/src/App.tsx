import { useEffect, useState, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Card, Group, Loader, Text } from "@mantine/core";
import { getAuthUser, isMockAuth } from "./auth";
import { Layout } from "./components/Layout";
import { CreateGroup } from "./pages/CreateGroup";
import { GroupHome } from "./pages/GroupHome";
import { Home } from "./pages/Home";
import { JoinByCode } from "./pages/JoinByCode";
import { Landing } from "./pages/Landing";
import { Login } from "./pages/Login";
import { Plans } from "./pages/Plans";
import { Preferences } from "./pages/Preferences";
import { RoomPlaceholder } from "./pages/RoomPlaceholder";
import { Trip } from "./pages/Trip";

function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation();
  const [status, setStatus] = useState<"checking" | "ok" | "unauth">(
    isMockAuth() ? "ok" : "checking"
  );

  useEffect(() => {
    if (isMockAuth()) {
      setStatus("ok");
      return;
    }
    let active = true;
    void getAuthUser().then((user) => {
      if (active) {
        setStatus(user ? "ok" : "unauth");
      }
    });
    return () => {
      active = false;
    };
  }, [location.pathname]);

  if (status === "checking") {
    return (
      <Card withBorder p="lg">
        <Group gap="sm">
          <Loader size="sm" />
          <Text>Checking session…</Text>
        </Group>
      </Card>
    );
  }

  if (status === "unauth") {
    return <Navigate to="/login" state={{ from: `${location.pathname}${location.search}` }} replace />;
  }

  return <>{children}</>;
}

export function App() {
  return (
    <BrowserRouter>
      <Layout>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route
            path="/home"
            element={
              <RequireAuth>
                <Home />
              </RequireAuth>
            }
          />
          <Route
            path="/join/:code"
            element={
              <RequireAuth>
                <JoinByCode />
              </RequireAuth>
            }
          />
          <Route
            path="/room/:groupId"
            element={
              <RequireAuth>
                <RoomPlaceholder />
              </RequireAuth>
            }
          />
          <Route path="/new" element={<CreateGroup />} />
          <Route path="/g/:groupId" element={<GroupHome />} />
          <Route path="/g/:groupId/join" element={<Preferences />} />
          <Route path="/g/:groupId/plans" element={<Plans />} />
          <Route path="/g/:groupId/trip" element={<Trip />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}

export default App;
