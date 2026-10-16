import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { cn } from "../lib/utils";

type CycleOut = {
  reason: string;
  started_at: number;
  current_monitor: string;
  current_target: string;
  total: number;
  done: string[];
  plan: { monitor: string; targets: string[] }[];
  heartbeat_age_sec: number;
  stalled: boolean;
};

type SchedOut = {
  running: boolean;
  paused: boolean;
  cycle_active: boolean;
  mode: string;
  interval_min: number;
  next_run_in_sec: number;
  last_cycle: string;
  last_result: string;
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

const GUIDE: { title: string; body: string }[] = [
  {
    title: "Status",
    body: "Running means a cycle is actively checking targets right now. Idle means the system is resting between cycles. Paused means scraping was stopped by an admin — nothing is checked until it is resumed. Possibly stalled means a cycle is marked active but has shown no sign of life for 25+ minutes; check the backend logs. Stalled cycles never report partial work as findings.",
  },
  {
    title: "Progress",
    body: "Targets finished out of targets planned for this cycle, for example 5/8. The bar fills as targets complete. A long catch-up cycle (for example after a month offline) can legitimately take hours; the bar is how you watch it move.",
  },
  {
    title: "Now checking",
    body: "The exact monitor session and target account being scraped at this moment, for example Monitor 02 → iamsuratcitynews. It refreshes every few seconds.",
  },
  {
    title: "Elapsed and last beat",
    body: "Elapsed is how long the current cycle has been running. Last beat is how many seconds ago the worker last reported progress. A fresh beat with slow progress is normal during deep, human-paced scrolling. A stale beat with an active cycle is what triggers the stalled warning.",
  },
  {
    title: "Target chips",
    body: "Done targets are struck through, the target being checked pulses green, and grey ones are still queued. Order shuffles every cycle on purpose, so nothing hits Instagram in a predictable pattern.",
  },
  {
    title: "Rhythm",
    body: "There are no fixed clock times. After each cycle the next wait is rolled fresh around the day or night base interval, never repeating twice in a row. A new cycle never starts before the previous one finishes — if the due time arrives mid-cycle, it is pushed out, never overlapped.",
  },
];

export function Cycle() {
  const [sched, setSched] = useState<SchedOut | null>(null);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let live = true;
    const poll = async () => {
      try {
        const sc = await api<SchedOut>("/schedule/status");
        if (!live) return;
        setSched(sc);
        setLoadError("");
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
  const statusLabel = sched?.paused
    ? "Paused"
    : c?.stalled
      ? "Possibly stalled"
      : sched?.cycle_active
        ? "Running"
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
          {sched && !sched.paused && !sched.cycle_active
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
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="relative flex h-2.5 w-2.5">
              {sched?.cycle_active && !c?.stalled && (
                <span className="absolute h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
              )}
              <span
                className={cn(
                  "h-2.5 w-2.5 rounded-full",
                  c?.stalled
                    ? "bg-amber-500"
                    : sched?.cycle_active
                      ? "bg-emerald-500"
                      : "bg-muted-foreground"
                )}
              />
            </span>
            <div>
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
                {sched?.cycle_active && c?.current_target
                  ? ` · now: ${c.current_monitor} → ${c.current_target}`
                  : ""}
                {c && c.started_at > 0 ? ` · elapsed ${fmtElapsed(c.started_at)}` : ""}
                {sched?.cycle_active && (c?.heartbeat_age_sec ?? -1) >= 0
                  ? ` · beat ${c!.heartbeat_age_sec}s ago`
                  : ""}
              </p>
            </div>
          </div>
          <div className="h-2 w-full min-w-[180px] flex-1 overflow-hidden rounded-full bg-muted sm:max-w-[320px] sm:flex-none">
            <div
              className={cn(
                "h-full rounded-full transition-all",
                c?.stalled ? "bg-amber-500" : "bg-emerald-500"
              )}
              style={{
                width: `${c && c.total > 0 ? Math.min(100, Math.round((c.done.length / c.total) * 100)) : 0}%`,
              }}
            />
          </div>
        </div>
        {(c?.plan.length ?? 0) > 0 && (
          <div className="mt-4 space-y-2.5">
            {c!.plan.map((p) => (
              <div key={p.monitor} className="flex flex-wrap items-center gap-1.5">
                <span className="w-24 shrink-0 font-mono text-[11px] text-muted-foreground">
                  {p.monitor}
                </span>
                {p.targets.map((t) => {
                  const isDone = c!.done.includes(t);
                  const isCur = !!sched?.cycle_active && c!.current_target === t;
                  return (
                    <span
                      key={t}
                      className={cn(
                        "rounded-full border px-2.5 py-1 font-mono text-[11px]",
                        isCur
                          ? "border-emerald-500 bg-emerald-500/10 font-bold text-emerald-700 dark:text-emerald-300"
                          : isDone
                            ? "border-border bg-muted text-muted-foreground line-through"
                            : "border-border text-muted-foreground"
                      )}
                    >
                      {isCur ? `▶ ${t}` : isDone ? `✓ ${t}` : t}
                    </span>
                  );
                })}
              </div>
            ))}
          </div>
        )}
        {c?.stalled && (
          <p className="mt-3 text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
            No sign of life for 25+ minutes inside an active cycle — check backend logs. Nothing was alleged from partial work.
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
