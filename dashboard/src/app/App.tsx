import { Suspense, lazy, useState } from "react";
import { Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import type { Area } from "../api/types";
import { NoAccess, RequireAccess } from "../components/access";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Banner, BrandLockup, InsecureBanner, Loading, OfflineBanner } from "../components/ui";
import { Access } from "../lib/access";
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
const AccountPage = lazy(() => import("../pages/Account").then((m) => ({ default: m.AccountPage })));
const SecurityPage = lazy(() => import("../pages/Security").then((m) => ({ default: m.SecurityPage })));

// Each entry with an area is shown only when the account can at least view it; entries without one
// are for everyone signed in. Overview reads the request log.
const NAV: { label: string; items: { to: string; label: string; area?: Area }[] }[] = [
  { label: "Operate", items: [{ to: "/", label: "Overview", area: "requests" }, { to: "/requests", label: "Requests", area: "requests" }, { to: "/bans", label: "Bans", area: "bans" }] },
  { label: "Content", items: [{ to: "/bots", label: "Bots", area: "bots" }, { to: "/knowledge", label: "Knowledge", area: "knowledge" }, { to: "/playground", label: "Playground", area: "playground" }] },
  { label: "Spend", items: [{ to: "/cost", label: "Cost analysis", area: "cost" }, { to: "/providers", label: "Providers & pricing", area: "providers" }] },
  { label: "System", items: [{ to: "/settings", label: "Settings", area: "settings" }, { to: "/users", label: "Users", area: "users" }, { to: "/security", label: "Access and security" }] },
];

/** Overview when the account can read it, otherwise the first page it can open. */
function Home() {
  const { can } = useAuth();
  if (can("requests", "view")) return <OverviewPage />;
  // Only area pages count: a user who can open none of them gets the explanation, not the security page.
  const first = NAV.flatMap((g) => g.items).find((i) => i.to !== "/" && i.area && can(i.area, "view"));
  return first ? <Navigate to={first.to} replace /> : <NoAccess />;
}

function Shell() {
  const { admin, access, can, insecure, notice, dismissNotice, signOut, recoveryCodesLeft } = useAuth();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [hideTotpNudge, setHideTotpNudge] = useState(false);
  const [hideCodesNudge, setHideCodesNudge] = useState(false);
  const groups = NAV.map((g) => ({ ...g, items: g.items.filter((i) => !i.area || can(i.area, "view")) })).filter((g) => g.items.length > 0);
  return (
    <div className="shell">
      <a className="skip-link" href="#content">
        Skip to content
      </a>
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="sidebar-top">
          <Link to="/" className="brand" onClick={() => setMenuOpen(false)}>
            <BrandLockup tagline="Console" />
          </Link>
          <button type="button" className="menu-toggle small" aria-expanded={menuOpen} aria-controls="main-nav" onClick={() => setMenuOpen((o) => !o)}>
            {menuOpen ? "Close" : "Menu"}
          </button>
        </div>
        <nav className="nav-body" id="main-nav" aria-label="Main">
          {groups.map((group) => (
            <div key={group.label} className="nav-group">
              <div className="nav-label" id={`nav-${group.label}`}>
                {group.label}
              </div>
              <ul aria-labelledby={`nav-${group.label}`}>
                {group.items.map((item) => (
                  <li key={item.to}>
                    <NavLink to={item.to} end={item.to === "/"} onClick={() => setMenuOpen(false)}>
                      {item.label}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </nav>
        <div className="nav-foot">
          <span className="avatar" aria-hidden="true">
            {admin?.email.charAt(0) ?? "?"}
          </span>
          <Link to="/account" className="who" onClick={() => setMenuOpen(false)}>
            <div className="who-email" title={admin?.email}>
              {admin?.email}
            </div>
            <div className="who-role">
              {Access.roleInfo[access.role].label}
              <span className="sr-only"> · Your account</span>
            </div>
          </Link>
          <button type="button" className="small" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="main" id="content" tabIndex={-1}>
        <div className="main-inner">
          <OfflineBanner />
          {insecure && <InsecureBanner />}
          {notice && (
            <Banner tone="warn">
              <div className="row between">
                <span>{notice}</span>
                <button type="button" className="small ghost" onClick={dismissNotice}>Dismiss</button>
              </div>
            </Banner>
          )}
          {admin && !admin.totp_enrolled && admin.totp_enforced && (
            <Banner tone="bad">
              Two-factor sign-in is required for your account. <Link to="/account">Set it up now</Link>; you cannot skip it at your next sign-in.
            </Banner>
          )}
          {admin && !admin.totp_enrolled && !admin.totp_enforced && !hideTotpNudge && (
            <Banner tone="warn">
              <div className="row between">
                <span>Two-factor sign-in is off for your account. <Link to="/account">Set it up</Link> to protect it if your password leaks.</span>
                <button type="button" className="small ghost" onClick={() => setHideTotpNudge(true)}>Dismiss</button>
              </div>
            </Banner>
          )}
          {/* Running low after using codes. With none made at all, Access and security asks instead of every page. */}
          {admin?.totp_enrolled && recoveryCodesLeft > 0 && recoveryCodesLeft <= 2 && !hideCodesNudge && location.pathname !== "/security" && (
            <Banner tone="warn">
              <div className="row between">
                <span>
                  You have {recoveryCodesLeft} recovery {recoveryCodesLeft === 1 ? "code" : "codes"} left.{" "}
                  <Link to="/security">Make a new set</Link> so you can still sign in if you lose your phone.
                </span>
                <button type="button" className="small ghost" onClick={() => setHideCodesNudge(true)}>Dismiss</button>
              </div>
            </Banner>
          )}
          {/* A crash in one page keeps the navigation; moving to another page clears it. */}
          <ErrorBoundary scope="page" resetKey={location.pathname}>
            <Suspense fallback={<Loading />}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/bots/*" element={<RequireAccess area="bots"><BotsPage /></RequireAccess>} />
                <Route path="/knowledge" element={<RequireAccess area="knowledge"><KnowledgePage /></RequireAccess>} />
                <Route path="/requests" element={<RequireAccess area="requests"><RequestsPage /></RequireAccess>} />
                <Route path="/bans" element={<RequireAccess area="bans"><BansPage /></RequireAccess>} />
                <Route path="/playground" element={<RequireAccess area="playground"><PlaygroundPage /></RequireAccess>} />
                <Route path="/cost" element={<RequireAccess area="cost"><CostPage /></RequireAccess>} />
                <Route path="/providers" element={<RequireAccess area="providers"><ProvidersPage /></RequireAccess>} />
                <Route path="/settings" element={<RequireAccess area="settings"><SettingsPage /></RequireAccess>} />
                <Route path="/users/*" element={<RequireAccess area="users"><AdminsPage /></RequireAccess>} />
                <Route path="/account" element={<AccountPage />} />
                <Route path="/security" element={<SecurityPage />} />
                {/* The page used to be called Admins; old links and bookmarks still land on it. */}
                <Route path="/admins/*" element={<Navigate to="/users" replace />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </ErrorBoundary>
        </div>
      </main>
    </div>
  );
}

/** Sends a signed-out visitor to sign-in and remembers where they were going. */
function ToSignIn() {
  const location = useLocation();
  const from = `${location.pathname}${location.search}`;
  return <Navigate to="/login" replace state={from !== "/" ? { from } : undefined} />;
}

export function App() {
  const { admin, loading, insecure } = useAuth();
  if (loading) {
    return (
      <div className="page-loading">
        <Loading label="Checking session" />
      </div>
    );
  }
  if (!admin) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage insecure={insecure} />} />
        <Route path="*" element={<ToSignIn />} />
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
