/** Typed fetch wrapper for the FastAPI backend. JWT from localStorage.
 *
 * Demo mode (VITE_DEMO_MODE=true): reads from /demo_data/*.json instead of
 * calling the backend. Useful for resume/demo when the PC is off — no
 * backend, no scraping, just static data.
 */

const BASE = import.meta.env.VITE_API_URL ?? "";
export const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === "true";

export class ApiError extends Error {
  status: number;
  retryAfter?: number;
  code?: string;
  constructor(status: number, message: string, retryAfter?: number, code?: string) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
    this.code = code;
  }
}

type Opts = {
  method?: string;
  body?: unknown;
  params?: Record<string, string | number>;
};

// Cache for demo JSON files.
const demoCache = new Map<string, any>();

async function demoGet(path: string): Promise<any> {
  if (demoCache.has(path)) return demoCache.get(path);
  const file = path.replace(/^\//, "").replace(/\/$/, "") || "index";
  const url = `/demo_data/${file}.json`;
  try {
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new ApiError(404, `Demo data not found: ${path}`);
    const data = await res.json();
    demoCache.set(path, data);
    return data;
  } catch {
    throw new ApiError(404, `Demo data not found: ${path}`);
  }
}

/** Map API paths to demo JSON filenames (array endpoints). */
const DEMO_MAP: Record<string, string> = {
  "/users": "users",
  "/targets": "targets",
  "/monitor_targets": "monitor_targets",
};

export async function api<T>(path: string, opts: Opts = {}): Promise<T> {
  // ── Demo mode: static JSON, no backend ──────────────────────────────
  if (DEMO_MODE && opts.method !== "POST" && opts.method !== "PATCH" && opts.method !== "DELETE") {
    const key = path.split("?")[0];
    // Direct mapping
    if (DEMO_MAP[key]) {
      const all = await demoGet(DEMO_MAP[key]);
      // Support ?account=/type= filtering — only for fields the rows actually have
      if (opts.params && Array.isArray(all) && all.length) {
        for (const [k, v] of Object.entries(opts.params)) {
          if (v === "" || v === undefined || v === "All") continue;
          if (!(k in all[0])) continue; // ignore query-only params like date_from/limit
          const filtered = all.filter((r: any) => String(r[k] ?? "").toLowerCase() === String(v).toLowerCase());
          return filtered as T;
        }
      }
      return all as T;
    }
    // /activity + /data/activity → detections with camelCase fields for the Activity page.
    // Newest first, manual scrapes hidden. The page's filters (type, search,
    // date range, limit) are applied here too — otherwise every chip looked
    // broken in the demo: clicking "Deleted" still showed all rows.
    if (key === "/activity" || key === "/data/activity") {
      const rows = (await demoGet("detections")) as any[];
      const p = opts.params ?? {};
      const acc = String(p.account ?? "").toLowerCase();
      const typ = String(p.type ?? "All");
      const from = String(p.date_from ?? "2020-01-01");
      const to = String(p.date_to ?? "2999-12-31");
      const limit = Number(p.limit ?? 500) || 500;
      return rows
        .filter((r) => r.type !== "Manual scrape")
        .filter((r) => !acc || String(r.account ?? "").toLowerCase().includes(acc))
        .filter((r) => typ === "All" || (typ === "Profile update" ? (r.type === "Profile update" || r.type === "Profile change") : r.type === typ))
        .filter((r) => String(r.date ?? "") >= from && String(r.date ?? "") <= to)
        .sort((a, b) => String(b.detected_at ?? "").localeCompare(String(a.detected_at ?? "")))
        .slice(0, limit)
        .map((r) => ({ ...r, oldText: r.old_text, newText: r.new_text })) as T;
    }
    // /sessions → monitors enriched with their assigned target usernames
    if (key === "/sessions") {
      const [monitors, mt, targets] = await Promise.all([
        demoGet("monitors"),
        demoGet("monitor_targets"),
        demoGet("targets"),
      ]);
      const nameById = new Map(targets.map((t: any) => [t.id, t.username]));
      // Scraping is paused in the demo snapshot — report sessions honestly as Paused,
      // not "Live", so no fake activity is implied.
      return monitors.map((m: any) => ({
        ...m,
        status: m.status === "Live" ? "Paused" : m.status,
        targets: mt
          .filter((rel: any) => rel.monitor_id === m.id)
          .map((rel: any) => nameById.get(rel.target_id) ?? "")
          .filter(Boolean),
      })) as T;
    }
    // /logs → the demo snapshot stores created_at; the page reads `time`, so
    // the column used to render blank. Tone filter and limit apply too.
    if (key === "/logs") {
      const rows = (await demoGet("logs")) as any[];
      const tone = String(opts.params?.tone ?? "All");
      const limit = Number(opts.params?.limit ?? 200) || 200;
      return rows
        .filter((r) => tone === "All" || r.tone === tone)
        .slice(-limit)
        .reverse()
        .map((r) => ({
          id: r.id,
          tone: r.tone,
          message: r.message,
          time: r.time ?? r.created_at,
        })) as T;
    }
    // /auth/me → first user
    if (key === "/auth/me") {
      const users = await demoGet("users");
      return users[0] as T;
    }
    // /dashboard → proper DashOut from targets + monitors + detections
    if (key === "/dashboard") {
      const [targets, monitors, detections] = await Promise.all([
        demoGet("targets"),
        demoGet("monitors"),
        demoGet("detections"),
      ]);
      return {
        targets: Array.isArray(targets) ? targets.length : 0,
        // The demo snapshot was taken while scraping was stopped, so nothing
        // is live — reporting "2 / 2" next to a Paused pill was a lie.
        paused: true,
        sessions: {
          total: Array.isArray(monitors) ? monitors.length : 0,
          live: 0,
        },
        latest: (Array.isArray(detections) ? detections : [])
          .filter((d: any) => d.type !== "Manual scrape")
          .sort((a: any, b: any) =>
            String(a.detected_at ?? "").localeCompare(String(b.detected_at ?? ""))
          )
          .slice(-6)
          .reverse()
          .map((d: any) => ({
            account: d.account ?? "",
            type: d.type ?? "",
            detail: d.detail ?? "",
            detected: d.detected ?? d.detected_at ?? "",
          })
        ),
      } as T;
    }
    // /schedule/status → static
    if (key === "/schedule/status") {
      return {
        running: false,
        paused: true,
        cycle_active: false,
        mode: "random",
        interval_min: 60,
        next_run_in_sec: 0,
        last_cycle: "",
        last_result: "",
        cycle: { total: 0, done: [], plan: [], reason: "" },
      } as T;
    }
    // /history?account=X&type=date range → account timeline for the History page
    if (key === "/history") {
      const rows = (await demoGet("detections")) as any[];
      const acc = opts.params?.account;
      const typ = opts.params?.type;
      const dateFrom = opts.params?.date_from || "2020-01-01";
      const dateTo = opts.params?.date_to || "2999-12-31";
      let out = rows.filter(
        (r) =>
          (!acc || r.account === acc) &&
          (!typ || typ === "All" || r.type === typ) &&
          String(r.date ?? "") >= String(dateFrom) &&
          String(r.date ?? "") <= String(dateTo) &&
          r.type !== "Manual scrape"
      );
      out = out.sort((a, b) =>
        String(a.detected_at ?? "").localeCompare(String(b.detected_at ?? ""))
      );
      return out.map((r) => ({
        ...r,
        oldText: r.old_text,
        newText: r.new_text,
      })) as T;
    }
    // /monitor_targets?monitor=X
    if (key.startsWith("/monitor_targets")) {
      const all = await demoGet("monitor_targets");
      const m = opts.params?.monitor;
      if (m) {
        const filtered = all.filter((r: any) => r.monitor === m);
        return filtered as T;
      }
      return all as T;
    }
    // Unknown GET in demo mode → empty array
    return [] as T;
  }

  // ── Write ops in demo mode → just succeed ───────────────────────────
  if (DEMO_MODE) {
    return { ok: true } as T;
  }

  // ── Real backend ────────────────────────────────────────────────────
  const token = localStorage.getItem("crm-token");
  // Docker serves the API same-origin under /api, so BASE may be relative.
  const url = new URL(BASE + path, window.location.origin);
  if (opts.params) {
    for (const [k, v] of Object.entries(opts.params)) {
      if (v !== "" && v !== undefined) url.searchParams.set(k, String(v));
    }
  }
  const res = await fetch(url, {
    method: opts.method ?? "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  // Session expired mid-use: drop credentials and bounce to login.
  // Never redirect for the login call itself (wrong password is not expiry).
  if (res.status === 401 && path !== "/auth/login") {
    localStorage.removeItem("crm-token");
    localStorage.removeItem("crm-user");
    if (window.location.pathname !== "/login") window.location.href = "/login";
    throw new ApiError(401, "Session expired. Sign in again.");
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") {
        msg = data.detail;
      } else if (Array.isArray(data?.detail)) {
        // Pydantic validation errors: show the policy message, not a bare 422.
        msg = data.detail
          .map((d: any) => String(d?.msg ?? "").replace(/^Value error,\s*/i, ""))
          .filter(Boolean)
          .join(" ");
      }
    } catch {
      /* keep default */
    }
    const retryAfter = Number(res.headers.get("Retry-After")) || undefined;
    const code = res.headers.get("X-Security-Key-Required")
      ? "security_key_required"
      : undefined;
    throw new ApiError(res.status, msg, retryAfter, code);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Demo-only login helper (not part of the real api). */
export async function demoLogin(username: string, password: string): Promise<{ token: string; user: any }> {
  if (!DEMO_MODE) throw new Error("demoLogin only works in demo mode");
  // Demo credentials: the exported users.json holds bcrypt hashes, which the
  // browser cannot verify — the demo account is fixed instead. It is a demo
  // account for a public static page, so it is deliberately NOT the real app
  // password: whatever stands here is readable by anyone who opens the bundle.
  if (username === "harsh" && password === "demo") {
    return { token: "demo-token", user: { username: "harsh", role: "super_admin" } };
  }
  throw new ApiError(401, "Invalid credentials (demo: harsh / demo)");
}
