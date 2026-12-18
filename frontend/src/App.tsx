import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, onUnauthorized, setCsrfToken } from "./services/api";
import type { User } from "./services/types";
import { AuthPage } from "./pages/AuthPage";
import { DashboardPage } from "./dashboard/DashboardPage";
import { BrokerConnectionsPage } from "./broker-connections/BrokerConnectionsPage";
import { TradingPage } from "./trading/TradingPage";
import { PlannerPage } from "./trading/PlannerPage";
import { PortfolioPage } from "./portfolio/PortfolioPage";
import { OrdersPage } from "./trading/OrdersPage";
import { ReportsPage } from "./reports/ReportsPage";
import { SettingsPage } from "./settings/SettingsPage";
import { PageKey, NotifyTone } from "./pages/pageTypes";
import { Button, Card, ErrorBanner, LoadingState, Modal, Notice } from "./components/ui";
import { Icon } from "./components/Icon";

const NAV: { key: PageKey; label: string; icon: Parameters<typeof Icon>[0]["name"] }[] = [
  { key: "dashboard", label: "Dashboard", icon: "dashboard" },
  { key: "brokers", label: "Broker connections", icon: "broker" },
  { key: "trading", label: "Trading", icon: "spark" },
  { key: "planner", label: "Plan and test", icon: "target" },
  { key: "portfolio", label: "Portfolio", icon: "portfolio" },
  { key: "orders", label: "Orders", icon: "orders" },
  { key: "reports", label: "Reports", icon: "report" },
  { key: "settings", label: "Settings", icon: "settings" },
];

function readTheme(): "light" | "dark" {
  try {
    const stored = localStorage.getItem("trader_theme");
    if (stored === "light" || stored === "dark") return stored;
  } catch {
    /* ignore */
  }
  return "dark";
}

function readHashPage(): PageKey {
  const hash = window.location.hash.replace(/^#/, "").trim().toLowerCase();
  const match = NAV.find((n) => n.key === hash);
  return match ? match.key : "dashboard";
}

export function App() {
  const [theme, setTheme] = useState<"light" | "dark">(readTheme);
  const [user, setUser] = useState<User | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [page, setPage] = useState<PageKey>(readHashPage);
  const [flash, setFlash] = useState<{ tone: NotifyTone; text: string } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [resetOpen, setResetOpen] = useState(false);
  const [resetConfirm, setResetConfirm] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const [emergencyBusy, setEmergencyBusy] = useState(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("trader_theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  useEffect(() => {
    const handler = () => setPage(readHashPage());
    window.addEventListener("hashchange", handler);
    return () => window.removeEventListener("hashchange", handler);
  }, []);

  const navigate = useCallback((next: PageKey) => {
    window.location.hash = next;
    setPage(next);
  }, []);

  const notify = useCallback((tone: NotifyTone, text: string) => {
    setFlash({ tone, text });
    window.setTimeout(() => setFlash(null), 6000);
  }, []);

  const handleUnauthorized = useCallback(() => {
    setUser(null);
    setCsrfToken(null);
    notify("warn", "Your session ended. Sign in again.");
  }, [notify]);

  useEffect(() => {
    onUnauthorized(handleUnauthorized);
    return () => onUnauthorized(null);
  }, [handleUnauthorized]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await api.auth.me();
        if (cancelled) return;
        setCsrfToken(res.csrf_token);
        setUser(res.user);
      } catch {
        if (!cancelled) setUser(null);
      } finally {
        if (!cancelled) setAuthLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Angel One callback handling
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const broker = params.get("broker");
    const status = params.get("status");
    const reason = params.get("reason");
    if (broker === "angel_one") {
      if (status === "connected") notify("good", "Angel One connected through the official publisher login.");
      else notify("bad", "Angel One connection failed: " + (reason || "unknown error") + ".");
      const url = new URL(window.location.href);
      url.search = "";
      window.history.replaceState({}, "", url.toString());
    }
  }, [notify]);

  async function logout() {
    try {
      await api.auth.logout();
    } catch {
      /* ignore */
    }
    setCsrfToken(null);
    setUser(null);
    notify("info", "Signed out.");
  }

  async function emergencyStop() {
    setEmergencyBusy(true);
    try {
      await api.trading.emergencyStop();
      notify("bad", "Emergency stop activated. All new order submissions are blocked.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      notify("bad", errorMessage(err));
    } finally {
      setEmergencyBusy(false);
    }
  }

  async function resetEmergencyStop() {
    if (resetConfirm.trim() !== "RESET") {
      notify("bad", "Type RESET exactly to clear the emergency stop.");
      return;
    }
    setResetBusy(true);
    try {
      await api.trading.resetEmergencyStop(resetConfirm.trim());
      notify("good", "Emergency stop cleared.");
      setResetOpen(false);
      setResetConfirm("");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      notify("bad", errorMessage(err));
    } finally {
      setResetBusy(false);
    }
  }

  if (authLoading) {
    return (
      <div className="auth-page" style={{ alignItems: "center", justifyContent: "center" }}>
        <LoadingState label="Loading your secure session..." />
      </div>
    );
  }

  if (!user) {
    return (
      <AuthPage
        onAuthed={(u) => {
          setUser(u);
          void api.auth.me().then((r) => setCsrfToken(r.csrf_token)).catch(() => undefined);
        }}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
      />
    );
  }

  const pageProps = { onNotify: notify, onNavigate: navigate, refreshKey };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="brand-mark">DT</span>
          <span>Day Trader Platform</span>
        </div>
        <nav className="sidebar-nav" aria-label="Main navigation">
          {NAV.map((item) => (
            <button
              key={item.key}
              type="button"
              className={"nav-item" + (page === item.key ? " active" : "")}
              onClick={() => navigate(item.key)}
              aria-current={page === item.key ? "page" : undefined}
            >
              <span className="nav-ico"><Icon name={item.icon} size={16} /></span>
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <button type="button" className="theme-btn" onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}>
            <Icon name={theme === "dark" ? "sun" : "moon"} size={14} /> {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <button type="button" className="nav-item" onClick={() => void logout()}>
            <span className="nav-ico"><Icon name="logout" size={16} /></span>
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <div className="topbar-left">
            <h1 className="topbar-title">{NAV.find((n) => n.key === page)?.label}</h1>
            <span className="small muted">Paper execution only. Live orders disabled.</span>
          </div>
          <div className="topbar-right">
            <span className="small muted">{user.name}</span>
            <Button variant="danger" size="sm" onClick={() => void emergencyStop()} loading={emergencyBusy} title="Block all new order submissions">
              <Icon name="warning" size={14} /> Emergency stop
            </Button>
            <Button variant="secondary" size="sm" onClick={() => setResetOpen(true)} title="Clear an active emergency stop">
              Reset stop
            </Button>
          </div>
        </header>

        {flash ? (
          <div className={"flash flash-" + flash.tone} role="status">
            {flash.text}
            <button type="button" className="flash-close" onClick={() => setFlash(null)} aria-label="Dismiss notification">
              x
            </button>
          </div>
        ) : null}

        <main className="page-host">
          {page === "dashboard" ? <DashboardPage {...pageProps} /> : null}
          {page === "brokers" ? <BrokerConnectionsPage {...pageProps} /> : null}
          {page === "trading" ? <TradingPage {...pageProps} /> : null}
          {page === "planner" ? <PlannerPage {...pageProps} /> : null}
          {page === "portfolio" ? <PortfolioPage {...pageProps} /> : null}
          {page === "orders" ? <OrdersPage /> : null}
          {page === "reports" ? <ReportsPage {...pageProps} /> : null}
          {page === "settings" ? (
            <SettingsPage onNotify={notify} user={user} onUserUpdated={setUser} />
          ) : null}
        </main>
      </div>

      <Modal
        open={resetOpen}
        title="Reset emergency stop"
        onClose={() => {
          setResetOpen(false);
          setResetConfirm("");
        }}
        tone="danger"
        footer={
          <>
            <Button variant="secondary" onClick={() => { setResetOpen(false); setResetConfirm(""); }} disabled={resetBusy}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void resetEmergencyStop()} loading={resetBusy}>
              Reset emergency stop
            </Button>
          </>
        }
      >
        <p>Type RESET in capital letters to clear the emergency stop. This allows new paper order submissions again.</p>
        <FormFieldLocal label="Confirmation">
          <input
            className="input"
            value={resetConfirm}
            onChange={(e) => setResetConfirm(e.target.value)}
            placeholder="RESET"
            autoComplete="off"
          />
        </FormFieldLocal>
        <p className="small muted">The check is case-sensitive.</p>
      </Modal>
    </div>
  );
}

function FormFieldLocal({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="form-field">
      <span className="form-label">{label}</span>
      {children}
    </label>
  );
}
