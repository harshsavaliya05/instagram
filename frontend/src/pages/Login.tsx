import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bell, Eye, EyeOff } from "lucide-react";
import { useAuth } from "../auth";
import { useTheme } from "../theme";

const TILES = [
  "h-36 bg-[#e60023]",
  "h-52 bg-foreground",
  "h-44 bg-muted",
  "h-60 bg-[#e60023]/80",
  "h-40 bg-muted",
  "h-56 bg-foreground/80",
  "h-48 bg-muted",
  "h-64 bg-[#e60023]/70",
  "h-40 bg-foreground",
  "h-52 bg-muted",
  "h-44 bg-[#e60023]/60",
  "h-60 bg-muted",
];

export function Login() {
  const { login } = useAuth();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) {
      setError("Enter your username and password to continue.");
      return;
    }
    setBusy(true);
    setError("");
    if (await login(username, password)) {
      navigate("/");
    } else {
      setError("Wrong username or password, or the server is unreachable.");
    }
    setBusy(false);
  };

  const input =
    "h-12 w-full rounded-2xl border border-border bg-card px-4 text-[16px] text-foreground outline-none placeholder:text-muted-foreground focus:border-foreground/40";

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <div className="relative hidden w-1/2 flex-col overflow-hidden p-12 lg:flex">
        <div className="flex items-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[#e60023] text-white">
            <Bell size={18} strokeWidth={2.4} />
          </div>
          <p className="text-[17px] font-bold tracking-tight">Insta CRM</p>
        </div>

        <h1 className="mt-10 max-w-md text-[44px] font-bold leading-[1.15] tracking-[-0.8px]">
          Find your next move before everyone else does.
        </h1>
        <p className="mt-4 max-w-md text-[16px] leading-relaxed text-muted-foreground">
          Every monitored post, story, and deletion, collected in one calm
          private console.
        </p>

        <div className="mt-10 grid max-w-lg grid-cols-4 items-start gap-2">
          {TILES.map((t, i) => (
            <div key={i} className={`rounded-2xl ${t}`} />
          ))}
        </div>

        <div className="mt-auto flex items-center gap-3 pt-10">
          <button
            onClick={toggle}
            className="h-10 rounded-2xl bg-muted px-4 text-[14px] font-bold text-foreground"
          >
            {theme === "dark" ? "Light mode" : "Dark mode"}
          </button>
          <p className="text-[12px] text-muted-foreground">
            Private console for the monitoring team.
          </p>
        </div>
      </div>

      <div className="flex w-full items-center justify-center p-6 lg:w-1/2">
        <div className="w-full max-w-[400px] rounded-[32px] border border-border bg-card p-8 shadow-none">
          <div className="mb-6 flex items-center justify-between lg:hidden">
            <div className="flex items-center gap-2">
              <div className="flex h-9 w-9 items-center justify-center rounded-2xl bg-[#e60023] text-white">
                <Bell size={16} strokeWidth={2.4} />
              </div>
              <p className="font-bold">Insta CRM</p>
            </div>
            <button
              onClick={toggle}
              className="h-10 rounded-2xl bg-muted px-3 text-[14px] font-bold"
            >
              {theme === "dark" ? "Light" : "Dark"}
            </button>
          </div>

          <h2 className="text-[28px] font-bold leading-[1.2] tracking-[-0.5px]">
            Welcome back
          </h2>
          <p className="mt-1 text-[14px] text-muted-foreground">
            Sign in to open your console.
          </p>

          <form onSubmit={submit} className="mt-6 space-y-3">
            <input
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="Username"
              autoComplete="username"
              className={input}
            />
            <div className="relative">
              <input
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                type={show ? "text" : "password"}
                placeholder="Password"
                autoComplete="current-password"
                className={`${input} pr-12`}
              />
              <button
                type="button"
                onClick={() => setShow((s) => !s)}
                title={show ? "Hide password" : "Show password"}
                className="absolute right-3 top-1/2 -translate-y-1/2 rounded-full p-1.5 text-muted-foreground hover:bg-muted"
              >
                {show ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>

            {error && <p className="text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">{error}</p>}

            <button
              type="submit"
              disabled={busy}
              className="h-12 w-full rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f] disabled:opacity-60"
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>

            <p className="text-center text-[12px] leading-relaxed text-muted-foreground">
              Protected workspace. By continuing you agree to responsible,
              authorized use only.
            </p>
          </form>
        </div>
      </div>
    </div>
  );
}
