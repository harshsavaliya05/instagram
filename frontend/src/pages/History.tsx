import { useEffect, useMemo, useState } from "react";
import { CalendarDays, ChevronDown, Download, Search, X } from "lucide-react";
import { downloadExcel } from "../exportExcel";
import { api, ApiError } from "../api";
import { cn, plural } from "../lib/utils";

type HItem = {
  id?: number;
  account: string;
  type: string;
  event: string;
  date: string;
  time: string;
};

type HistRow = {
  id?: number;
  account: string;
  type: string;
  detail: string;
  date: string;
  detected: string;
};

type TargetMini = {
  username: string;
  bio: string;
  posts: number;
  followers: string;
  following: string;
  avatar_url: string;
};

const TYPES = ["All", "New post", "New reel", "New story", "Deleted", "Username watch", "Profile update", "Following change"];

const TONES: Record<string, string> = {
  "New post": "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
  "New reel": "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  "New story": "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  Deleted: "bg-red-500/10 text-[#9e0a0a] dark:text-red-400",
  "Username watch": "bg-amber-500/10 text-amber-800 dark:text-amber-300",
  "Profile update": "bg-teal-500/10 text-teal-700 dark:text-teal-300",
  "Profile change": "bg-teal-500/10 text-teal-700 dark:text-teal-300",
  "Following change": "bg-pink-500/10 text-pink-700 dark:text-pink-300",
};

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

function monthLabel(key: string) {
  const [y, m] = key.split("-").map(Number);
  return `${MONTHS[m - 1]} ${y}`;
}

export function History() {
  const [q, setQ] = useState("");
  const [type, setType] = useState("All");
  const [from, setFrom] = useState("2020-01-01");
  const [to, setTo] = useState(() => new Date().toISOString().slice(0, 10));
  const [dropOpen, setDropOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [accounts, setAccounts] = useState<string[]>([]);
  const [targets, setTargets] = useState<TargetMini[]>([]);
  const [rows, setRows] = useState<HItem[]>([]);
  const [loadError, setLoadError] = useState("");
  const [avatarFailed, setAvatarFailed] = useState(false);

  useEffect(() => {
    api<TargetMini[]>("/targets")
      .then((list) => {
        setAccounts(list.map((t) => t.username).sort());
        setTargets(list);
      })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : "Could not load accounts."));
  }, []);

  const needle = q.trim().toLowerCase();
  const exact = accounts.find((a) => a === needle) ?? null;
  const profile = exact
    ? (targets.find((t) => t.username === exact) ?? null)
    : null;
  const suggestions = !exact && needle
    ? accounts.filter((a) => a.includes(needle)).slice(0, 6)
    : [];

  useEffect(() => {
    if (!exact) {
      setRows([]);
      return;
    }
    let live = true;
    setAvatarFailed(false);
    api<HistRow[]>("/history", {
      params: {
        account: exact,
        type,
        date_from: from || "2020-01-01",
        date_to: to || "2999-12-31",
      },
    })
      .then((data) => {
        if (!live) return;
        setRows(
          data
            .map((r) => {
              const d = new Date(r.detected);
              const time = Number.isNaN(d.getTime())
                ? ""
                : d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
              return { id: r.id, account: r.account, type: r.type, event: r.detail, date: r.date, time };
            })
            .sort((a, b) => (a.date < b.date ? 1 : -1))
        );
        setLoadError("");
      })
      .catch((e) => {
        if (!live) return;
        setLoadError(e instanceof ApiError ? e.message : "Could not load history.");
      });
    return () => {
      live = false;
    };
  }, [exact, type, from, to]);

  const months = useMemo(() => {
    const m = new Map<string, HItem[]>();
    rows.forEach((r) => {
      const key = r.date.slice(0, 7);
      const list = m.get(key) ?? [];
      list.push(r);
      m.set(key, list);
    });
    return [...m.entries()];
  }, [rows]);

  useEffect(() => {
    if (months.length > 0) setOpen(new Set([months[0][0]]));
    else setOpen(new Set());
  }, [q, type, from, to]);

  const toggle = (key: string) =>
    setOpen((p) => {
      const n = new Set(p);
      if (n.has(key)) n.delete(key);
      else n.add(key);
      return n;
    });

  const counts = useMemo(() => {
    const m = new Map<string, number>();
    rows.forEach((r) => m.set(r.type, (m.get(r.type) ?? 0) + 1));
    return m;
  }, [rows]);

  const exportRows = () => {
    downloadExcel(
      "account-history.xlsx",
      "History",
      ["Account", "Type", "Event", "Date", "Time"],
      rows.map((r) => [r.account, r.type, r.event, r.date, r.time])
    );
  };

  const searching = q.trim().length > 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[13px] font-semibold text-muted-foreground">
            History
          </p>
          <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
            Account timeline
          </h1>
          <p className="mt-1 text-[14px] text-muted-foreground">
            Complete audit trail of one account. Type a username to inspect
            everything ever detected for it.
          </p>
          {loadError && (
            <p className="mt-1 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
              {loadError}
            </p>
          )}
        </div>
        <button
          onClick={exportRows}
          disabled={!searching || rows.length === 0}
          className="flex h-12 items-center gap-1.5 rounded-full bg-[#e60023] px-5 text-[14px] font-bold text-white hover:bg-[#cc001f] disabled:opacity-40"
        >
          <Download size={15} /> Download Excel
        </button>
      </div>

      <div className="relative">
        <div className="flex h-12 items-center gap-2 rounded-full border border-border bg-card px-4">
          <Search size={15} className="shrink-0 text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setDropOpen(true);
              setHi(0);
            }}
            onFocus={() => setDropOpen(true)}
            onBlur={() => setTimeout(() => setDropOpen(false), 150)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown" && suggestions.length > 0) {
                e.preventDefault();
                setDropOpen(true);
                setHi((h) => (h + 1) % suggestions.length);
              } else if (e.key === "ArrowUp" && suggestions.length > 0) {
                e.preventDefault();
                setHi((h) => (h - 1 + suggestions.length) % suggestions.length);
              } else if (e.key === "Enter" && suggestions.length > 0 && !exact) {
                setQ(suggestions[Math.min(hi, suggestions.length - 1)]);
                setDropOpen(false);
              } else if (e.key === "Escape") {
                setDropOpen(false);
              }
            }}
            placeholder="Type a username, e.g. diamond_house_mumbai"
            className="w-full bg-transparent text-[16px] outline-none placeholder:text-muted-foreground"
          />
          {q.length > 0 && (
            <button
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => setQ("")}
              title="Clear search"
              className="shrink-0 rounded-full p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X size={14} />
            </button>
          )}
        </div>
        {dropOpen && !exact && needle.length > 0 && suggestions.length > 0 && (
          <div className="absolute inset-x-0 top-full z-20 mt-2 overflow-hidden rounded-2xl border border-border bg-card shadow-xl">
            {suggestions.map((a, i) => (
              <button
                key={a}
                onMouseDown={() => {
                  setQ(a);
                  setDropOpen(false);
                  (document.activeElement as HTMLElement | null)?.blur?.();
                }}
                onMouseEnter={() => setHi(i)}
                className={`flex w-full items-center gap-3 px-4 py-3 text-left text-[14px] font-semibold ${
                  i === hi ? "bg-muted" : ""
                }`}
              >
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-muted text-[13px] font-bold">
                  {a.slice(0, 1).toUpperCase()}
                </span>
                <span className="truncate">{a}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        <label className="flex h-12 min-w-0 flex-1 items-center gap-1.5 rounded-full border border-border bg-card px-3 text-sm sm:max-w-[210px]">
          <CalendarDays size={14} className="shrink-0 text-muted-foreground" />
          <input
            type="date"
            aria-label="From date"
            value={from}
            max={to}
            onChange={(e) => setFrom(e.target.value)}
            className="w-full min-w-0 bg-transparent text-[13px] outline-none"
          />
        </label>
        <span className="shrink-0 text-[13px] text-muted-foreground">to</span>
        <label className="flex h-12 min-w-0 flex-1 items-center rounded-full border border-border bg-card px-3 text-sm sm:max-w-[210px]">
          <input
            type="date"
            aria-label="To date"
            value={to}
            min={from}
            onChange={(e) => setTo(e.target.value)}
            className="w-full min-w-0 bg-transparent text-[13px] outline-none"
          />
        </label>
      </div>

      {!searching && (
        <div className="rounded-2xl border border-dashed border-border p-10 text-center">
          <p className="text-[15px] font-bold">Search an account to see its timeline</p>
          <p className="mt-1 text-[13px] text-muted-foreground">
            Every post, reel, story, and change ever detected, grouped by month.
          </p>
        </div>
      )}

      {searching && !exact && suggestions.length > 0 && (
        <div className="rounded-2xl border border-border bg-card p-5">
          <p className="text-[14px] font-bold">No exact match. Did you mean:</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {suggestions.map((a) => (
              <button
                key={a}
                onClick={() => setQ(a)}
                className="h-10 rounded-full bg-muted px-4 text-[13px] font-bold hover:bg-border"
              >
                {a}
              </button>
            ))}
          </div>
        </div>
      )}

      {searching && !exact && suggestions.length === 0 && (
        <p className="rounded-2xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          No account found with this name. Check the spelling.
        </p>
      )}

      {exact && (
        <div className="rounded-2xl border border-border bg-card p-5">
          <div className="flex items-center gap-4">
            {profile?.avatar_url && !avatarFailed ? (
              <img
                src={profile.avatar_url}
                alt={`${exact} profile photo`}
                referrerPolicy="no-referrer"
                onError={() => setAvatarFailed(true)}
                className="h-16 w-16 shrink-0 rounded-full border border-border object-cover"
              />
            ) : (
              <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-muted text-[22px] font-bold text-foreground">
                {exact.slice(0, 1).toUpperCase()}
              </div>
            )}
            <div className="min-w-0 flex-1">
              <p className="truncate text-[20px] font-bold tracking-tight">{exact}</p>
              <p className="truncate text-[13px] text-muted-foreground">
                {profile?.bio ?? "Profile data loads with the watchlist record."}
              </p>
              <p className="mt-0.5 text-[13px] text-muted-foreground">
                {plural(rows.length, "event")} in range
              </p>
            </div>
          </div>
          {profile && (
            <div className="mt-4 grid grid-cols-3 gap-2 text-center">
              {[
                [String(profile.posts), "Posts"],
                [profile.followers, "Followers"],
                [profile.following, "Following"],
              ].map(([v, l]) => (
                <div key={l} className="rounded-xl bg-muted/60 px-2 py-2.5">
                  <p className="text-[17px] font-bold tabular-nums">{v}</p>
                  <p className="text-[11px] text-muted-foreground">{l}</p>
                </div>
              ))}
            </div>
          )}
          {counts.size > 0 && (
            <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[...counts.entries()].slice(0, 4).map(([t, c]) => (
                <div key={t} className="rounded-xl bg-muted/60 px-3 py-2.5 text-center">
                  <p className="text-[18px] font-bold tabular-nums">{c}</p>
                  <p className="truncate text-[11px] text-muted-foreground">{t}</p>
                </div>
              ))}
            </div>
          )}
          <div className="mt-4 flex flex-wrap gap-2 border-t border-border pt-4">
            {TYPES.map((t) => (
              <button
                key={t}
                onClick={() => setType(t)}
                className={cn(
                  "h-9 rounded-full px-3.5 text-[13px] font-bold transition-colors",
                  type === t
                    ? "bg-foreground text-background"
                    : "bg-muted text-foreground hover:bg-border"
                )}
              >
                {t}
              </button>
            ))}
          </div>
        </div>
      )}

      {exact && rows.length === 0 && (
        <p className="rounded-2xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          No events in this range. Widen the dates or clear the type filter.
        </p>
      )}

      <div className="space-y-3">
        {months.map(([key, items]) => {
          const isOpen = open.has(key);
          return (
            <div key={key} className="overflow-hidden rounded-2xl border border-border bg-card">
              <button
                onClick={() => toggle(key)}
                className="flex w-full items-center gap-3 px-5 py-4 text-left hover:bg-muted/40"
              >
                <ChevronDown
                  size={16}
                  className={cn(
                    "shrink-0 text-muted-foreground transition-transform",
                    !isOpen && "-rotate-90"
                  )}
                />
                <span className="flex-1 text-[15px] font-bold tracking-tight">
                  {monthLabel(key)}
                </span>
                <span className="rounded-full bg-muted px-2.5 py-1 text-[11px] font-bold text-muted-foreground">
                  {plural(items.length, "event")}
                </span>
              </button>
              {isOpen && (
                <div className="divide-y divide-border border-t border-border">
                  {items.map((r) => (
                    <div
                      key={r.id ?? `${r.event}-${r.date}-${r.time}`}
                      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3"
                    >
                      <span
                        className={cn(
                          "rounded-full px-2.5 py-1 text-[11px] font-bold",
                          TONES[r.type] ?? "bg-muted text-muted-foreground"
                        )}
                      >
                        {r.type}
                      </span>
                      <p className="min-w-0 flex-1 basis-48 text-[14px] font-medium">
                        {r.event}
                      </p>
                      <span className="text-[12px] tabular-nums text-muted-foreground">
                        {r.date.slice(8, 10)} · {r.time}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
