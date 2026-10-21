import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AgGridReact } from "ag-grid-react";
import { type ColDef, type ICellRendererParams } from "ag-grid-community";
import { CalendarDays, Download, Eye, ExternalLink, Play, X } from "lucide-react";
import { useTheme } from "../theme";
import { darkGrid, lightGrid } from "../gridTheme";
import { downloadExcel } from "../exportExcel";
import { api, ApiError } from "../api";
import { cn, safeHref } from "../lib/utils";
import { useViewportWidth } from "../lib/useViewport";
import { useDialog } from "../components/useDialog";

const FILTERS = ["All", "New post", "New reel", "New story", "Deleted", "Username watch", "Profile update", "Following change"] as const;

function timeAgo(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 60) return `${s} sec ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} d ago`;
  return `${Math.floor(d / 30)} mo ago`;
}

function mediaSrc(url?: string): string {
  if (!url) return "";
  if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("blob:") || url.startsWith("data:")) {
    return url;
  }
  if (import.meta.env.VITE_DEMO_MODE === "true") {
    // Static demo ships the media files in /public/media (same origin).
    if (url.startsWith("/")) return url;
    return `/media/${url}`;
  }
  const base = import.meta.env.VITE_API_URL ?? "";
  if (url.startsWith("/")) {
    return `${base}${url}`;
  }
  return `${base}/media/${url}`;
}

/** Image that can never show a broken-image icon.

 * A cover can be missing (an old detection whose file was never re-fetched, or
 * a download that failed), and a browser renders that as an ugly broken icon.
 * On error we swap in the same quiet placeholder the "no media" case uses.
 */
function MediaImg({
  src,
  alt,
  className,
  fallback,
}: {
  src: string;
  alt: string;
  className?: string;
  fallback?: ReactNode;
}) {
  const [bad, setBad] = useState(false);
  if (bad || !src) return <>{fallback ?? null}</>;
  return (
    <img
      src={src}
      alt={alt}
      className={className}
      referrerPolicy="no-referrer"
      onError={() => setBad(true)}
    />
  );
}

type Row = {
  account: string;
  type: string;
  detail: string;
  date: string;
  detected: string;
  link: string;
  caption: string;
  person?: string;
  oldText?: string;
  newText?: string;
  mediaUrl?: string;
};

type ApiRow = {
  account: string;
  type: string;
  detail: string;
  date: string;
  detected: string;
  link: string;
  caption: string;
  media_url?: string;
  person?: string;
  oldText?: string;
  newText?: string;
};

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

function TypeBadge(props: ICellRendererParams<Row>) {
  return (
    <span
      className={cn(
        "rounded-full px-2.5 py-1 text-[11px] font-bold",
        TONES[props.value as string] ?? "bg-muted text-muted-foreground"
      )}
    >
      {props.value}
    </span>
  );
}

export function Activity() {
  const { theme } = useTheme();
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("All");
  const todayStr = () => new Date().toISOString().slice(0, 10);
  const [to, setTo] = useState(() => todayStr());
  const [from, setFrom] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 60);
    return d.toISOString().slice(0, 10);
  });
  const [preset, setPreset] = useState<string | null>("60");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<Row | null>(null);
  const dialog = useDialog(!!selected, () => setSelected(null), "Detection details");
  const [checked, setChecked] = useState(0);
  const [picked, setPicked] = useState<Row[]>([]);
  const [shown, setShown] = useState(100);
  const [rows, setRows] = useState<Row[]>([]);
  const [loadError, setLoadError] = useState("");
  const gridRef = useRef<AgGridReact<Row>>(null);
  const vw = useViewportWidth();
  const mobile = vw < 768;
  const checkedCount = mobile ? picked.length : checked;

  useEffect(() => {
    let live = true;
    const t = setTimeout(async () => {
      try {
        const data = await api<ApiRow[]>("/activity", {
          params: {
            account: q.trim().toLowerCase().replace(/\s+/g, "_"),
            type: filter,
            date_from: from || "2020-01-01",
            date_to: to || "2999-12-31",
            // Well above the 500 that used to silently cut long ranges off.
            limit: 2000,
          },
        });
        if (!live) return;
        setRows(
          data.map((r) => ({
            account: r.account,
            type: r.type,
            detail: r.detail,
            date: r.date,
            detected: timeAgo(r.detected),
            link: r.link,
            caption: r.caption,
            person: r.person || undefined,
            oldText: r.oldText || undefined,
            newText: r.newText || undefined,
            mediaUrl: r.media_url || undefined,
          }))
        );
        setPicked([]);
        setShown(100);
        setLoadError("");
      } catch (e) {
        if (!live) return;
        setLoadError(e instanceof ApiError ? e.message : "Could not load activity.");
      }
    }, 350);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [filter, from, to, q]);

  const setRange = (key: string, days: number | null) => {
    setPreset(key);
    const today = todayStr();
    if (days === null) {
      setFrom("2020-01-01");
      setTo(today);
      return;
    }
    const end = new Date();
    const start = new Date(end);
    start.setDate(end.getDate() - days);
    setFrom(start.toISOString().slice(0, 10));
    setTo(today);
  };

  const exportRows = () => {
    const pickedRows = mobile
      ? picked
      : gridRef.current?.api.getSelectedRows() ?? [];
    const data = pickedRows.length > 0 ? pickedRows : rows;
    downloadExcel(
      "activity-report.xlsx",
      "Activity",
      ["Account", "Type", "Detail", "Date", "Detected", "Link"],
      data.map((r) => [r.account, r.type, r.detail, r.date, r.detected, r.link])
    );
  };

  const cols = useMemo<ColDef<Row>[]>(
    () => [
      { field: "account", headerName: "Account", sortable: true, filter: true, flex: 1.1, minWidth: 100 },
      { field: "type", headerName: "Type", sortable: true, filter: true, cellRenderer: TypeBadge, flex: 0.8, minWidth: 80, hide: vw < 900 },
      { field: "detail", headerName: "Detail", sortable: true, filter: true, flex: 2.2, minWidth: 140 },
      { field: "date", headerName: "Date", sortable: true, filter: true, flex: 0.7, minWidth: 70, hide: vw < 480 },
      { field: "detected", headerName: "Detected", sortable: true, flex: 0.7, minWidth: 70, hide: vw < 900 },
      {
        headerName: "",
        width: 44,
        sortable: false,
        filter: false,
        cellRenderer: (p: ICellRendererParams<Row>) => (
          <button
            onClick={() => setSelected(p.data ?? null)}
            title="View post"
            className="rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <Eye size={15} />
          </button>
        ),
      },
    ],
    [vw]
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[13px] font-semibold text-muted-foreground">
            Activity
          </p>
          <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
            All detections
          </h1>
          <p className="mt-1 text-[14px] text-muted-foreground">
            Pick a date range and a username to see its full action history.
          </p>
          {loadError && (
            <p className="mt-1 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
              {loadError}
            </p>
          )}
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-1.5 sm:flex-none">
          <label className="flex h-12 min-w-0 flex-1 items-center gap-1.5 rounded-full border border-border bg-card px-3 text-sm sm:flex-none">
            <CalendarDays size={14} className="shrink-0 text-muted-foreground" />
            <input
              type="date"
              aria-label="From date"
              value={from}
              max={to}
              onChange={(e) => {
                setFrom(e.target.value);
                setPreset(null);
              }}
              className="w-full min-w-0 bg-transparent text-[13px] outline-none"
            />
          </label>
          <span className="shrink-0 text-[13px] text-muted-foreground">to</span>
          <label className="flex h-12 min-w-0 flex-1 items-center rounded-full border border-border bg-card px-3 text-sm sm:flex-none">
            <input
              type="date"
              aria-label="To date"
              value={to}
              min={from}
              onChange={(e) => {
                setTo(e.target.value);
                setPreset(null);
              }}
              className="w-full min-w-0 bg-transparent text-[13px] outline-none"
            />
          </label>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {[
          { label: "7 days", key: "7", days: 7 },
          { label: "30 days", key: "30", days: 30 },
          { label: "60 days", key: "60", days: 60 },
          { label: "All time", key: "all", days: null },
        ].map((r) => (
          <button
            key={r.label}
            onClick={() => setRange(r.key, r.days as number | null)}
            aria-pressed={preset === r.key}
            className={cn(
              "h-9 rounded-full px-3.5 text-[13px] font-bold transition-colors",
              preset === r.key
                ? "bg-foreground text-background"
                : "border border-border bg-card text-muted-foreground hover:text-foreground"
            )}
          >
            {r.label}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search account, e.g. diamond_house_mumbai"
          className="h-12 w-72 rounded-full border border-border bg-card px-4 text-[16px] outline-none placeholder:text-muted-foreground"
        />
        {FILTERS.map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            aria-pressed={filter === f}
            className={cn(
              "h-10 rounded-full px-4 text-[14px] font-bold transition-colors",
              filter === f
                ? "bg-foreground text-background"
                : "bg-muted text-foreground hover:bg-border"
            )}
          >
            {f}
          </button>
        ))}
        <button
          onClick={exportRows}
          className="flex h-10 items-center gap-1.5 rounded-full bg-[#e60023] px-4 text-[14px] font-bold text-white hover:bg-[#cc001f]"
        >
          <Download size={14} /> Download Excel
          {checkedCount > 0 ? ` (${checkedCount})` : ""}
        </button>
      </div>

      {rows.length > 0 ? (
        mobile ? (
          <div className="space-y-2">
            <label className="flex items-center gap-2 px-1 text-[13px] font-semibold text-muted-foreground">
              <input
                type="checkbox"
                className="h-4 w-4 accent-[#e60023]"
                checked={picked.length > 0 && picked.length === rows.length}
                onChange={(e) => setPicked(e.target.checked ? rows : [])}
              />
              Select all ({rows.length})
            </label>
            {rows.slice(0, shown).map((r) => {
              const key = `${r.account}|${r.type}|${r.link}|${r.date}`;
              const on = picked.some(
                (p) => `${p.account}|${p.type}|${p.link}|${p.date}` === key
              );
              return (
                <div
                  key={key}
                  className="flex items-start gap-3 rounded-2xl border border-border bg-card p-4"
                >
                  <input
                    type="checkbox"
                    className="mt-1 h-4 w-4 shrink-0 accent-[#e60023]"
                    checked={on}
                    onChange={() =>
                      setPicked((p) =>
                        on ? p.filter((x) => x !== r) : [...p, r]
                      )
                    }
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="break-all text-[15px] font-bold">{r.account}</span>
                      <span
                        className={cn(
                          "rounded-full px-2 py-0.5 text-[10px] font-bold",
                          TONES[r.type] ?? "bg-muted text-muted-foreground"
                        )}
                      >
                        {r.type}
                      </span>
                    </div>
                    <p className="mt-1 break-words text-[13px] text-muted-foreground">
                      {r.detail}
                    </p>
                    <p className="mt-1.5 text-[11px] text-muted-foreground">
                      {r.date} · {r.detected}
                    </p>
                  </div>
                  <button
                    onClick={() => setSelected(r)}
                    title="View post"
                    className="shrink-0 rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <Eye size={15} />
                  </button>
                </div>
              );
            })}
            {shown < rows.length && (
              <button
                onClick={() => setShown((n) => n + 100)}
                className="h-12 w-full rounded-2xl border border-border bg-card text-[14px] font-bold"
              >
                Show more ({rows.length - shown} left)
              </button>
            )}
          </div>
        ) : (
        <div className="rounded-2xl border border-border bg-card">
          <AgGridReact<Row>
            ref={gridRef}
            theme={theme === "dark" ? darkGrid : lightGrid}
            rowData={rows}
            columnDefs={cols}
            defaultColDef={{ sortable: true, filter: true, resizable: true }}
            rowSelection={{ mode: "multiRow", checkboxes: true, headerCheckbox: true }}
            onSelectionChanged={() =>
              setChecked(gridRef.current?.api.getSelectedRows().length ?? 0)
            }
            pagination
            paginationPageSize={25}
            paginationPageSizeSelector={[25, 50, 100]}
            popupParent={document.body}
            domLayout="autoHeight"
          />
        </div>
        )
      ) : (
        <p className="rounded-2xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          No activity in this range. Widen the dates or clear the search.
        </p>
      )}

      {selected && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/50" onClick={() => setSelected(null)}>
          <div
            {...dialog}
            className="h-full w-full max-w-md overflow-y-auto bg-background p-6 text-foreground shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[13px] font-semibold text-muted-foreground">
                  {selected.type}
                </p>
                <h2 className="mt-1 text-[22px] font-bold tracking-tight">
                  {selected.account}
                </h2>
                <p className="mt-1 text-[13px] text-muted-foreground">
                  {selected.date} · {selected.detected}
                </p>
              </div>
              <button
                onClick={() => setSelected(null)}
                title="Close"
                className="rounded-full border border-border p-2 text-muted-foreground hover:text-foreground"
              >
                <X size={15} />
              </button>
            </div>

            <div className="mt-5">
              {selected.type === "Profile update" || selected.type === "Profile change" ? (
                <div className="flex items-center justify-center gap-6 rounded-2xl bg-muted p-6">
                  <div className="text-center">
                    <div className="flex h-20 w-20 items-center justify-center rounded-full bg-background border border-border text-[22px] font-bold text-muted-foreground overflow-hidden">
                      {selected.oldText ? (
                        <MediaImg
                          src={mediaSrc(selected.oldText)}
                          alt="Old photo"
                          className="h-full w-full object-cover"
                          fallback={selected.account.slice(0, 1).toUpperCase()}
                        />
                      ) : (
                        selected.account.slice(0, 1).toUpperCase()
                      )}
                    </div>
                    <p className="mt-2 text-[12px] font-bold text-muted-foreground">Old photo</p>
                  </div>
                  <span className="text-[20px] text-muted-foreground font-bold">→</span>
                  <div className="text-center">
                    <div className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-emerald-500 bg-background text-[22px] font-bold text-foreground overflow-hidden">
                      {(selected.newText || selected.mediaUrl) ? (
                        <MediaImg
                          src={mediaSrc(selected.newText || selected.mediaUrl)}
                          alt="New profile pic"
                          className="h-full w-full object-cover"
                          fallback={selected.account.slice(0, 1).toUpperCase()}
                        />
                      ) : (
                        selected.account.slice(0, 1).toUpperCase()
                      )}
                    </div>
                    <p className="mt-2 text-[12px] font-bold text-emerald-800 dark:text-emerald-300">New photo</p>
                  </div>
                </div>
              ) : selected.type === "Following change" && selected.person ? (
                <a
                  href={safeHref(selected.link)}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="flex items-center gap-4 rounded-2xl border border-border bg-card p-4 hover:border-ring"
                >
                  <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-muted text-[20px] font-bold text-foreground">
                    {selected.person.slice(0, 1).toUpperCase()}
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-[15px] font-bold text-foreground">
                      {selected.person}
                    </p>
                    <p className="text-[13px] text-muted-foreground">
                      {selected.detail.startsWith("Followed") ? "Newly followed account" : "Unfollowed account"} · tap to open profile
                    </p>
                  </div>
                </a>
              ) : selected.type === "Username watch" ? (
                <div className="flex items-center gap-4 rounded-2xl bg-muted p-5">
                  <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-background text-[22px] font-bold text-foreground">
                    {selected.account.slice(0, 1).toUpperCase()}
                  </div>
                  <div>
                    <p className="text-[15px] font-bold">{selected.account}</p>
                    <p className="text-[13px] text-muted-foreground">
                      Profile event. No media attached.
                    </p>
                  </div>
                </div>
              ) : selected.type === "New story" ? (
                <div className="mx-auto aspect-[9/16] w-full max-w-[240px] rounded-[28px] bg-gradient-to-b from-[#e60023] via-[#ff8a3d] to-[#ff3d81] p-1">
                  <div className="relative h-full w-full overflow-hidden rounded-[24px] bg-muted">
                    {selected.mediaUrl ? (
                      <>
                        <MediaImg
                          src={mediaSrc(selected.mediaUrl)}
                          alt="Story frame"
                          className="h-full w-full object-cover"
                          fallback={
                            <div className="flex h-full w-full flex-col items-center justify-center text-center text-muted-foreground">
                              <Eye size={26} />
                              <p className="mt-2 px-6 text-[13px] font-semibold text-foreground">
                                Story preview
                              </p>
                              <p className="mt-1 px-6 text-[12px]">
                                Frame could not be loaded.
                              </p>
                            </div>
                          }
                        />
                        <span className="absolute bottom-3 left-3 rounded-full bg-black/70 px-2.5 py-1 text-[11px] font-bold text-white">
                          Story
                        </span>
                      </>
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center text-center text-muted-foreground">
                        <Eye size={26} />
                        <p className="mt-2 px-6 text-[13px] font-semibold text-foreground">
                          Story preview
                        </p>
                        <p className="mt-1 px-6 text-[12px]">
                          Frame media was not saved for this story.
                        </p>
                      </div>
                    )}
                  </div>
                </div>
              ) : selected.type === "New reel" ? (
                <div className="relative mx-auto aspect-[9/16] w-full max-w-[240px] overflow-hidden rounded-[28px] bg-muted border border-border">
                  {selected.mediaUrl ? (
                    <MediaImg
                      src={mediaSrc(selected.mediaUrl)}
                      alt="Reel preview"
                      className="h-full w-full object-cover"
                      fallback={
                        <div className="flex h-full w-full flex-col items-center justify-center text-muted-foreground">
                          <Eye size={26} />
                          <p className="mt-2 px-6 text-center text-[13px] font-semibold text-foreground">
                            Reel preview
                          </p>
                          <p className="mt-1 px-6 text-center text-[12px]">
                            Video appears here once the scraper saves real media.
                          </p>
                        </div>
                      }
                    />
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center text-muted-foreground">
                      <Eye size={26} />
                      <p className="mt-2 px-6 text-center text-[13px] font-semibold text-foreground">
                        Reel preview
                      </p>
                      <p className="mt-1 px-6 text-center text-[12px]">
                        Video appears here once the scraper saves real media.
                      </p>
                    </div>
                  )}
                  <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
                    <span className="flex h-14 w-14 items-center justify-center rounded-full bg-[#e60023] text-white shadow-lg">
                      <Play size={22} fill="currentColor" />
                    </span>
                  </div>
                  <span className="absolute bottom-3 right-3 rounded-full bg-black/70 px-2.5 py-1 text-[11px] font-bold text-white">
                    Reel
                  </span>
                </div>
              ) : selected.mediaUrl ? (
                <div className="overflow-hidden rounded-2xl border border-border bg-black/5">
                  <MediaImg
                    src={mediaSrc(selected.mediaUrl)}
                    alt="Media preview"
                    className="w-full object-cover max-h-[420px]"
                    fallback={
                      <div className="flex aspect-square w-full flex-col items-center justify-center rounded-2xl bg-muted text-muted-foreground">
                        <Eye size={26} />
                        <p className="mt-2 px-6 text-center text-[13px] font-semibold text-foreground">
                          Post preview
                        </p>
                        <p className="mt-1 px-6 text-center text-[12px]">
                          Cover not stored for this event.
                        </p>
                      </div>
                    }
                  />
                </div>
              ) : (
                <div className="flex aspect-square w-full flex-col items-center justify-center rounded-2xl bg-muted text-muted-foreground">
                  <Eye size={26} />
                  <p className="mt-2 px-6 text-center text-[13px] font-semibold text-foreground">
                    Post preview
                  </p>
                  <p className="mt-1 px-6 text-center text-[12px]">
                    Photos appear here once the scraper saves real media.
                  </p>
                </div>
              )}
            </div>

            <p className="mt-5 text-[14px] leading-relaxed">{selected.caption}</p>
            <p className="mt-2 text-[13px] text-muted-foreground">{selected.detail}</p>

            {safeHref(selected.link) && (
              <a
                href={safeHref(selected.link)}
                target="_blank"
                rel="noreferrer noopener"
                className="mt-5 flex h-12 items-center justify-center gap-2 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
              >
                <ExternalLink size={15} /> Open on Instagram
              </a>
            )}
            {selected.link && (
              <p className="mt-3 text-center text-[12px] text-muted-foreground">
                {selected.link.includes("/p/") || selected.link.includes("/reel/")
                  ? "Direct link to post on Instagram"
                  : "Opens Instagram profile"}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
