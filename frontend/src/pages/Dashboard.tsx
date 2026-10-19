import { useEffect, useMemo, useState } from "react";
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Eye,
  FileWarning,
  ImagePlus,
  Radio,
  ShieldCheck,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { cn } from "../lib/utils";

type DashOut = {
  targets: number;
  paused?: boolean;
  sessions: { total: number; live: number };
  latest: { id?: number; account: string; type: string; detail: string; detected: string }[];
};

type SessionRow = { name: string; status: string; last_check: string; targets: string[] };
type SchedOut = { running: boolean; paused: boolean; cycle_active: boolean; mode: string; interval_min: number; next_run_in_sec: number; last_cycle: string; last_result: string; cycle?: { reason: string } };
type ActRow = { type: string; date: string; detected: string };

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function weekBuckets(rows: ActRow[]) {
  const days: { day: string; posts: number; stories: number; reels: number }[] = DAY_NAMES.map((day) => ({ day, posts: 0, stories: 0, reels: 0 }));
  for (const r of rows) {
    const d = new Date(r.date + "T12:00:00");
    if (Number.isNaN(d.getTime())) continue;
    const idx = (d.getDay() + 6) % 7; // Monday-first
    if (r.type === "New post") days[idx].posts += 1;
    else if (r.type === "New story") days[idx].stories += 1;
    else if (r.type === "New reel") days[idx].reels += 1;
  }
  return days;
}

function timeAgo(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 60) return `${s} sec ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} h ago`;
  return `${Math.floor(h / 24)} d ago`;
}

type WeekDay = { day: string; posts: number; stories: number; reels: number };

const CHART_W = 700;
const CHART_H = 230;
const PAD_X = 34;
const PAD_TOP = 18;
const PAD_BOTTOM = 30;

/** Dynamic, nice rounded ceil that always has headroom above the data. */
function chartMax(week: WeekDay[]) {
  const maxVal = Math.max(
    1,
    ...week.flatMap((w) => [w.posts, w.stories, w.reels])
  );
  const q = Math.ceil((maxVal * 1.15) / 4);
  return Math.max(4, q * 4);
}

function xPos(i: number, n: number) {
  return PAD_X + (i * (CHART_W - PAD_X * 2)) / (n - 1);
}

function yPos(v: number, max: number) {
  const h = CHART_H - PAD_TOP - PAD_BOTTOM;
  return PAD_TOP + (1 - Math.min(v, max) / max) * h;
}

/** Smooth line whose control points never overshoot the segment's endpoints. */
function smoothLine(week: WeekDay[], key: "posts" | "stories" | "reels", max: number) {
  const pts = week.map((w, i) => [xPos(i, week.length), yPos(w[key], max)] as const);
  let d = `M ${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i];
    const [x1, y1] = pts[i + 1];
    const mx = (x0 + x1) / 2;
    d += ` C ${mx},${y0} ${mx},${y1} ${x1},${y1}`;
  }
  return d;
}

function areaFill(week: WeekDay[], key: "posts" | "stories" | "reels", max: number) {
  const base = CHART_H - PAD_BOTTOM;
  return `${smoothLine(week, key, max)} L ${xPos(week.length - 1, week.length)},${base} L ${xPos(0, week.length)},${base} Z`;
}

export function Dashboard() {
  const { currentUser } = useAuth();
  const [dash, setDash] = useState<DashOut | null>(null);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [sched, setSched] = useState<SchedOut | null>(null);
  const [week, setWeek] = useState(weekBuckets([]));
  const [dayCount, setDayCount] = useState(0);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const [d, s, sc] = await Promise.all([
          api<DashOut>("/dashboard"),
          api<SessionRow[]>("/sessions"),
          api<SchedOut>("/schedule/status"),
        ]);
        if (!live) return;
        setDash(d);
        setSessions(s);
        setSched(sc);
        const since = new Date();
        since.setDate(since.getDate() - 7);
        const rows = await api<ActRow[]>("/activity", {
          params: { date_from: since.toISOString().slice(0, 10), limit: 5000 },
        });
        if (!live) return;
        setWeek(weekBuckets(rows));
        const dayAgo = Date.now() - 24 * 3600 * 1000;
        setDayCount(
          rows.filter(
            (r) =>
              (r.type === "New post" || r.type === "New reel") &&
              new Date(r.detected).getTime() >= dayAgo
          ).length
        );
        setLoadError("");
      } catch {
        if (live) setLoadError("Could not load dashboard data.");
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    const poll = async () => {
      try {
        const sc = await api<SchedOut>("/schedule/status");
        if (live) setSched(sc);
      } catch {
        /* keep last */
      }
    };
    const t = setInterval(poll, 5000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, []);

  const WEEK = week;
  const paused = sched?.paused ?? dash?.paused ?? false;
  const sessionsLive = dash?.sessions?.live ?? 0;
  const sessionsTotal = dash?.sessions?.total ?? sessions.length;
  // While scraping is stopped, a session that is not "Live" is not a problem —
  // it is stopped on purpose. Counting those as "attention needed" is exactly
  // the contradiction this page used to show ("2 needed" under "nothing
  // pending"), so paused means zero.
  const attention = paused ? 0 : sessions.filter((s) => s.status !== "Live").length;
  const allPaused = paused && sessionsTotal > 0;

  const STATS = [
    {
      label: "Monitored accounts",
      value: String(dash?.targets ?? "—"),
      delta: `${sessionsTotal} sessions mapped`,
      up: true,
      icon: Eye,
      tile: "from-neutral-800 to-neutral-950",
      glow: "shadow-[0_8px_20px_-8px_rgba(0,0,0,0.6)]",
    },
    {
      label: "Active sessions",
      value: `${sessionsLive} / ${sessionsTotal}`,
      delta: allPaused
        ? "All paused by admin"
        : attention === 0
          ? "All sessions live"
          : `${attention} need attention`,
      up: attention === 0 || allPaused,
      icon: Radio,
      tile: "from-emerald-500 to-teal-600",
      glow: "shadow-[0_8px_20px_-8px_rgba(16,185,129,0.7)]",
    },
    {
      label: "New posts (24h)",
      value: String(dayCount),
      delta: "Posts + reels, last 24 hours",
      up: true,
      icon: ImagePlus,
      tile: "from-amber-500 to-orange-600",
      glow: "shadow-[0_8px_20px_-8px_rgba(245,158,11,0.7)]",
    },
    {
      label: "Attention needed",
      value: String(attention),
      delta: allPaused ? "Nothing pending — paused" : attention === 0 ? "Nothing pending" : "Sessions not live",
      up: false,
      icon: FileWarning,
      tile: "from-rose-500 to-pink-600",
      glow: "shadow-[0_8px_20px_-8px_rgba(244,63,94,0.7)]",
    },
  ];

  const EVENTS = useMemo(
    () =>
      (dash?.latest ?? []).map((e, i) => ({
        key: e.id ?? `${e.account}-${e.detected}-${i}`,
        account: e.account,
        type: e.type,
        detail: e.detail,
        time: timeAgo(e.detected),
        tone:
          e.type === "New post"
            ? "text-emerald-800 dark:text-emerald-300"
            : e.type === "New story"
              ? "text-sky-600 dark:text-sky-300"
              : e.type === "Username watch"
                ? "text-amber-800 dark:text-amber-300"
                : e.type === "New reel"
                  ? "text-violet-600 dark:text-violet-300"
                  : e.type === "Following change"
                    ? "text-pink-600 dark:text-pink-300"
                    : "text-red-500",
      })),
    [dash]
  );

  const SESSIONS = sessions.slice(0, 4).map((s) => ({
    name: s.name,
    targets: s.targets.length,
    status: s.status,
    checked: s.last_check,
  }));
  const totalPosts = WEEK.reduce((a, w) => a + w.posts, 0);
  const totalStories = WEEK.reduce((a, w) => a + w.stories, 0);
  const totalReels = WEEK.reduce((a, w) => a + w.reels, 0);
  const YMAX = chartMax(WEEK);
  const yTicks = [0, YMAX / 4, YMAX / 2, (YMAX * 3) / 4, YMAX];
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="font-serif text-[clamp(32px,3.4vw,44px)] leading-[1.05] tracking-tight">
            {greeting}, {currentUser?.username ?? "Admin"}
          </h1>
          {loadError && (
            <p className="mt-2 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
              {loadError}
            </p>
          )}
        </div>
        <div className="flex flex-col items-end gap-2">
          <p className="max-w-[320px] text-right text-[12px] leading-relaxed text-muted-foreground">
            {sched?.paused
              ? sched.cycle_active
                ? "Paused by admin — the running check is finishing, then nothing new starts."
                : "Scraping is paused by admin. Nothing is being checked."
              : "Monitoring is on schedule."}{" "}
            {sched && !sched.paused
              ? `Next cycle in ${Math.max(1, Math.round(sched.next_run_in_sec / 60))} minutes (${sched.mode} · ~${sched.interval_min} min avg).`
              : sched && sched.paused
                ? `Rhythm when resumed: ${sched.mode} · ~${sched.interval_min} min avg.`
                : "Loading schedule…"}
          </p>
          <div className="flex items-center gap-2.5 rounded-full border border-border bg-card py-2 pl-4 pr-5 text-xs text-muted-foreground">
            <span className="relative flex h-2 w-2">
              <span className="absolute h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
            </span>
            <span className="font-semibold text-foreground">
              {sched?.paused ? "Paused" : sched?.running ? "Live" : "Starting"}
            </span>
            <span className="font-mono text-[11px] tabular-nums">
              {sched ? `${sched.mode} · ~${sched.interval_min}m` : "…"}
            </span>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {STATS.map((s) => (
          <div
            key={s.label}
            className="rounded-2xl border border-border bg-card p-5 text-card-foreground"
          >
            <div className="flex items-center justify-between">
              <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-muted-foreground">
                {s.label}
              </p>
              <div
                className={cn(
                  "flex h-9 w-9 items-center justify-center rounded-2xl bg-muted text-foreground"
                )}
              >
                <s.icon size={16} strokeWidth={2.2} />
              </div>
            </div>
            <p className="mt-2 text-[34px] font-bold leading-none tracking-tight tabular-nums">
              {s.value}
            </p>
            <p
              className={cn(
                "mt-3 inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold",
                s.up
                  ? "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                  : "bg-amber-500/10 text-amber-800 dark:text-amber-300"
              )}
            >
              {s.up ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}
              {s.delta}
            </p>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="rounded-2xl border border-border bg-card p-5 text-card-foreground xl:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold">Weekly activity</h2>
              <p className="text-xs text-muted-foreground">
                Detection flow across the week
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span className="flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-muted-foreground">
                <span className="h-2 w-2 rounded-full bg-foreground" />
                Posts · {totalPosts}
              </span>
              <span className="flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-muted-foreground">
                <span className="h-2 w-2 rounded-full bg-[#d17711]" />
                Stories · {totalStories}
              </span>
              <span className="flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-muted-foreground">
                <span className="h-2 w-2 rounded-full bg-[#8b5cf6]" />
                Reels · {totalReels}
              </span>
            </div>
          </div>

          <svg
            viewBox={`0 0 ${CHART_W} ${CHART_H}`}
            className="mt-4 w-full"
            role="img"
            aria-label="Weekly detection flow chart"
          >
            <defs>
              <linearGradient id="flowPosts" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#a1a1aa" stopOpacity="0.22" />
                <stop offset="100%" stopColor="#a1a1aa" stopOpacity="0.01" />
              </linearGradient>
              <linearGradient id="flowStories" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#d17711" stopOpacity="0.22" />
                <stop offset="100%" stopColor="#d17711" stopOpacity="0.01" />
              </linearGradient>
              <linearGradient id="flowReels" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.2" />
                <stop offset="100%" stopColor="#8b5cf6" stopOpacity="0.01" />
              </linearGradient>
            </defs>

            {yTicks.map((g) => (
              <g key={g}>
                <line
                  x1={PAD_X}
                  x2={CHART_W - PAD_X}
                  y1={yPos(g, YMAX)}
                  y2={yPos(g, YMAX)}
                  className="stroke-border"
                  strokeDasharray="3 5"
                  strokeWidth="1"
                />
                <text
                  x={PAD_X - 8}
                  y={yPos(g, YMAX) + 4}
                  textAnchor="end"
                  fontSize="10"
                  className="fill-muted-foreground"
                >
                  {g}
                </text>
              </g>
            ))}

            <path d={areaFill(WEEK, "stories", YMAX)} fill="url(#flowStories)" />
            <path d={areaFill(WEEK, "posts", YMAX)} fill="url(#flowPosts)" />
            <path d={areaFill(WEEK, "reels", YMAX)} fill="url(#flowReels)" />
            <path
              d={smoothLine(WEEK, "reels", YMAX)}
              fill="none"
              stroke="#8b5cf6"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <path
              d={smoothLine(WEEK, "stories", YMAX)}
              fill="none"
              stroke="#d17711"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <path
              d={smoothLine(WEEK, "posts", YMAX)}
              fill="none"
              stroke="currentColor"
              className="text-foreground"
              strokeWidth="2.5"
              strokeLinecap="round"
            />

            {WEEK.map((w, i) => (
              <g key={w.day}>
                <circle
                  cx={xPos(i, WEEK.length)}
                  cy={yPos(w.posts, YMAX)}
                  r="4"
                  fill="currentColor"
                  className="text-foreground"
                  stroke="hsl(var(--card))"
                  strokeWidth="2"
                />
                <circle
                  cx={xPos(i, WEEK.length)}
                  cy={yPos(w.stories, YMAX)}
                  r="4"
                  fill="#d17711"
                  stroke="hsl(var(--card))"
                  strokeWidth="2"
                />
                <circle
                  cx={xPos(i, WEEK.length)}
                  cy={yPos(w.reels, YMAX)}
                  r="3"
                  fill="#8b5cf6"
                  stroke="hsl(var(--card))"
                  strokeWidth="2"
                />
                <text
                  x={xPos(i, WEEK.length)}
                  y={CHART_H - 8}
                  textAnchor="middle"
                  fontSize="11"
                  className="fill-muted-foreground"
                >
                  {w.day}
                </text>
              </g>
            ))}
          </svg>
        </div>

        <div className="rounded-2xl border border-border bg-card p-5 text-card-foreground">
          <h2 className="text-sm font-semibold">Session health</h2>
          <p className="text-xs text-muted-foreground">
            Fixed mapping, 4 to 5 targets each
          </p>
          <div className="mt-4 space-y-3">
            {SESSIONS.map((s) => (
              <div
                key={s.name}
                className="flex items-center justify-between rounded-xl border border-border px-3 py-2.5"
              >
                <div>
                  <p className="text-[13px] font-medium">{s.name}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {s.targets} targets · checked {s.checked}
                  </p>
                </div>
                <span
                  className={cn(
                    "rounded-full px-2.5 py-1 text-[11px] font-medium",
                    s.status === "Live"
                      ? "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                      : "bg-amber-500/10 text-amber-800 dark:text-amber-300"
                  )}
                >
                  {s.status}
                </span>
              </div>
            ))}
          </div>
          <Link
            to="/dummies"
            className="mt-3 flex items-center justify-center gap-1 rounded-xl border border-border py-2 text-[12px] font-bold text-muted-foreground hover:text-foreground"
          >
            View all sessions <ArrowRight size={13} />
          </Link>
        </div>
      </div>

      <div className="overflow-hidden rounded-2xl border border-border bg-card text-card-foreground">
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold">Latest events</h2>
            <p className="text-xs text-muted-foreground">
              Latest 5 detections across all targets
            </p>
          </div>
          <div className="flex items-center gap-3">
            <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <ShieldCheck size={14} />
              ID-based detection
            </span>
            <Link
              to="/activity"
              className="flex items-center gap-1 text-xs font-bold text-muted-foreground hover:text-foreground"
            >
              View all <ArrowRight size={13} />
            </Link>
          </div>
        </div>
        <div className="divide-y divide-border">
          {EVENTS.slice(0, 5).map((e) => (
            <div
              key={e.key}
              className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{e.account}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {e.detail}
                </p>
              </div>
              <div className="flex items-center gap-3">
                <span className={cn("text-xs font-medium", e.tone)}>
                  {e.type}
                </span>
                <span className="text-xs text-muted-foreground">{e.time}</span>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
