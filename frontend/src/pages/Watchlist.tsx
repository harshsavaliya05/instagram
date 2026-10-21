import { useEffect, useMemo, useRef, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import { Download, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { type Target } from "../data";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import { darkGrid, lightGrid } from "../gridTheme";
import { downloadExcel } from "../exportExcel";
import { useTheme } from "../theme";
import { cn, plural } from "../lib/utils";
import { useViewportWidth } from "../lib/useViewport";
import { useDialog } from "../components/useDialog";

const STATUS_TONE: Record<Target["status"], string> = {
  active: "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
  private: "bg-amber-500/10 text-amber-800 dark:text-amber-300",
  not_found: "bg-red-500/10 text-[#9e0a0a] dark:text-red-400",
};

const STATUS_LABEL: Record<Target["status"], string> = {
  active: "Active",
  private: "Private",
  not_found: "Not found",
};

function StatusBadge(props: ICellRendererParams<Target>) {
  const s = props.value as Target["status"];
  return (
    <span
      className={cn(
        "rounded-full px-2.5 py-1 text-[11px] font-bold",
        STATUS_TONE[s]
      )}
    >
      {STATUS_LABEL[s]}
    </span>
  );
}

type TargetRow = {
  username: string;
  status: string;
  posts: number;
  followers: string;
  following: string;
  bio: string;
  avatar_url: string;
  monitor: string;
  last_check: string;
  last_activity: string;
};

function mediaSrc(url?: string | null): string {
  if (!url) return "";
  if (url.startsWith("http://") || url.startsWith("https://")) return url;
  if (import.meta.env.VITE_DEMO_MODE === "true") {
    // Static demo ships the media files in /public/media (same origin).
    return url.startsWith("/media/") ? url : `/media/${url}`;
  }
  if (url.startsWith("/media/")) {
    const base = (import.meta.env.VITE_API_URL as string | undefined) || "";
    return `${base}${url}`;
  }
  const base = (import.meta.env.VITE_API_URL as string | undefined) || "";
  return `${base}/media/${url}`;
}

const toTarget = (r: TargetRow): Target => ({
  username: r.username,
  status: (r.status as Target["status"]) ?? "active",
  posts: r.posts ?? 0,
  followers: r.followers ?? "—",
  following: r.following ?? "—",
  bio: r.bio ?? "",
  avatar: r.avatar_url || null,
  lastCheck: r.last_check ?? "",
  lastActivity: r.last_activity ?? "",
  monitor: r.monitor ?? "",
});

export function Watchlist() {
  const { theme } = useTheme();
  const { currentUser } = useAuth();
  const isSuper = currentUser?.role === "super_admin";
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Target[]>([]);
  const [loadError, setLoadError] = useState("");

  const refresh = async () => {
    try {
      const rows = await api<TargetRow[]>("/targets");
      setItems(rows.map(toTarget));
      setLoadError("");
    } catch (e) {
      setLoadError(e instanceof ApiError ? e.message : "Could not load watchlist.");
    }
  };

  useEffect(() => {
    refresh();
  }, []);
  const [name, setName] = useState("");
  const [confirm, setConfirm] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ old: string; value: string } | null>(null);
  const [editError, setEditError] = useState("");
  const [checked, setChecked] = useState(0);
  const [profile, setProfile] = useState<Target | null>(null);
  const [avatarError, setAvatarError] = useState<Record<string, boolean>>({});
  const profileDialog = useDialog(!!profile, () => setProfile(null), "Saved profile");
  const confirmDialog = useDialog(!!confirm, () => setConfirm(null), "Remove account");
  const editDialog = useDialog(!!editing, () => setEditing(null), "Rename username");
  const gridRef = useRef<AgGridReact<Target>>(null);
  const vw = useViewportWidth();
  const mobile = vw < 768;
  const [picked, setPicked] = useState<string[]>([]);
  const checkedCount = mobile ? picked.length : checked;

  const rows = useMemo(
    () => items.filter((t) => t.username.includes(q.trim().toLowerCase())),
    [items, q]
  );

  const cols = useMemo<ColDef<Target>[]>(
    () => [
      { field: "username", headerName: "Username", sortable: true, filter: true, flex: 1.4, minWidth: 150,
        cellRenderer: (p: ICellRendererParams<Target>) => (
          <div className="flex items-center gap-2.5">
            {p.data?.avatar ? (
              <img
                src={mediaSrc(p.data.avatar)}
                alt=""
                referrerPolicy="no-referrer"
                onError={(e) => { (e.target as HTMLElement).style.display = 'none'; }}
                className="h-6 w-6 shrink-0 rounded-full border border-border object-cover"
              />
            ) : (
              <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-bold text-foreground">
                {p.value?.slice(0, 1).toUpperCase()}
              </div>
            )}
            <button
              onClick={() => setProfile(p.data ?? null)}
              title="View profile"
              className="font-bold text-foreground hover:text-[#e60023] dark:hover:text-[#ff4d6d]"
            >
              {p.value}
            </button>
          </div>
        ) },
      { field: "status", headerName: "Status", sortable: true, filter: true, cellRenderer: StatusBadge, flex: 0.7, minWidth: 85 },
      { field: "posts", headerName: "Posts", sortable: true, filter: true, width: 90, hide: vw < 1200 },
      { field: "lastCheck", headerName: "Last check", sortable: true, width: 130, hide: vw < 1200 },
      { field: "lastActivity", headerName: "Last activity", sortable: true, filter: true, flex: 1.2, minWidth: 150, tooltipField: "lastActivity", hide: vw < 900 },
      { field: "monitor", headerName: "Monitor", sortable: true, filter: true, width: 110, hide: vw < 1200 },
      ...(isSuper
        ? [
            {
              headerName: "",
              width: vw < 700 ? 80 : 110,
              sortable: false,
              filter: false,
              cellRenderer: (p: ICellRendererParams<Target>) => (
                <div className="flex items-center gap-1">
                  <button
                    onClick={() =>
                      setEditing({ old: p.data!.username, value: p.data!.username })
                    }
                    title="Rename username"
                    className="rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <Pencil size={14} />
                  </button>
                  <button
                    onClick={() => setConfirm(p.data!.username)}
                    title="Remove from watchlist"
                    className="rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-[#e60023]"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ),
            } as ColDef<Target>,
          ]
        : []),
    ],
    [isSuper, vw]
  );

  const add = async () => {
    const v = name.trim().toLowerCase().replace(/\s+/g, "_");
    if (!v || items.some((t) => t.username === v)) return;
    try {
      await api("/targets", { method: "POST", body: { username: v } });
      setName("");
      await refresh();
    } catch (e) {
      setEditError(e instanceof ApiError ? e.message : "Could not add target.");
    }
  };

  const exportRows = () => {
    const pickedRows = mobile
      ? rows.filter((r) => picked.includes(r.username))
      : gridRef.current?.api.getSelectedRows() ?? [];
    const data = pickedRows.length > 0 ? pickedRows : rows;
    downloadExcel(
      "watchlist-report.xlsx",
      "Watchlist",
      ["Username", "Status", "Posts", "Last check", "Last activity", "Monitor"],
      data.map((r) => [r.username, r.status, r.posts, r.lastCheck, r.lastActivity, r.monitor])
    );
  };

  const saveEdit = async () => {
    if (!editing) return;
    const v = editing.value.trim().toLowerCase().replace(/\s+/g, "_");
    if (!v) {
      setEditError("Username cannot be empty.");
      return;
    }
    if (v !== editing.old && items.some((t) => t.username === v)) {
      setEditError("This username is already monitored.");
      return;
    }
    try {
      await api(`/targets/${encodeURIComponent(editing.old)}`, {
        method: "PATCH",
        body: { username: v },
      });
      setEditing(null);
      setEditError("");
      await refresh();
    } catch (e) {
      setEditError(e instanceof ApiError ? e.message : "Could not rename.");
    }
  };

  const remove = async (username: string) => {
    try {
      await api(`/targets/${encodeURIComponent(username)}`, { method: "DELETE" });
      setConfirm(null);
      await refresh();
    } catch (e) {
      setEditError(e instanceof ApiError ? e.message : "Could not remove.");
      setConfirm(null);
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <p className="text-[13px] font-semibold text-muted-foreground">
          Watchlist
        </p>
        <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
          {plural(items.length, "account")} monitored
        </h1>
        <p className="mt-1 text-[14px] text-muted-foreground">
          {isSuper
            ? "Click a column header to sort. Add a username to schedule it for the next cycle."
            : "View only. Only the super admin can change the watchlist."}
        </p>
        {loadError && (
          <p className="mt-1 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400">
            {loadError}
          </p>
        )}
        {/* Add / remove errors used to be written into the rename dialog's
            state and then never shown. They belong right here, where the
            action was taken. */}
        {editError && !editing && (
          <p
            role="alert"
            className="mt-2 rounded-2xl border border-[#e60023]/30 bg-[#e60023]/5 px-4 py-2 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400"
          >
            {editError}
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex h-12 items-center gap-2 rounded-full border border-border bg-card px-4">
          <Search size={15} className="text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search username"
            className="w-44 bg-transparent text-[16px] outline-none placeholder:text-muted-foreground"
          />
        </div>
        {isSuper && (
          <div className="flex h-12 items-center gap-2 rounded-full border border-border bg-card px-4">
            <Plus size={15} className="text-muted-foreground" />
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && add()}
              placeholder="Add username and press Enter"
              className="w-56 bg-transparent text-[16px] outline-none placeholder:text-muted-foreground"
            />
          </div>
        )}
        <button
          onClick={exportRows}
          className="flex h-12 items-center gap-1.5 rounded-full bg-[#e60023] px-5 text-[14px] font-bold text-white hover:bg-[#cc001f]"
        >
          <Download size={15} /> Download Excel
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
                onChange={(e) =>
                  setPicked(e.target.checked ? rows.map((r) => r.username) : [])
                }
              />
              Select all ({rows.length})
            </label>
            {rows.map((t) => (
              <div
                key={t.username}
                className="flex items-start gap-3 rounded-2xl border border-border bg-card p-4"
              >
                <input
                  type="checkbox"
                  className="mt-1 h-4 w-4 shrink-0 accent-[#e60023]"
                  checked={picked.includes(t.username)}
                  onChange={(e) =>
                    setPicked((p) =>
                      e.target.checked
                        ? [...p, t.username]
                        : p.filter((x) => x !== t.username)
                    )
                  }
                />
                {t.avatar ? (
                  <img
                    src={mediaSrc(t.avatar)}
                    alt=""
                    referrerPolicy="no-referrer"
                    onError={(e) => {
                      (e.target as HTMLElement).style.display = "none";
                    }}
                    className="h-10 w-10 shrink-0 rounded-full border border-border object-cover"
                  />
                ) : (
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-muted text-[13px] font-bold">
                    {t.username.slice(0, 1).toUpperCase()}
                  </div>
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      onClick={() => setProfile(t)}
                      className="max-w-full truncate text-[15px] font-bold text-foreground hover:text-[#e60023] dark:hover:text-[#ff4d6d]"
                    >
                      {t.username}
                    </button>
                    <span
                      className={cn(
                        "rounded-full px-2.5 py-1 text-[11px] font-bold",
                        STATUS_TONE[t.status]
                      )}
                    >
                      {STATUS_LABEL[t.status]}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    {t.posts} posts · last check {t.lastCheck || "—"}
                  </p>
                  <p className="truncate text-[11px] text-muted-foreground">
                    {t.lastActivity || "No activity yet"}
                  </p>
                  {t.monitor && (
                    <p className="text-[11px] text-muted-foreground">
                      Monitor: {t.monitor}
                    </p>
                  )}
                </div>
                {isSuper && (
                  <div className="flex shrink-0 flex-col gap-1">
                    <button
                      onClick={() =>
                        setEditing({ old: t.username, value: t.username })
                      }
                      title="Rename username"
                      className="rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <Pencil size={14} />
                    </button>
                    <button
                      onClick={() => setConfirm(t.username)}
                      title="Remove from watchlist"
                      className="rounded-full p-2 text-muted-foreground hover:bg-muted hover:text-[#e60023]"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
        <div className="rounded-2xl border border-border bg-card">
          <AgGridReact<Target>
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
          {q
            ? "No account matches that search."
            : "No accounts yet. Add a username to start monitoring it."}
        </p>
      )}

      {profile && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/50" onClick={() => setProfile(null)}>
          <div
            {...profileDialog}
            className="h-full w-full max-w-md overflow-y-auto bg-background p-6 text-foreground shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <p className="text-[13px] font-semibold text-muted-foreground">
                Instagram profile
              </p>
              <button
                onClick={() => setProfile(null)}
                title="Close"
                className="rounded-full border border-border p-2 text-muted-foreground hover:text-foreground"
              >
                <X size={15} />
              </button>
            </div>

            <div className="mt-4 flex items-center gap-4">
              {profile.avatar && !avatarError[profile.username] ? (
                <img
                  src={mediaSrc(profile.avatar)}
                  alt={`${profile.username} profile photo`}
                  referrerPolicy="no-referrer"
                  onError={() =>
                    setAvatarError((prev) => ({ ...prev, [profile.username]: true }))
                  }
                  className="h-20 w-20 shrink-0 rounded-full border border-border object-cover"
                />
              ) : (
                <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-full bg-muted text-[28px] font-bold text-foreground">
                  {profile.username.slice(0, 1).toUpperCase()}
                </div>
              )}
              <div className="min-w-0">
                <h2 className="truncate text-[22px] font-bold tracking-tight">
                  {profile.username}
                </h2>
                <span
                  className={cn(
                    "mt-1 inline-block rounded-full px-2.5 py-1 text-[11px] font-bold",
                    STATUS_TONE[profile.status]
                  )}
                >
                  {STATUS_LABEL[profile.status]}
                </span>
              </div>
            </div>
            <p className="mt-3 text-[14px] text-muted-foreground">{profile.bio}</p>
            {!profile.avatar && (
              <p className="mt-1 text-[12px] text-muted-foreground">
                Real profile photo loads here once the scraper saves media.
              </p>
            )}

            <div className="mt-5 grid grid-cols-3 gap-2 text-center">
              {[
                [String(profile.posts), "Posts"],
                [profile.followers, "Followers"],
                [profile.following, "Following"],
              ].map(([v, l]) => (
                <div key={l} className="rounded-2xl border border-border bg-card px-2 py-4">
                  <p className="text-[20px] font-bold tracking-tight tabular-nums">{v}</p>
                  <p className="mt-1 text-[12px] text-muted-foreground">{l}</p>
                </div>
              ))}
            </div>

            <div className="mt-4 rounded-2xl border border-border bg-card p-4 text-[13px]">
              <div className="flex justify-between py-1">
                <span className="text-muted-foreground">Last check</span>
                <span className="font-semibold">{profile.lastCheck}</span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-muted-foreground">Last activity</span>
                <span className="font-semibold">{profile.lastActivity}</span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-muted-foreground">Monitor</span>
                <span className="font-semibold">{profile.monitor}</span>
              </div>
            </div>

            <a
              href={`https://www.instagram.com/${profile.username}/`}
              target="_blank"
              rel="noreferrer"
              className="mt-5 flex h-12 items-center justify-center gap-2 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
            >
              Open on Instagram
            </a>
          </div>
        </div>
      )}

      {confirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...confirmDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">
              Remove this account?
            </h2>
            <p className="mt-2 text-[14px] leading-relaxed text-muted-foreground">
              {confirm} will stop being checked. Its saved history stays
              available. Are you sure?
            </p>
            <div className="mt-5 flex gap-2">
              <button
                onClick={() => setConfirm(null)}
                className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold"
              >
                Keep it
              </button>
              <button
                onClick={() => remove(confirm)}
                className="h-12 flex-1 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
              >
                Yes, remove
              </button>
            </div>
          </div>
        </div>
      )}

      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...editDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">
              Rename username
            </h2>
            <p className="mt-2 text-[14px] leading-relaxed text-muted-foreground">
              Use this when the account changed its handle. Monitoring and
              history move to the new name.
            </p>
            <input
              value={editing.value}
              onChange={(e) => {
                setEditing({ ...editing, value: e.target.value });
                setEditError("");
              }}
              onKeyDown={(e) => e.key === "Enter" && saveEdit()}
              className="mt-4 h-12 w-full rounded-2xl border border-border bg-background px-4 text-[16px] outline-none placeholder:text-muted-foreground"
              placeholder="New username"
              autoFocus
            />
            {editError && (
              <p className="mt-2 text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">
                {editError}
              </p>
            )}
            <div className="mt-5 flex gap-2">
              <button
                onClick={() => {
                  setEditing(null);
                  setEditError("");
                }}
                className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold"
              >
                Cancel
              </button>
              <button
                onClick={saveEdit}
                className="h-12 flex-1 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
              >
                Save name
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
