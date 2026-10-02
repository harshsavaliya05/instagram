/** Typed fetch wrapper for the FastAPI backend. JWT from localStorage. */

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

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

export async function api<T>(path: string, opts: Opts = {}): Promise<T> {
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
