import * as React from "react";
import { useNavigate } from "react-router-dom";
import { Bell, Eye, EyeOff, Moon, Sun } from "lucide-react";
import { useAuth } from "../auth";
import { useTheme } from "../theme";
import { DEMO_MODE } from "../api";

function formatWait(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.floor(seconds / 60);
  const secs = String(seconds % 60).padStart(2, "0");
  return `${mins}:${secs}`;
}

export function Login() {
  const { login, ready } = useAuth();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [securityKey, setSecurityKey] = React.useState("");
  const [needsSecurityKey, setNeedsSecurityKey] = React.useState(false);
  const [show, setShow] = React.useState(false);
  const [showKey, setShowKey] = React.useState(false);
  const [error, setError] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [capsOn, setCapsOn] = React.useState(false);
  const [clock, setClock] = React.useState("--:--:--");
  // Survives a reload while the backend's 60-second lock is still active.
  const [lockLeft, setLockLeft] = React.useState(() => {
    const until = Number(localStorage.getItem("login-lock-until") || 0);
    return until > Date.now() ? Math.ceil((until - Date.now()) / 1000) : 0;
  });
  const locked = lockLeft > 0;
  const userRef = React.useRef<HTMLInputElement>(null);
  const passRef = React.useRef<HTMLInputElement>(null);
  const keyRef = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    if (needsSecurityKey) keyRef.current?.focus();
  }, [needsSecurityKey]);

  React.useEffect(() => {
    if (lockLeft <= 0) {
      localStorage.removeItem("login-lock-until");
      return;
    }
    const id = setInterval(() => setLockLeft((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(id);
  }, [lockLeft]);

  // A Vite HMR edit can briefly create a second copy of the auth context, so
  // the page falls back to the default context ("Unavailable", no API call).
  // Reload once to attach the real provider instead of showing a fake error.
  React.useEffect(() => {
    const key = "auth-context-reload";
    if (ready) {
      sessionStorage.removeItem(key);
      return;
    }
    if (!sessionStorage.getItem(key)) {
      sessionStorage.setItem(key, "1");
      window.location.reload();
    }
  }, [ready]);

  React.useEffect(() => {
    const tick = () =>
      setClock(
        new Date().toLocaleTimeString("en-GB", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      );
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);

  const clearSecurityStep = () => {
    setNeedsSecurityKey(false);
    setSecurityKey("");
    setShowKey(false);
  };

  const resetToPassword = () => {
    setPassword("");
    setError("");
    clearSecurityStep();
    userRef.current?.focus();
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || locked || !ready) return;
    const name = username.trim();
    if (!name || !password) {
      setError("Enter both username and password to continue.");
      (name ? passRef : userRef).current?.focus();
      return;
    }
    if (needsSecurityKey && !securityKey.trim()) {
      setError("Enter the security key to continue.");
      keyRef.current?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await login(
        name,
        password,
        needsSecurityKey ? securityKey : undefined,
      );
      if (result.ok) {
        localStorage.removeItem("login-lock-until");
        navigate("/", { replace: true });
        return;
      }
      if (result.securityKeyRequired) {
        setNeedsSecurityKey(true);
        setSecurityKey("");
        setError("");
        return;
      }
      if (result.retryAfter) {
        const secs = Math.max(1, Math.ceil(result.retryAfter));
        localStorage.setItem(
          "login-lock-until",
          String(Date.now() + secs * 1000),
        );
        setLockLeft(secs);
        setPassword("");
        clearSecurityStep();
        setError("");
        return;
      }
      setError(result.message);
      if (needsSecurityKey) {
        // Password is already accepted; keep it in memory for the retry and
        // only clear the wrong key. The backend counts this as a failed login.
        setSecurityKey("");
        keyRef.current?.focus();
      } else {
        // Never leave a wrong password sitting in the field.
        setPassword("");
        passRef.current?.focus();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="orb-root">
      <svg className="orb-mark" viewBox="0 0 100 100" aria-hidden="true">
        <rect x="10" y="10" width="80" height="80" rx="24" fill="none" stroke="#E60023" strokeWidth="2.5" />
        <circle cx="50" cy="50" r="18" fill="none" stroke="#E60023" strokeWidth="2.5" />
        <circle cx="70" cy="30" r="4" fill="#E60023" />
      </svg>
      <header className="hb2">
        <div className="pw3">
          <div className="pw3-brand">
            <span className="pw3-mark" aria-hidden="true"><Bell size={14} strokeWidth={2.2} /></span>
            Insta&nbsp;CRM
          </div>
          <span className="pw3-live"><span className="pw3-dot" aria-hidden="true" />{clock}</span>
          <button
            type="button"
            onClick={toggle}
            className="pw3-toggle"
            aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            data-tip={theme === "dark" ? "Switch to light" : "Switch to dark"}
          >
            {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
          </button>
        </div>
      </header>
      <div className="orb-stage">
        <div>
          <div className="od3">
            <span className="dr2" aria-hidden="true"><span className="dr2-meter"><i /><i /><i /><i /><i /></span><span>TRACE</span></span>
            <div className="od3-body">
              <h1 className="od3-h">Every deletion leaves a <em>trace.</em></h1>
              <p className="od3-sub">Posts, stories, prices — archived with proof.</p>
              <span className="qw2"><i aria-hidden="true" />CHANGE TRACKING <b>· POSTS, STORIES, PRICES</b></span>
            </div>
          </div>
        </div>
        <div className="kv3">
          <div className="kv3-bar"><i /><i /><i /></div>
          <p className="kv3-cmd"><b>$</b> insta-crm login<span className="kv3-caret" aria-hidden="true" /></p>
          <form onSubmit={submit} noValidate>
            <div className="kv3-line">
              <span className="kv3-prompt" aria-hidden="true">&gt;</span>
              <div className="kv3-field">
                <input
                  ref={userRef}
                  id="login-username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="user"
                  aria-label="Username"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  maxLength={64}
                  disabled={busy || locked || !ready || needsSecurityKey}
                  aria-invalid={Boolean((error && !username.trim()) || locked)}
                  aria-describedby={locked ? "login-lock" : error ? "login-error" : undefined}
                />
              </div>
            </div>
            <div className="kv3-line">
              <span className="kv3-prompt" aria-hidden="true">&gt;</span>
              <div className="kv3-field">
                <input
                  ref={passRef}
                  id="login-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  onKeyUp={(e) =>
                    setCapsOn(
                      e.getModifierState ? e.getModifierState("CapsLock") : false,
                    )
                  }
                  type={show ? "text" : "password"}
                  placeholder="key"
                  aria-label="Password"
                  autoComplete="current-password"
                  maxLength={128}
                  disabled={busy || locked || !ready || needsSecurityKey}
                  aria-invalid={Boolean((error && !password) || locked)}
                  aria-describedby={
                    [
                      locked ? "login-lock" : error ? "login-error" : null,
                      capsOn && password ? "login-caps" : null,
                    ]
                      .filter(Boolean)
                      .join(" ") || undefined
                  }
                />
                <button
                  className="kv3-eye"
                  type="button"
                  onClick={() => setShow((s) => !s)}
                  aria-pressed={show}
                  aria-label={show ? "Hide password" : "Show password"}
                >
                  {show ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>
            {needsSecurityKey ? (
              <div className="kv3-line">
                <span className="kv3-prompt" aria-hidden="true">&gt;</span>
                <div className="kv3-field">
                  <input
                    ref={keyRef}
                    id="login-security-key"
                    value={securityKey}
                    onChange={(e) => setSecurityKey(e.target.value)}
                    type={showKey ? "text" : "password"}
                    placeholder="security key"
                    aria-label="Security key"
                    autoComplete="off"
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    maxLength={128}
                    disabled={busy || locked || !ready}
                    aria-invalid={Boolean(error && !securityKey)}
                    aria-describedby={
                      locked
                        ? "login-lock"
                        : error
                          ? "login-error"
                          : "login-key-status"
                    }
                  />
                  <button
                    className="kv3-eye"
                    type="button"
                    onClick={() => setShowKey((s) => !s)}
                    aria-pressed={showKey}
                    aria-label={showKey ? "Hide security key" : "Show security key"}
                  >
                    {showKey ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </div>
            ) : null}
            {needsSecurityKey ? (
              <p id="login-key-status" className="kv3-caps">
                password accepted · enter security key
              </p>
            ) : null}
            {capsOn && password && !show ? (
              <p id="login-caps" className="kv3-caps">caps-lock is on.</p>
            ) : null}
            {!ready ? (
              <p role="status" aria-live="polite" className="kv3-err">
                Reconnecting login…
              </p>
            ) : locked ? (
              <p id="login-lock" role="alert" aria-live="polite" className="kv3-err">
                Too many failed attempts. Try again in {formatWait(lockLeft)}.
              </p>
            ) : error ? (
              <p id="login-error" role="alert" className="kv3-err">{error}</p>
            ) : null}
            <button
              className="kv3-btn"
              type="submit"
              disabled={busy || locked || !ready}
              aria-busy={busy}
            >
              {!ready
                ? "[ CONNECTING… ]"
                : locked
                  ? `[ LOCKED · ${formatWait(lockLeft)} ]`
                  : busy
                    ? needsSecurityKey
                      ? "[ CHECKING SECURITY KEY… ]"
                      : "[ CHECKING PASSWORD… ]"
                    : needsSecurityKey
                      ? "[ VERIFY SECURITY KEY ]"
                      : "[ EXECUTE LOGIN ]"}
            </button>
            {needsSecurityKey ? (
              <button
                type="button"
                onClick={resetToPassword}
                style={{
                  background: "none",
                  border: 0,
                  padding: 0,
                  marginTop: 12,
                  color: "inherit",
                  font: "inherit",
                  opacity: 0.65,
                  cursor: "pointer",
                  textDecoration: "underline",
                }}
              >
                use a different account
              </button>
            ) : null}
            {DEMO_MODE ? (
              // The demo is a public page with no server, so its account is
              // printed right here — it is not a secret and it is not the real
              // app password.
              <p className="kv3-cmd" style={{ marginTop: 14 }}>
                demo access · user <b>harsh</b> · key <b>demo</b>
              </p>
            ) : null}
          </form>
        </div>
      </div>
    </div>
  );
}
