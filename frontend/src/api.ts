/** Typed fetch wrapper for the FastAPI backend. JWT from localStorage.
 *
 * Demo mode (VITE_DEMO_MODE=true): reads from /demo_data/*.json instead of
 * calling the backend. Useful for resume/demo when the PC is off — no
 * backend, no scraping, just static data.
 */

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === "true";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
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
  "/sessions": "monitors",
  "/monitor_targets": "monitor_targets",
  "/following_links": "following_links",
  "/media_items": "media_items",
  "/logs": "logs",
  "/data/activity": "detections",
};

export async function api<T>(path: string, opts: Opts = {}): Promise<T> {
  // ── Demo mode: static JSON, no backend ──────────────────────────────
  if (DEMO_MODE && opts.method !== "POST" && opts.method !== "PATCH" && opts.method !== "DELETE") {
    const key = path.split("?")[0];
    // Direct mapping
    if (DEMO_MAP[key]) {
      const all = await demoGet(DEMO_MAP[key]);
      // Support ?monitor= or ?username= filtering
      if (opts.params) {
        for (const [k, v] of Object.entries(opts.params)) {
          if (v !== "" && v !== undefined) {
            const filtered = all.filter((r: any) => String(r[k] ?? "").toLowerCase() === String(v).toLowerCase());
            return filtered as T;
          }
        }
      }
      return all as T;
    }
    // /auth/me → first user
    if (key === "/auth/me") {
      const users = await demoGet("users");
      return users[0] as T;
    }
    // /schedule/status → static
    if (key === "/schedule/status") {
      return {
        running: false,
        paused: true,
        cycle_active: false,
        cycle: { total: 0 },
        next_run_in_sec: 0,
      } as T;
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
  const url = new URL(BASE + path);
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
      if (typeof data?.detail === "string") msg = data.detail;
    } catch {
      /* keep default */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Demo-only login helper (not part of the real api). */
export async function demoLogin(username: string, password: string): Promise<{ token: string; user: any }> {
  if (!DEMO_MODE) throw new Error("demoLogin only works in demo mode");
  // Demo credentials: the exported users.json holds bcrypt hashes, which the
  // browser cannot verify — the demo account is fixed instead.
  if (username === "harsh" && password === "REMOVED-SECRET") {
    return { token: "demo-token", user: { username: "harsh", role: "super_admin" } };
  }
  throw new ApiError(401, "Invalid credentials (demo: harsh / REMOVED-SECRET)");
}
