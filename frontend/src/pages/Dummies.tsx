import { useEffect, useState } from "react";
import { Clock, Plus, RefreshCw } from "lucide-react";
import { type Dummy } from "../data";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import { cn } from "../lib/utils";
import { useDialog } from "../components/useDialog";

const CAPACITY = 5;

type MonitorRow = {
  name: string;
  login_user: string;
  status: string;
  last_check: string;
  targets: string[];
};

export function Dummies() {
  const { currentUser } = useAuth();
  const isSuper = currentUser?.role === "super_admin";
  const [items, setItems] = useState<Dummy[]>([]);
  const [loadError, setLoadError] = useState("");
  const [formError, setFormError] = useState("");
  const [replacing, setReplacing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [pass, setPass] = useState("");
  const [newSession, setNewSession] = useState("");
  const [newUser, setNewUser] = useState("");
  const [newPass, setNewPass] = useState("");
  const [busy, setBusy] = useState(false);
  const [busyMsg, setBusyMsg] = useState("");
  const addDialog = useDialog(adding, () => setAdding(false), "Add new session");
  const replaceDialog = useDialog(!!replacing, () => setReplacing(null), "Replace session");
  const [needCode, setNeedCode] = useState<string | null>(null);
  const [needChoice, setNeedChoice] = useState<string | null>(null);
  const [choiceOptions, setChoiceOptions] = useState<string[]>([]);
  const [code, setCode] = useState("");
  const [okMsg, setOkMsg] = useState("");

  const live = items.filter((d) => d.status === "Live").length;

  const refresh = async () => {
    try {
      const rows = await api<MonitorRow[]>("/sessions");
      setItems(
        rows.map((r) => ({
          name: r.name,
          login_user: r.login_user ?? "",
          status: r.status as Dummy["status"],
          lastCheck: r.last_check ?? "",
          targets: r.targets ?? [],
        }))
      );
      setLoadError("");
    } catch (e) {
      setLoadError(e instanceof ApiError ? e.message : "Could not load sessions.");
    }
  };

  useEffect(() => {
    refresh();
    api<{ paused: boolean }>("/schedule/status")
      .then((s) => setScrapingPaused(!!s.paused))
      .catch(() => {});
  }, []);

  type WebLoginRes = { ok: boolean; need_code?: boolean; need_choice?: boolean; diag?: boolean; options?: string[]; message: string; page_title?: string; page_text?: string; shot?: string };

  const [diagShot, setDiagShot] = useState("");
  const [diagText, setDiagText] = useState("");
  const [liveTick, setLiveTick] = useState(0);
  const [scrapingPaused, setScrapingPaused] = useState(false);

  function diagSrc(url: string): string {
    if (!url) return "";
    if (url.startsWith("http://") || url.startsWith("https://")) return url;
    const base = (import.meta.env.VITE_API_URL as string | undefined) || "";
    return url.startsWith("/") ? `${base}${url}` : `${base}/${url}`;
  }

  // Live view: while a challenge/code step is parked server-side, pull a
  // fresh screenshot of the actual login browser on demand.
  const liveTarget = replacing || (adding ? newSession.trim() : "");
  const showLive =
    !!liveTarget &&
    !okMsg &&
    (!!diagShot || needCode === liveTarget || needChoice === liveTarget);

  const refreshLive = async () => {
    if (!liveTarget || busy) return;
    try {
      const r = await api<{ shot: string | null }>(
        `/sessions/${encodeURIComponent(liveTarget)}/weblogin-shot`
      );
      if (r.shot) {
        setDiagShot(r.shot);
        setLiveTick(Date.now());
      }
    } catch {
      // No parked browser (or busy saving) — keep the last frame.
    }
  };

  useEffect(() => {
    if (!showLive) return;
    const id = setInterval(() => {
      void refreshLive();
    }, 8000);
    return () => clearInterval(id);
  });

  function DiagBlock() {
    if (!diagShot && !diagText) return null;
    const bust = (u: string) =>
      `${diagSrc(u)}${u.includes("?") ? "&" : "?"}t=${liveTick}`;
    return (
      <div className="space-y-2 rounded-2xl border border-border p-3">
        <div className="flex items-center justify-between gap-2">
          <p className="text-[13px] font-bold">Instagram — live view</p>
          {showLive && (
            <button
              onClick={() => void refreshLive()}
              disabled={busy}
              title="Fresh screenshot of the login browser"
              className="flex items-center gap-1 rounded-full border border-border px-2.5 py-1 text-[11px] font-bold text-muted-foreground hover:text-foreground disabled:opacity-50"
            >
              <RefreshCw size={12} /> Refresh
            </button>
          )}
        </div>
        {diagText && (
          <p className="text-[13px] text-muted-foreground">{diagText}</p>
        )}
        {diagShot && (
          <img
            src={bust(diagShot)}
            alt="Instagram verification page"
            className="w-full rounded-xl border border-border"
          />
        )}
      </div>
    );
  }

  const closeAll = () => {
    setReplacing(null);
    setAdding(false);
    setName("");
    setPass("");
    setNewSession("");
    setNewUser("");
    setNewPass("");
    setNeedCode(null);
    setNeedChoice(null);
    setChoiceOptions([]);
    setCode("");
    setDiagShot("");
    setDiagText("");
    setBusy(false);
    setBusyMsg("");
  };

  const applyLoginRes = async (target: string, res: WebLoginRes) => {
    if (res.ok) {
      setOkMsg(res.message || "Session saved.");
      setNeedCode(null);
      setNeedChoice(null);
      setChoiceOptions([]);
      setDiagShot("");
      setDiagText("");
      setCode("");
      setPass("");
      setNewPass("");
      await refresh();
    } else if (res.need_choice) {
      setNeedChoice(target);
      setChoiceOptions(res.options ?? []);
      setNeedCode(null);
      setDiagShot("");
      setDiagText("");
      setOkMsg(res.message);
    } else if (res.need_code) {
      setNeedCode(target);
      setNeedChoice(null);
      setDiagShot("");
      setDiagText("");
      setFormError("");
      setOkMsg(res.message);
    } else if (res.diag) {
      const title = (res.page_title || "").trim();
      const text = (res.page_text || "").trim();
      setDiagShot(res.shot ?? "");
      setDiagText([title, text].filter(Boolean).join(" — ").slice(0, 500));
      setFormError(res.message || "Login needs attention.");
    } else {
      setFormError(res.message || "Login failed.");
    }
  };

  const doWebLogin = async (monitor: string, user: string, pwd: string, smsCode?: string, choice?: number) => {
    setBusy(true);
    setBusyMsg(smsCode ? "Verifying code…" : choice !== undefined ? "Sending code…" : "Logging into Instagram… (~90s)");
    setFormError("");
    setOkMsg("");
    try {
      const res = await api<WebLoginRes>(`/sessions/${encodeURIComponent(monitor)}/weblogin`, {
        method: "POST",
        body: { login_user: user.trim(), login_pass: pwd, code: smsCode || undefined, choice },
      });
      await applyLoginRes(monitor, res);
    } catch (e) {
      setFormError(e instanceof ApiError ? e.message : "Login failed.");
    } finally {
      setBusy(false);
      setBusyMsg("");
    }
  };

  // Browser already logged in by hand? Pick up its session — no new attempt.
  const grabSession = async (target: string) => {
    if (!target) return;
    setBusy(true);
    setBusyMsg("Checking browser session…");
    setFormError("");
    try {
      const res = await api<WebLoginRes>(
        `/sessions/${encodeURIComponent(target)}/weblogin-grab`,
        { method: "POST" }
      );
      await applyLoginRes(target, res);
    } catch (e) {
      setFormError(e instanceof ApiError ? e.message : "Could not read browser.");
    } finally {
      setBusy(false);
      setBusyMsg("");
    }
  };

  const pickChoice = async (monitor: string, user: string, pwd: string, idx: number) => {
    await doWebLogin(monitor, user, pwd, undefined, idx);
  };

  const save = async () => {
    if (!replacing || !name.trim() || (!pass.trim() && !needCode)) return;
    if (needCode === replacing) {
      if (!code.trim()) return;
      await doWebLogin(replacing, name, pass || "x", code.trim());
      return;
    }
    await doWebLogin(replacing, name, pass);
  };

  const addSession = async () => {
    const label = newSession.trim() || `Monitor ${String(items.length + 1).padStart(2, "0")}`;
    if (!newUser.trim() || (!newPass.trim() && !needCode)) return;
    if (items.some((d) => d.name.toLowerCase() === label.toLowerCase())) return;
    if (needCode === label) {
      if (!code.trim()) return;
      await doWebLogin(label, newUser, newPass || "x", code.trim());
      return;
    }
    try {
      setBusy(true);
      setBusyMsg("Creating session…");
      await api("/sessions", {
        method: "POST",
        body: { name: label, login_user: newUser.trim(), login_pass: newPass },
      });
      await refresh();
    } catch (e) {
      setFormError(e instanceof ApiError ? e.message : "Could not add session.");
      setBusy(false);
      setBusyMsg("");
      return;
    }
    await doWebLogin(label, newUser, newPass);
  };

  const input =
    "h-12 w-full rounded-2xl border border-border bg-background px-4 text-[16px] outline-none placeholder:text-muted-foreground";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[13px] font-semibold text-muted-foreground">
            Sessions
          </p>
          <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
            Monitoring sessions
          </h1>
          <p className="mt-1 text-[14px] text-muted-foreground">
            {scrapingPaused
              ? "Scraping is paused — no session is actively watching right now."
              : `${live} of ${items.length} sessions live. Each session watches a fixed set of targets.`}
          </p>
          {scrapingPaused && (
            <p className="mt-2 inline-block rounded-full bg-amber-500/10 px-3 py-1 text-[12px] font-bold text-amber-800 dark:text-amber-300">
              Scraping stopped by admin — sessions are idle, statuses frozen.
            </p>
          )}
          {loadError && (
            <p className="mt-1 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
              {loadError}
            </p>
          )}
        </div>
        {isSuper && (
          <button
            onClick={() => { setFormError(""); setOkMsg(""); setNeedCode(null); setNeedChoice(null); setChoiceOptions([]); setCode(""); setDiagShot(""); setDiagText(""); setAdding(true); }}
            className="flex h-12 items-center gap-1.5 rounded-full bg-[#e60023] px-5 text-[14px] font-bold text-white hover:bg-[#cc001f]"
          >
            <Plus size={15} /> Add session
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {items.map((d, di) => (
          <div
            key={d.name}
            className="overflow-hidden rounded-2xl border border-border bg-card"
          >
            <div className="flex items-center gap-3 border-b border-border px-5 py-4">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-foreground text-[15px] font-bold text-background">
                {String(di + 1).padStart(2, "0")}
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[16px] font-bold tracking-tight">
                  {d.name}
                  {d.login_user && (
                    <span className="ml-2 truncate text-[13px] font-semibold text-muted-foreground">
                      @{d.login_user}
                    </span>
                  )}
                </p>
                <p className="flex items-center gap-1.5 text-[12px] text-muted-foreground">
                  <Clock size={12} /> Checked {d.lastCheck}
                </p>
              </div>
              <span
                className={cn(
                  "rounded-full px-3 py-1 text-[11px] font-bold",
                  d.status === "Live"
                    ? "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                    : d.status === "Unverified"
                      ? "bg-sky-500/10 text-sky-700 dark:text-sky-300"
                      : d.status === "Paused"
                        ? "bg-muted text-muted-foreground"
                        : d.status === "Session expired" || d.status === "OTP needed"
                          ? "bg-red-500/10 text-[#9e0a0a] dark:text-red-400"
                          : "bg-amber-500/10 text-amber-800 dark:text-amber-300"
                )}
              >
                {d.status}
              </span>
            </div>

            <div className="px-5 py-3">
              <div className="mb-1 flex items-center justify-between text-[12px] text-muted-foreground">
                <span>
                  {d.targets.length} of {CAPACITY} slots used
                </span>
                <span>{Math.round((d.targets.length / CAPACITY) * 100)}%</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                <div
                  className={cn(
                    "h-full rounded-full",
                    d.status === "Live"
                      ? "bg-emerald-500"
                      : d.status === "Unverified"
                        ? "bg-sky-500"
                        : d.status === "Session expired" || d.status === "OTP needed"
                          ? "bg-red-500"
                          : "bg-amber-500"
                  )}
                  style={{ width: `${Math.min(100, (d.targets.length / CAPACITY) * 100)}%` }}
                />
              </div>
            </div>

            <div className="divide-y divide-border border-t border-border">
              {d.targets.length === 0 && (
                <p className="px-5 py-4 text-[13px] text-muted-foreground">
                  Empty session. Assign targets from the Watchlist.
                </p>
              )}
              {d.targets.map((t, ti) => (
                <div
                  key={t}
                  className="flex items-center gap-3 px-5 py-2.5 hover:bg-muted/40"
                >
                  <span className="w-6 shrink-0 text-[12px] font-bold tabular-nums text-muted-foreground">
                    {String(ti + 1).padStart(2, "0")}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-[14px] font-semibold">
                    {t}
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5 text-[12px] text-muted-foreground">
                    <span
                      className={cn(
                        "h-1.5 w-1.5 rounded-full",
                        d.status === "Live"
                          ? "bg-emerald-500"
                          : d.status === "Session expired" || d.status === "OTP needed"
                            ? "bg-red-500"
                            : "bg-amber-500"
                      )}
                    />
                    {d.status === "Live"
                      ? "Watching"
                      : d.status === "Session expired" || d.status === "OTP needed"
                        ? "Login needed"
                        : "Paused"}
                  </span>
                </div>
              ))}
            </div>

            {isSuper && (
              <div className="border-t border-border px-5 py-3">
                <button
                  onClick={() => { setFormError(""); setOkMsg(""); setNeedCode(null); setNeedChoice(null); setChoiceOptions([]); setCode(""); setDiagShot(""); setDiagText(""); setName(""); setPass(""); setReplacing(d.name); }}
                  className="flex h-10 items-center gap-1.5 rounded-full border border-border px-4 text-[13px] font-bold text-muted-foreground hover:text-foreground"
                >
                  <RefreshCw size={13} /> Replace session
                </button>
              </div>
            )}
          </div>
        ))}
      </div>

      {adding && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...addDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">Add new session</h2>
            <p className="mt-1 text-[14px] text-muted-foreground">
              Login happens right here — nothing to set up. The password
              is used once and never stored.
            </p>
            <div className="mt-4 space-y-3">
              <input
                value={newSession}
                onChange={(e) => setNewSession(e.target.value)}
                placeholder={`Session name (default Monitor ${String(items.length + 1).padStart(2, "0")})`}
                className={input}
              />
              <input
                value={newUser}
                onChange={(e) => setNewUser(e.target.value)}
                placeholder="Login username"
                className={input}
              />
              <input
                value={newPass}
                onChange={(e) => setNewPass(e.target.value)}
                type="password"
                placeholder="Login password"
                className={input}
              />
              {needChoice && adding && (
                <div className="space-y-2">
                  {choiceOptions.map((o, i) => (
                    <button
                      key={i}
                      disabled={busy}
                      onClick={() => pickChoice(newSession.trim() || "", newUser, newPass || "x", i)}
                      className="h-11 w-full rounded-2xl border border-border px-4 text-left text-[13px] font-bold hover:bg-muted disabled:opacity-50"
                    >
                      {o}
                    </button>
                  ))}
                </div>
              )}
              {needCode && adding && (
                <input
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="6-digit SMS code"
                  inputMode="numeric"
                  className={input}
                />
              )}
              <DiagBlock />
              {busy && busyMsg && (
                <p className="text-[13px] font-medium text-muted-foreground">
                  {busyMsg}
                </p>
              )}
              {okMsg && (
                <p className="text-[13px] font-medium text-emerald-800 dark:text-emerald-300">
                  {okMsg}
                </p>
              )}
              {formError && (
                <p className="text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
                  {formError}
                </p>
              )}
            </div>
            <div className="mt-5 flex gap-2">
              <button
                onClick={closeAll}
                disabled={busy}
                className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold disabled:opacity-50"
              >
                {okMsg ? "Done" : "Cancel"}
              </button>
              {!okMsg && (
              <button
                onClick={addSession}
                disabled={busy}
                className="flex h-12 flex-1 items-center justify-center gap-1.5 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f] disabled:opacity-50"
              >
                <Plus size={14} /> {needCode && adding ? "Verify" : "Add"}
              </button>
              )}
            </div>
          </div>
        </div>
      )}

      {replacing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...replaceDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">Replace {replacing}</h2>
            <p className="mt-1 text-[14px] text-muted-foreground">
              Enter the new session credentials. Login happens right here —
              nothing to set up. The password is used once and never stored.
            </p>
            <div className="mt-4 space-y-3">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="New username"
                className={input}
              />
              <input
                value={pass}
                onChange={(e) => setPass(e.target.value)}
                type="password"
                placeholder="New password"
                className={input}
              />
              {needChoice === replacing && (
                <div className="space-y-2">
                  {choiceOptions.map((o, i) => (
                    <button
                      key={i}
                      disabled={busy}
                      onClick={() => pickChoice(replacing, name, pass || "x", i)}
                      className="h-11 w-full rounded-2xl border border-border px-4 text-left text-[13px] font-bold hover:bg-muted disabled:opacity-50"
                    >
                      {o}
                    </button>
                  ))}
                </div>
              )}
              {needCode === replacing && (
                <input
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="6-digit SMS code"
                  inputMode="numeric"
                  className={input}
                />
              )}
              <DiagBlock />
              {replacing && !okMsg && (diagShot || needCode === replacing || needChoice === replacing) && (
                <button
                  onClick={() => void grabSession(replacing)}
                  disabled={busy}
                  title="If the browser is already logged in, pick up its session — no new attempt"
                  className="h-11 w-full rounded-2xl border border-emerald-500/40 text-[13px] font-bold text-emerald-700 hover:bg-emerald-500/10 disabled:opacity-50 dark:text-emerald-300"
                >
                  Already logged in? Save session
                </button>
              )}
              {busy && busyMsg && (
                <p className="text-[13px] font-medium text-muted-foreground">
                  {busyMsg}
                </p>
              )}
              {okMsg && (
                <p className="text-[13px] font-medium text-emerald-800 dark:text-emerald-300">
                  {okMsg}
                </p>
              )}
              {formError && (
                <p className="text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
                  {formError}
                </p>
              )}
            </div>
            <div className="mt-5 flex gap-2">
              <button
                onClick={closeAll}
                disabled={busy}
                className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold disabled:opacity-50"
              >
                {okMsg ? "Done" : "Cancel"}
              </button>
              {!okMsg && (
              <button
                onClick={save}
                disabled={busy}
                className="flex h-12 flex-1 items-center justify-center gap-1.5 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f] disabled:opacity-50"
              >
                <Plus size={14} /> {needCode === replacing ? "Verify" : "Save"}
              </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
