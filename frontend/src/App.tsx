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
import { Room } from "./pages/Room";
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

function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Layout><Landing /></Layout>} />
      <Route path="/login" element={<Layout><Login /></Layout>} />
      <Route
        path="/home"
        element={
          <Layout>
            <RequireAuth>
              <Home />
            </RequireAuth>
          </Layout>
        }
      />
      <Route
        path="/join/:code"
        element={
          <Layout>
            <RequireAuth>
              <JoinByCode />
            </RequireAuth>
          </Layout>
        }
      />
      <Route
        path="/room/:groupId"
        element={
          <RequireAuth>
            <Room />
          </RequireAuth>
        }
      />
      <Route path="/new" element={<Layout><CreateGroup /></Layout>} />
      <Route path="/g/:groupId" element={<Layout><GroupHome /></Layout>} />
      <Route path="/g/:groupId/join" element={<Layout><Preferences /></Layout>} />
      <Route path="/g/:groupId/plans" element={<Layout><Plans /></Layout>} />
      <Route path="/g/:groupId/trip" element={<Layout><Trip /></Layout>} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

export default App;
