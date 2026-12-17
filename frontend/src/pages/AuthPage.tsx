import { useState, type FormEvent } from "react";
import { api, errorMessage, setCsrfToken } from "../services/api";
import type { User } from "../services/types";
import { Button, ErrorBanner, FormField } from "../components/ui";

export function AuthPage({
  onAuthed,
  theme,
  onToggleTheme,
}: {
  onAuthed: (user: User) => void;
  theme: "light" | "dark";
  onToggleTheme: () => void;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (mode === "register") {
      if (name.trim().length < 2) {
        setError("Enter your name with at least 2 characters.");
        return;
      }
      if (password.length < 10) {
        setError("Password must be at least 10 characters.");
        return;
      }
      if (password !== confirm) {
        setError("Passwords do not match.");
        return;
      }
    }
    setBusy(true);
    try {
      const result =
        mode === "login"
          ? await api.auth.login(email.trim(), password)
          : await api.auth.register(email.trim(), name.trim(), password);
      setCsrfToken(result.csrf_token);
      onAuthed(result.user);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-panel">
        <div className="row-between">
          <div className="auth-brand">
            <span className="brand-mark">DT</span>
            <span>Day Trader Platform</span>
          </div>
          <button type="button" className="theme-btn" onClick={onToggleTheme}>
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
        </div>
        <div>
          <h2 style={{ fontSize: 24 }}>{mode === "login" ? "Sign in to your desk" : "Create your paper trading account"}</h2>
          <p className="soft" style={{ marginTop: 6 }}>
            {mode === "login"
              ? "Use your email and password. Your session is stored in a secure, HTTP-only cookie."
              : "Your account starts in Analysis Only mode with paper execution. Live orders stay disabled."}
          </p>
        </div>
        <div className="tabs" role="tablist" aria-label="Authentication mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            className={"tab" + (mode === "login" ? " active" : "")}
            onClick={() => {
              setMode("login");
              setError(null);
            }}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            className={"tab" + (mode === "register" ? " active" : "")}
            onClick={() => {
              setMode("register");
              setError(null);
            }}
          >
            Create account
          </button>
        </div>
        <ErrorBanner message={error} />
        <form className="stack" onSubmit={submit} noValidate>
          {mode === "register" ? (
            <FormField label="Full name">
              <input
                className="input"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoComplete="name"
                placeholder="For example, Asha Rao"
                maxLength={80}
                required
              />
            </FormField>
          ) : null}
          <FormField label="Email">
            <input
              className="input"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
              maxLength={254}
              required
            />
          </FormField>
          <FormField
            label="Password"
            hint={mode === "register" ? "At least 10 characters. Never share your broker password or PIN here." : undefined}
          >
            <input
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              maxLength={256}
              required
            />
          </FormField>
          {mode === "register" ? (
            <FormField label="Confirm password">
              <input
                className="input"
                type="password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                autoComplete="new-password"
                maxLength={256}
                required
              />
            </FormField>
          ) : null}
          <Button type="submit" variant="primary" size="lg" loading={busy}>
            {mode === "login" ? "Sign in" : "Create account"}
          </Button>
        </form>
        <p className="small muted">
          This platform never asks for broker passwords, PINs or TOTP codes. All orders are paper orders.
        </p>
      </div>
      <aside className="auth-aside">
        <span className="badge badge-info" style={{ alignSelf: "flex-start" }}>Paper execution only</span>
        <h1>Human control first. AI discovery second.</h1>
        <p>
          A disciplined intraday desk for NSE cash equities with hard Version 3 risk limits, broker-verified market
          data, explainable stock discovery and simulated paper fills.
        </p>
        <div className="auth-points">
          <div className="auth-point">
            <span className="nav-ico"><IconGlyph name="shield" /></span>
            <div>
              <strong>Hard risk limits stay in force</strong>
              <span>INR 5,000 capital cap, 10 slots, INR 500 per slot, 20 percent maximum stop and a INR 1,000 daily loss limit.</span>
            </div>
          </div>
          <div className="auth-point">
            <span className="nav-ico"><IconGlyph name="spark" /></span>
            <div>
              <strong>Explainable AI stock discovery</strong>
              <span>Deterministic rules on broker candles show why each candidate passed or failed. No black box.</span>
            </div>
          </div>
          <div className="auth-point">
            <span className="nav-ico"><IconGlyph name="bolt" /></span>
            <div>
              <strong>Three modes, one emergency stop</strong>
              <span>Analysis Only, Approval Required and time-limited Bounded Automation. Live order submission is disabled.</span>
            </div>
          </div>
        </div>
        <p className="small" style={{ color: "#8fa6c9" }}>
          Not financial advice. Paper fills and estimated charges are simulated, not broker fills.
        </p>
      </aside>
    </div>
  );
}

function IconGlyph({ name }: { name: "shield" | "spark" | "bolt" }) {
  const d: Record<string, string> = {
    shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
    spark: "M12 2l2.2 5.8L20 10l-5.8 2.2L12 18l-2.2-5.8L4 10l5.8-2.2z",
    bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
  };
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d={d[name]} />
    </svg>
  );
}
