import { Suspense, lazy } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { InsecureBanner, Loading } from "../components/ui";
import { LoginPage } from "../pages/Login";
import { useAuth } from "./context";

const BansPage = lazy(() => import("../pages/Bans").then((m) => ({ default: m.BansPage })));
const BotsPage = lazy(() => import("../pages/Bots").then((m) => ({ default: m.BotsPage })));
const CostPage = lazy(() => import("../pages/Cost").then((m) => ({ default: m.CostPage })));
const KnowledgePage = lazy(() => import("../pages/Knowledge").then((m) => ({ default: m.KnowledgePage })));
const OverviewPage = lazy(() => import("../pages/Overview").then((m) => ({ default: m.OverviewPage })));
const PlaygroundPage = lazy(() => import("../pages/Playground").then((m) => ({ default: m.PlaygroundPage })));
const ProvidersPage = lazy(() => import("../pages/Providers").then((m) => ({ default: m.ProvidersPage })));
const RequestsPage = lazy(() => import("../pages/Requests").then((m) => ({ default: m.RequestsPage })));
const SettingsPage = lazy(() => import("../pages/Settings").then((m) => ({ default: m.SettingsPage })));
const AdminsPage = lazy(() => import("../pages/Admins").then((m) => ({ default: m.AdminsPage })));

const LINKS: [string, string][] = [
  ["/", "Overview"],
  ["/bots", "Bots"],
  ["/knowledge", "Knowledge"],
  ["/requests", "Requests"],
  ["/bans", "Bans"],
  ["/playground", "Playground"],
  ["/cost", "Cost analysis"],
  ["/providers", "Providers & pricing"],
  ["/settings", "Settings"],
  ["/admins", "Admins"],
];

function Shell() {
  const { admin, insecure, signOut } = useAuth();
  return (
    <div className="shell">
      <nav className="nav" aria-label="Main">
        <div className="brand">Chatbot admin</div>
        {LINKS.map(([to, label]) => (
          <NavLink key={to} to={to} end={to === "/"}>
            {label}
          </NavLink>
        ))}
        <div className="spacer" />
        <div className="hint" style={{ padding: "0 10px", wordBreak: "break-all" }}>
          {admin?.email}
        </div>
        <button className="small" onClick={() => void signOut()}>
          Sign out
        </button>
      </nav>
      <main className="main">
        {insecure && <InsecureBanner />}
        <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/bots/*" element={<BotsPage />} />
          <Route path="/knowledge" element={<KnowledgePage />} />
          <Route path="/requests" element={<RequestsPage />} />
          <Route path="/bans" element={<BansPage />} />
          <Route path="/playground" element={<PlaygroundPage />} />
          <Route path="/cost" element={<CostPage />} />
          <Route path="/providers" element={<ProvidersPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/admins" element={<AdminsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
      </main>
    </div>
  );
}

export function App() {
  const { admin, loading, insecure } = useAuth();
  if (loading) return <div style={{ padding: 24 }}><Loading label="Checking session" /></div>;
  if (!admin) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage insecure={insecure} />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route path="*" element={<Shell />} />
    </Routes>
  );
}

