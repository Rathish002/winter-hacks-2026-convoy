import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { CreateGroup } from "./pages/CreateGroup";
import { GroupHome } from "./pages/GroupHome";
import { Landing } from "./pages/Landing";
import { Plans } from "./pages/Plans";
import { Preferences } from "./pages/Preferences";
import { TripPlaceholder } from "./pages/TripPlaceholder";

export function App() {
  return (
    <BrowserRouter>
      <Layout>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/new" element={<CreateGroup />} />
          <Route path="/g/:groupId" element={<GroupHome />} />
          <Route path="/g/:groupId/join" element={<Preferences />} />
          <Route path="/g/:groupId/plans" element={<Plans />} />
          <Route path="/g/:groupId/trip" element={<TripPlaceholder />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}

export default App;
