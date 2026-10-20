import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { cn } from "../lib/utils";

type CycleOut = {
  reason: string;
  started_at: number;
  current_monitor: string;
  current_target: string;
  current_map: Record<string, string>;
  total: number;
  done: string[];
  plan: { monitor: string; targets: string[] }[];
  heartbeat_age_sec: number;
  stalled: boolean;
  following_progress?: FpIn;
  following_saved?: FpSave;
  following_saves?: FpSave[];
  phase?: string;
  phases?: Record<string, string>;
  phase_detail?: Record<string, string>;
  phase_since?: Record<string, number>;
  rest_until?: number;
  backoffs?: Record<string, number>;
};

type FpIn = {
  monitor?: string;
  target?: string;
  fetched?: number;
  expected?: number;
  pct?: number;
  stalled?: boolean;
};

type FpSave = {
  monitor?: string;
  target?: string;
  saved?: number;
  expected?: number;
  pct?: number;
  hidden?: number;
  at?: string;
};

type SessionRow = { name: string; status: string };

type SchedOut = {
  running: boolean;
  paused: boolean;
  cycle_active: boolean;
  mode: string;
  interval_min: number;
  next_run_in_sec: number;
  last_cycle: string;
  last_result: string;
  following_saves?: FpSave[] | null;
  cycle?: CycleOut;
};

function fmtElapsed(startedAt: number): string {
  if (!startedAt || startedAt <= 0) return "—";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - startedAt));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s % 60}s`;
}

/** Countdown to a future epoch second, e.g. "2m 14s". */
function fmtLeft(untilSec: number): string {
  const now = Date.now() / 1000;
  return fmtElapsed(now - (untilSec - now));
}

const GUIDE: { title: string; body: string }[] = [
  {
    title: "Status",
    body: "Running, resting or paused. The card shows done/total targets, elapsed time and the last heartbeat.",
  },
  {
    title: "Target cards",
    body: "One card per session. ● LIVE is the session working now; the bar and the count show finished targets; ▶ marks the account being checked. A red “Session expired” chip means those targets were only attempted — nothing was read.",
  },
  {
    title: "Live digits",
    body: "The stage chip shows what the account is doing: opening session, login, profile, posts, following list or page scroll. The stopwatch and counters are real, e.g. following-list items fetched 855/2010.",
  },
  {
    title: "Following bar",
    body: "Names fetched vs the account's real count. “list capped” means Instagram stopped showing more: 95%+ is saved, below 95% retries next cycle.",
  },
  {
    title: "Saved list",
    body: "The green panel lists each following list actually written down, with saved/expected names.",
  },
  {
    title: "Rest and next cycle",
    body: "Waits are random: “human-paced rest” shows the next target, and the green line shows when the next cycle starts.",
  },
];

export function Cycle() {
  const [sched, setSched] = useState<SchedOut | null>(null);
  const [loadError, setLoadError] = useState("");
  // Session health comes from /sessions. The cycle progress alone cannot tell
  // an attempted target from a checked one: an expired session fails instantly
  // and still counts as a finished target.
  const [sessionStatus, setSessionStatus] = useState<Record<string, string>>({});
  // 1-second tick so phase stopwatches and "x ago" readouts feel alive
  // between the 5s polls. Display-only — never triggers a fetch.
  const [, setTick] = useState(0);

  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    let live = true;
    const poll = async () => {
      try {
        const sc = await api<SchedOut>("/schedule/status");
        if (!live) return;
        setSched(sc);
        setLoadError("");
        try {
          const sess = await api<SessionRow[]>("/sessions");
          if (live) setSessionStatus(Object.fromEntries(sess.map((s) => [s.name, s.status])));
        } catch {
          // Session list is a bonus: the cycle view still works without it.
        }
      } catch (e) {
        if (live) setLoadError(e instanceof ApiError ? e.message : "Could not load cycle status.");
      }
    };
    poll();
    const t = setInterval(poll, 5000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, []);

  const c = sched?.cycle;
  const fp = c?.following_progress;
  const finishing = !!sched?.paused && !!sched?.cycle_active;
  const statusLabel = finishing
    ? "Paused — finishing current cycle"
    : sched?.paused
      ? "Paused"
      : c?.stalled
        ? "Possibly stalled"
        : sched?.cycle_active
          ? "Running"
          : c && c.total > 0
            ? "Cycle completed"
            : "Idle";

  return (
    <div className="space-y-6">
      <div>
        <p className="text-[12px] font-semibold uppercase tracking-[0.1em] text-muted-foreground">
          Monitoring
        </p>
        <h1 className="font-serif text-[clamp(32px,3.4vw,44px)] leading-[1.05] tracking-tight">
          Scraping cycle
        </h1>
        <p className="mt-2 max-w-[68ch] text-[14.5px] text-muted-foreground">
          Live view of what the scraper is doing right now.{" "}
          {finishing
            ? "Paused by admin — the running cycle finishes honestly, then no new cycles start."
            : sched && !sched.paused && !sched.cycle_active && (sched.cycle?.total ?? 0) > 0
              ? `Cycle completed — next starts in about ${Math.max(1, Math.round(sched.next_run_in_sec / 60))} minutes.`
            : sched && !sched.paused && !sched.cycle_active
              ? `Next cycle in about ${Math.max(1, Math.round(sched.next_run_in_sec / 60))} minutes (${sched.mode} · ~${sched.interval_min} min average).`
              : sched?.paused
                ? "Scraping is paused by admin. Nothing is being checked."
                : "Loading schedule…"}
        </p>
        {loadError && (
          <p className="mt-2 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
            {loadError}
          </p>
        )}
      </div>

      <div className="rounded-2xl border border-border bg-card p-5 text-card-foreground">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <p className="text-[15px] font-bold tracking-tight">
            {statusLabel}
            {c?.reason && (
              <span className="ml-2 font-mono text-[11px] font-normal text-muted-foreground">
                {c.reason}
              </span>
            )}
          </p>
          <p className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {c ? `${c.done.length}/${c.total} targets` : "—"}
            {c && c.started_at > 0 ? ` · ${fmtElapsed(c.started_at)} elapsed` : ""}
            {sched?.cycle_active && (c?.heartbeat_age_sec ?? -1) >= 0 ? ` · beat ${c!.heartbeat_age_sec}s ago` : ""}
          </p>
        </div>
        {sched?.cycle_active && (c?.rest_until ?? 0) > Date.now() / 1000 && (
          <p className="mt-2 flex items-center gap-2 font-mono text-[11px] text-muted-foreground">
            <span className="rounded-full border border-border bg-muted px-2 py-0.5 text-[10px] uppercase tracking-wide">
              human-paced rest
            </span>
            <span className="tabular-nums">
              next target in {fmtLeft(c!.rest_until ?? 0)}
            </span>
          </p>
        )}
        {(sched?.following_saves?.length ?? 0) > 0 && (
          <div className="mt-4 rounded-xl border border-emerald-500/40 bg-emerald-500/5 px-4 py-3">
            <p className="text-[12px] font-bold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
              Following list saved
            </p>
            <ul className="mt-1.5 space-y-1">
              {sched!.following_saves!.map((s, i) => (
                <li
                  key={`${s.target}-${s.at}-${i}`}
                  className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 font-mono text-[11px] tabular-nums text-muted-foreground"
                >
                  <span className="font-bold text-emerald-800 dark:text-emerald-300">
                    ✓ {s.target}
                  </span>
                  <span>
                    {s.saved}/{s.expected} saved ({s.pct}%)
                  </span>
                  {!!s.hidden && (
                    <span className="text-amber-800 dark:text-amber-300">
                      {s.hidden} not shown by Instagram
                    </span>
                  )}
                  <span className="ml-auto">{s.at}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {(c?.plan.length ?? 0) > 0 && (
          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            {c!.plan.map((p) => {
              const doneHere = p.targets.filter((t) => c!.done.includes(t)).length;
              const curHere = sched?.cycle_active ? (c!.current_map?.[p.monitor] ?? "") : "";
              const phaseHere = c!.phases?.[p.monitor] ?? "";
              const detailHere = c!.phase_detail?.[p.monitor] ?? "";
              const sinceHere = c!.phase_since?.[p.monitor] ?? 0;
              const pct = p.targets.length > 0 ? Math.min(100, Math.round((doneHere / p.targets.length) * 100)) : 0;
              const live = !!curHere;
              // A dead session still "finishes" its targets instantly: say so
              // instead of painting a green 25% for work that never happened.
              const sess = sessionStatus[p.monitor] ?? "";
              const expired = sess === "Session expired" || sess === "OTP needed";
              // Narrow once: the following bar is only for the live session/target.
              const fpHere =
                live && fp && (fp.monitor === p.monitor || fp.target === curHere) && (fp.expected ?? 0) > 0
                  ? fp
                  : null;
              const fpExpected = fpHere?.expected ?? 0;
              return (
                <div
                  key={p.monitor}
                  className={cn(
                    "rounded-xl border bg-background p-4",
                    live ? "border-emerald-500/50" : "border-border"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[13px] font-bold">
                      {p.monitor}
                      {live && <span className="ml-2 font-mono text-[11px] font-bold text-emerald-800 dark:text-emerald-300">● LIVE</span>}
                      {!!sess && sess !== "Live" && (
                        <span
                          className={cn(
                            "ml-2 rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide",
                            expired
                              ? "border-red-500/60 bg-red-500/10 font-bold text-[#9e0a0a] dark:text-red-400"
                              : "border-amber-500/60 bg-amber-500/10 text-amber-800 dark:text-amber-300"
                          )}
                        >
                          {sess}
                        </span>
                      )}
                    </p>
                    <p className="font-mono text-[11px] tabular-nums text-muted-foreground">
                      {expired
                        ? `${doneHere}/${p.targets.length} attempted`
                        : `${doneHere}/${p.targets.length} · ${pct}%`}
                    </p>
                  </div>
                  <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-muted">
                    <div
                      className={cn(
                        "h-full rounded-full transition-all",
                        expired ? "bg-red-500" : c?.stalled ? "bg-amber-500" : "bg-emerald-500"
                      )}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  {curHere && (
                    <p className="mt-2 flex flex-wrap items-center gap-2 font-mono text-[11px] text-muted-foreground">
                      <span>▶ {curHere}</span>
                      {live && !!phaseHere && (
                        <span
                          className={cn(
                            "rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wide",
                            phaseHere.startsWith("cooling")
                              ? "border-amber-500/60 bg-amber-500/10 text-amber-800 dark:text-amber-300"
                              : "border-border bg-muted"
                          )}
                        >
                          {phaseHere === "session"
                            ? "opening session"
                            : phaseHere === "login"
                              ? "login check"
                              : phaseHere === "profile"
                                ? "profile check"
                                : phaseHere === "posts"
                                  ? "posts check"
                                  : phaseHere === "following"
                                    ? "following list"
                                    : phaseHere === "scroll"
                                      ? "page scroll (human)"
                                      : phaseHere}
                        </span>
                      )}
                      {live && sinceHere > 0 && !(fp?.stalled && (fp.monitor === p.monitor || fp.target === curHere)) && (
                        <span className="tabular-nums text-muted-foreground/80">
                          {fmtElapsed(sinceHere)}
                        </span>
                      )}
                    </p>
                  )}
                  {live && !!detailHere && (
                    <p className="mt-1.5 font-mono text-[11px] font-bold tabular-nums text-emerald-800 dark:text-emerald-300">
                      {detailHere}
                    </p>
                  )}
                  {fpHere && (
                    <div className="mt-2 rounded-lg border border-emerald-500/40 bg-emerald-500/5 px-3 py-2">
                      <div className="flex items-center justify-between font-mono text-[11px]">
                        <span className="text-muted-foreground">
                          {fpHere.stalled ? "Following · stopped" : "Following fetched"}
                        </span>
                        <span className="font-bold tabular-nums text-emerald-800 dark:text-emerald-300">
                          {fpHere.fetched}/{fpExpected} · {fpHere.pct ?? Math.min(100, Math.round(((fpHere.fetched || 0) / fpExpected) * 100))}%
                        </span>
                      </div>
                      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-muted">
                        <div
                          className={cn("h-full rounded-full transition-all", fpHere.stalled ? "bg-amber-500" : "bg-emerald-500")}
                          style={{ width: `${Math.min(100, ((fpHere.fetched || 0) / fpExpected) * 100)}%` }}
                        />
                      </div>
                      {fpHere.stalled && (
                        <p className="mt-1.5 font-mono text-[10px] font-bold uppercase tracking-wide text-amber-800 dark:text-amber-300">
                          list capped · {fpExpected - (fpHere.fetched || 0)} not shown by Instagram ·{" "}
                          {(fpHere.pct ?? 0) >= 95 ? "saving what we have…" : "too short (needs 95%) · retry next cycle"}
                        </p>
                      )}
                    </div>
                  )}
                  <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                    {p.targets.map((t) => {
                      const isDone = c!.done.includes(t);
                      const isCur = curHere === t;
                      return (
                        <span
                          key={t}
                          title={
                            expired && isDone
                              ? "attempted while the session was expired — nothing was checked"
                              : undefined
                          }
                          className={cn(
                            "rounded-full border px-2.5 py-1 font-mono text-[11px]",
                            isCur
                              ? "border-emerald-500 bg-emerald-500/10 font-bold text-emerald-800 dark:text-emerald-300"
                              : expired && isDone
                                ? "border-red-500/50 bg-red-500/5 text-[#9e0a0a] line-through dark:text-red-400"
                                : isDone
                                  ? "border-border bg-muted text-muted-foreground line-through"
                                  : "border-border text-muted-foreground"
                          )}
                        >
                          {isCur ? `▶ ${t}` : isDone ? `${expired ? "!" : "✓"} ${t}` : t}
                        </span>
                      );
                    })}
                  </div>
                  {expired && (
                    <p className="mt-2 text-[11px] font-semibold text-[#9e0a0a] dark:text-red-400">
                      Session expired — these targets could not be checked. Replace the
                      session to continue; the marks above only mean “attempted”.
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        )}
        {sched?.paused && (
          <p className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-[13px] font-semibold text-amber-800 dark:text-amber-300">
            Paused by admin — nothing new is being checked.
            {sched.last_cycle && sched.last_cycle !== "never"
              ? ` Last run finished ${sched.last_cycle}.`
              : ""}
          </p>
        )}
        {sched && !sched.paused && !sched.cycle_active && (sched.cycle?.total ?? 0) > 0 && (
          <p className="mt-4 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-[13px] font-semibold text-emerald-800 dark:text-emerald-300">
            ✓ Monitoring done — next cycle starts in about{" "}
            {Math.max(1, Math.round(sched.next_run_in_sec / 60))} minutes (random rhythm), not before.
          </p>
        )}
        {c?.stalled && (
          <p className="mt-3 text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
            No sign of life for 15+ minutes inside an active cycle. Nothing was stored from partial work.
          </p>
        )}
      </div>

      <div className="rounded-2xl border border-border bg-card p-5 text-card-foreground">
        <h2 className="text-[15px] font-bold tracking-tight">How to read this page</h2>
        <div className="mt-3 grid grid-cols-1 gap-4 md:grid-cols-2">
          {GUIDE.map((g) => (
            <div key={g.title} className="rounded-xl border border-border bg-background p-4">
              <p className="text-[13px] font-bold">{g.title}</p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-muted-foreground">{g.body}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
