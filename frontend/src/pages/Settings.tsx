import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, ChevronDown, Clock, Play, ShieldCheck, Square } from "lucide-react";
import { api, ApiError } from "../api";
import { cn } from "../lib/utils";

const LOG_FILTERS = ["All", "Runs", "Warnings"] as const;
const RECENT_COUNT = 5;

type LogRow = { id: number; tone: string; message: string; time: string };

export function Settings() {
  const [day, setDay] = useState("30");
  const [night, setNight] = useState("45");
  const [gapMin, setGapMin] = useState("3");
  const [gapMax, setGapMax] = useState("5");
  const [fixed, setFixed] = useState("10:00, 14:00, 18:00");
  const [dayStart, setDayStart] = useState("07:00");
  const [nightStart, setNightStart] = useState("23:00");
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [logFilter, setLogFilter] = useState<(typeof LOG_FILTERS)[number]>("All");
  const [showAll, setShowAll] = useState(false);
  const [logsAll, setLogsAll] = useState<LogRow[]>([]);
  const [logsError, setLogsError] = useState("");
  const [isPaused, setIsPaused] = useState(false);
  const [toggling, setToggling] = useState(false);

  const refreshStatus = () => {
    api<{ running: boolean; paused: boolean }>("/schedule/status")
      .then((s) => setIsPaused(Boolean(s.paused)))
      .catch(() => {});
  };

  useEffect(() => {
    refreshStatus();
    const t = setInterval(refreshStatus, 8000);
    return () => clearInterval(t);
  }, []);

  const toggleScraping = async () => {
    setToggling(true);
    setSaveError("");
    try {
      const res = await api<{ ok: boolean; paused: boolean }>("/schedule/toggle", {
        method: "POST",
      });
      setIsPaused(Boolean(res.paused));
      const tone = logFilter === "All" ? "All" : logFilter === "Runs" ? "ok" : "warn";
      api<LogRow[]>("/logs", { params: { tone, limit: showAll ? 200 : RECENT_COUNT } })
        .then(setLogsAll)
        .catch(() => {});
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : "Could not toggle scraping.");
    } finally {
      setToggling(false);
    }
  };

  useEffect(() => {
    api<Record<string, string>>("/settings")
      .then((s) => {
        if (s.day_interval) setDay(s.day_interval);
        if (s.night_interval) setNight(s.night_interval);
        if (s.gap_min) setGapMin(s.gap_min);
        if (s.gap_max) setGapMax(s.gap_max);
        if (s.fixed_times !== undefined) setFixed(s.fixed_times);
        if (s.day_start) setDayStart(s.day_start);
        if (s.night_start) setNightStart(s.night_start);
      })
      .catch((e) => setSaveError(e instanceof ApiError ? e.message : "Could not load schedule."));
  }, []);

  useEffect(() => {
    const tone = logFilter === "All" ? "All" : logFilter === "Runs" ? "ok" : "warn";
    api<LogRow[]>("/logs", { params: { tone, limit: showAll ? 200 : RECENT_COUNT } })
      .then((rows) => {
        setLogsAll(rows);
        setLogsError("");
      })
      .catch((e) => setLogsError(e instanceof ApiError ? e.message : "Could not load logs."));
  }, [logFilter, showAll]);

  const save = async () => {
    setSaveError("");
    try {
      await api("/schedule", {
        method: "PUT",
        body: {
          day_interval: parseInt(day, 10),
          night_interval: parseInt(night, 10),
          gap_min: parseInt(gapMin, 10),
          gap_max: parseInt(gapMax, 10),
          fixed_times: fixed,
          day_start: dayStart,
          night_start: nightStart,
        },
      });
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : "Could not save schedule.");
    }
  };

  const filtered = useMemo(() => logsAll, [logsAll]);
  const logs = filtered;

  const field =
    "h-12 w-full rounded-2xl border border-border bg-background px-4 text-[16px] outline-none placeholder:text-muted-foreground";
  const label = "block text-[13px] font-semibold";
  const hint = "mt-1 block text-[12px] font-normal text-muted-foreground";

  return (
    <div className="space-y-5">
      <div>
        <p className="text-[13px] font-semibold text-muted-foreground">
          Settings
        </p>
        <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
          Schedule and logs
        </h1>
        <p className="mt-1 text-[14px] text-muted-foreground">
          Check rhythm and system logs. Team access moved to the Team page.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
      <div className="rounded-2xl border border-border bg-card xl:col-span-3">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-muted text-foreground">
              <Clock size={17} strokeWidth={2.2} />
            </div>
            <div>
              <h2 className="text-[15px] font-bold tracking-tight">Check schedule</h2>
              <p className="text-[12px] text-muted-foreground">
                Super admin and managers only
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1.5 text-[12px] font-bold transition-all",
                isPaused
                  ? "border-amber-500/30 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                  : "border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
              )}
            >
              <span className="relative flex h-2 w-2">
                {!isPaused && (
                  <span className="absolute h-full w-full animate-ping rounded-full bg-emerald-500 opacity-75" />
                )}
                <span
                  className={cn(
                    "h-2 w-2 rounded-full",
                    isPaused ? "bg-amber-500" : "bg-emerald-500"
                  )}
                />
              </span>
              <span>{isPaused ? "Scraping Stopped" : "Scraping Active"}</span>
            </div>

            <button
              onClick={toggleScraping}
              disabled={toggling}
              title={isPaused ? "Start automated background scraping" : "Stop automated background scraping"}
              className={cn(
                "flex items-center gap-1.5 rounded-full px-4 py-2 text-[13px] font-bold text-white transition-all shadow-sm active:scale-95 disabled:opacity-50",
                isPaused
                  ? "bg-emerald-600 hover:bg-emerald-500"
                  : "bg-[#e60023] hover:bg-[#cc001f]"
              )}
            >
              {isPaused ? (
                <>
                  <Play size={13} fill="currentColor" />
                  <span>Start scraping</span>
                </>
              ) : (
                <>
                  <Square size={12} fill="currentColor" />
                  <span>Stop scraping</span>
                </>
              )}
            </button>
          </div>
        </div>
        <div className="space-y-4 p-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className={label}>
              Day interval
              <span className={hint}>Minutes between checks during the day</span>
              <input value={day} onChange={(e) => setDay(e.target.value)} inputMode="numeric" className={cn(field, "mt-2")} />
            </label>
            <label className={label}>
              Night interval
              <span className={hint}>Minutes between checks at night</span>
              <input value={night} onChange={(e) => setNight(e.target.value)} inputMode="numeric" className={cn(field, "mt-2")} />
            </label>
            <label className={label}>
              Minimum gap
              <span className={hint}>Shortest pause between two targets</span>
              <input value={gapMin} onChange={(e) => setGapMin(e.target.value)} inputMode="numeric" className={cn(field, "mt-2")} />
            </label>
            <label className={label}>
              Maximum gap
              <span className={hint}>Longest pause, keeps rhythm human</span>
              <input value={gapMax} onChange={(e) => setGapMax(e.target.value)} inputMode="numeric" className={cn(field, "mt-2")} />
            </label>
          </div>
          <label className={label}>
            Fixed run times
            <span className={hint}>Comma separated, 24-hour format</span>
            <input value={fixed} onChange={(e) => setFixed(e.target.value)} className={cn(field, "mt-2 font-mono")} />
          </label>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className={label}>
              Day starts at
              <span className={hint}>Day checks run after this time</span>
              <input type="time" value={dayStart} onChange={(e) => setDayStart(e.target.value)} className={cn(field, "mt-2 tabular-nums")} />
            </label>
            <label className={label}>
              Night starts at
              <span className={hint}>Night checks run after this time</span>
              <input type="time" value={nightStart} onChange={(e) => setNightStart(e.target.value)} className={cn(field, "mt-2 tabular-nums")} />
            </label>
          </div>
          <div className="flex items-center gap-3 border-t border-border pt-4">
            <button
              onClick={save}
              className="h-12 flex-1 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
            >
              Save schedule
            </button>
            {saved && (
              <p className="flex items-center gap-1.5 text-[13px] font-semibold text-emerald-700 dark:text-emerald-300">
                <CheckCircle2 size={14} /> Saved
              </p>
            )}
            {saveError && (
              <p className="text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
                {saveError}
              </p>
            )}
          </div>
        </div>
        </div>

        <div className="xl:col-span-2">
          <div className="flex h-full flex-col rounded-2xl border border-border bg-card">
            <div className="border-b border-border px-5 py-4">
              <h2 className="text-[15px] font-bold tracking-tight">Live rhythm</h2>
              <p className="text-[12px] text-muted-foreground">
                Preview of the rhythm these values create
              </p>
            </div>
            <div className="divide-y divide-border">
              {[
                ["Day checks", `Every ${day || "—"} min · ${dayStart || "—"} to ${nightStart || "—"}`],
                ["Night checks", `Every ${night || "—"} min · ${nightStart || "—"} to ${dayStart || "—"}`],
                ["Gap between targets", `${gapMin || "—"}–${gapMax || "—"} min`],
                ["Fixed runs", fixed.trim() || "—"],
              ].map(([k, v]) => (
                <div key={k} className="flex items-center justify-between gap-3 px-5 py-3.5">
                  <span className="text-[13px] text-muted-foreground">{k}</span>
                  <span className="truncate text-[14px] font-bold tabular-nums">{v}</span>
                </div>
              ))}
            </div>
            <div className="flex items-center gap-2 border-t border-border px-5 py-4">
              <span className="relative flex h-2 w-2">
                {!isPaused && (
                  <span className="absolute h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
                )}
                <span
                  className={cn(
                    "h-2 w-2 rounded-full",
                    isPaused ? "bg-amber-500" : "bg-emerald-500"
                  )}
                />
              </span>
              <p className="text-[13px] text-muted-foreground">
                {isPaused
                  ? "Scraping is currently paused by admin (background checks will not run)"
                  : (() => {
                      const now = new Date();
                      const cur = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
                      const isDay =
                        dayStart <= nightStart
                          ? cur >= dayStart && cur < nightStart
                          : cur >= dayStart || cur < nightStart;
                      return isDay
                        ? `Day checks running now (${dayStart}–${nightStart})`
                        : `Night checks running now (${nightStart}–${dayStart})`;
                    })()}
              </p>
            </div>
          </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-2xl border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-muted text-foreground">
              <ShieldCheck size={17} strokeWidth={2.2} />
            </div>
            <div>
              <h2 className="text-[15px] font-bold tracking-tight">Scraper logs</h2>
              <p className="text-[12px] text-muted-foreground">
                Latest {RECENT_COUNT} runs and warnings
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            {LOG_FILTERS.map((f) => (
              <button
                key={f}
                onClick={() => { setLogFilter(f); setShowAll(false); }}
                className={cn(
                  "h-9 rounded-full px-3.5 text-[13px] font-bold",
                  logFilter === f
                    ? "bg-foreground text-background"
                    : "bg-muted text-foreground hover:bg-border"
                )}
              >
                {f}
              </button>
            ))}
          </div>
        </div>
        <div className="divide-y divide-border">
          {logsError && (
            <p className="px-5 py-4 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
              {logsError}
            </p>
          )}
          {logs.map((l) => (
            <div key={l.id} className="flex items-start gap-3 px-5 py-3.5">
              <span
                className={cn(
                  "mt-1.5 h-2 w-2 shrink-0 rounded-full",
                  l.tone === "ok" ? "bg-emerald-500" : "bg-amber-500"
                )}
              />
              <div className="min-w-0 flex-1">
                <p className="text-[14px]">{l.message}</p>
                <p className="text-[12px] tabular-nums text-muted-foreground">
                  {(() => {
                    const d = new Date(l.time);
                    return Number.isNaN(d.getTime()) ? l.time : d.toLocaleString();
                  })()}
                </p>
              </div>
              <span
                className={cn(
                  "shrink-0 rounded-full px-2.5 py-1 text-[11px] font-bold",
                  l.tone === "ok"
                    ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                    : "bg-amber-500/10 text-amber-700 dark:text-amber-300"
                )}
              >
                {l.tone === "ok" ? "Run" : "Warning"}
              </span>
            </div>
          ))}
          {logs.length === 0 && (
            <p className="px-5 py-8 text-center text-sm text-muted-foreground">
              No logs in this filter.
            </p>
          )}
        </div>
        {(showAll || logs.length >= RECENT_COUNT) && (
          <button
            onClick={() => setShowAll((s) => !s)}
            className="flex w-full items-center justify-center gap-1.5 border-t border-border py-3 text-[13px] font-bold text-muted-foreground hover:text-foreground"
          >
            <ChevronDown size={14} className={cn("transition-transform", showAll && "rotate-180")} />
            {showAll ? "Show less" : `Show more logs`}
          </button>
        )}
      </div>
    </div>
  );
}
