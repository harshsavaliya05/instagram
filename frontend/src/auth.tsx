import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError, demoLogin } from "./api";
import { passwordProblem } from "./lib/password";

export type Role = "super_admin" | "manager" | "employee";

export type CrmUser = {
  username: string;
  role: Role;
  active: boolean;
};

export type NewMember = {
  username: string;
  password: string;
  role: Role;
};

export type LoginResult =
  | { ok: true }
  | {
      ok: false;
      message: string;
      retryAfter?: number;
      securityKeyRequired?: boolean;
    };

type AuthState = {
  token: string | null;
  currentUser: CrmUser | null;
  users: CrmUser[];
  loading: boolean;
  /** False only when a dev HMR update duplicated the context module. */
  ready: boolean;
  login: (username: string, password: string, securityKey?: string) => Promise<LoginResult>;
  logout: () => void;
  refreshUsers: () => Promise<void>;
  addUser: (u: NewMember) => Promise<string | null>;
  toggleActive: (username: string, active: boolean) => Promise<string | null>;
  resetPassword: (username: string, password: string) => Promise<string | null>;
  removeUser: (username: string) => Promise<string | null>;
};

const AuthContext = createContext<AuthState>({
  token: null,
  currentUser: null,
  users: [],
  loading: true,
  ready: false,
  login: async () => ({ ok: false, message: "Login is not ready. Reload the page." }),
  logout: () => {},
  refreshUsers: async () => {},
  addUser: async () => "Unavailable",
  toggleActive: async () => "Unavailable",
  resetPassword: async () => "Unavailable",
  removeUser: async () => "Unavailable",
});

const err = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong.");

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("crm-token"));
  const [currentUser, setCurrentUser] = useState<CrmUser | null>(null);
  const [users, setUsers] = useState<CrmUser[]>([]);
  const [loading, setLoading] = useState(true);

  const logout = useCallback(() => {
    localStorage.removeItem("crm-token");
    localStorage.removeItem("crm-user");
    setToken(null);
    setCurrentUser(null);
    setUsers([]);
  }, []);

  const loadMe = useCallback(async (): Promise<CrmUser | null> => {
    try {
      const me = await api<CrmUser>("/auth/me");
      setCurrentUser(me);
      return me;
    } catch (e) {
      // Backend down for a few seconds (restart/deploy) is NOT a logout:
      // keep the saved token so the user stays signed in. Only a real
      // 401 means the session actually expired.
      if (e instanceof ApiError && e.status === 401) {
        logout();
      }
      return null;
    }
  }, [logout]);

  const currentUserRef = useRef<CrmUser | null>(null);
  useEffect(() => {
    currentUserRef.current = currentUser;
  }, [currentUser]);

  // Stable identity on purpose: if this changed whenever currentUser changed,
  // the boot effect below (which depends on it) would restart forever —
  // /team sat on "Loading your session…" with dozens of /auth/me calls.
  const refreshUsers = useCallback(async () => {
    try {
      const list = await api<CrmUser[]>("/users");
      setUsers(list);
    } catch {
      // Non-super roles cannot list users: show self only.
      setUsers((prev) => {
        const me = currentUserRef.current;
        if (me) return [me];
        return prev.slice(0, 1);
      });
    }
  }, []);

  // Restore session on boot. If the backend is briefly unreachable
  // (restart/deploy), keep the token and retry instead of logging out.
  useEffect(() => {
    if (!token) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    let tries = 0;
    const boot = async () => {
      const me = await loadMe();
      if (cancelled) return;
      if (me) {
        if (me.role === "super_admin") refreshUsers();
        setLoading(false);
      } else if (localStorage.getItem("crm-token")) {
        tries += 1;
        if (tries <= 6) {
          setTimeout(() => {
            if (!cancelled) void boot();
          }, 5000);
        } else {
          setLoading(false);
        }
      } else {
        setLoading(false);
      }
    };
    void boot();
    return () => {
      cancelled = true;
    };
  }, [token, loadMe, refreshUsers]);

  const login = async (
    username: string,
    password: string,
    securityKey?: string,
  ): Promise<LoginResult> => {
    try {
      if (import.meta.env.VITE_DEMO_MODE === "true") {
        const out = await demoLogin(username, password);
        localStorage.setItem("crm-token", out.token);
        localStorage.setItem("crm-user", out.user.username);
        setToken(out.token);
        setCurrentUser({ username: out.user.username, role: out.user.role, active: true });
        await refreshUsers();
        return { ok: true };
      }
      const out = await api<{ access_token: string; username: string; role: Role }>(
        "/auth/login",
        {
          method: "POST",
          body: {
            username: username.trim(),
            password,
            ...(securityKey ? { security_key: securityKey } : {}),
          },
        }
      );
      localStorage.setItem("crm-token", out.access_token);
      localStorage.setItem("crm-user", out.username);
      setToken(out.access_token);
      const me = await loadMe();
      if (me?.role === "super_admin") await refreshUsers();
      return { ok: true };
    } catch (e) {
      if (e instanceof ApiError) {
        if (e.status === 429) {
          return {
            ok: false,
            message: e.message,
            retryAfter: e.retryAfter ?? 60,
          };
        }
        if (e.status === 401) {
          return {
            ok: false,
            message: e.message,
            securityKeyRequired: e.code === "security_key_required",
          };
        }
      }
      return { ok: false, message: "Server unreachable. Please try again." };
    }
  };

  const needSuper = currentUser?.role === "super_admin";

  const addUser = async (u: NewMember): Promise<string | null> => {
    if (!needSuper) return "Not allowed for this role.";
    const name = u.username.trim().toLowerCase();
    if (!name || !u.password) return "Username and password are required.";
    const problem = passwordProblem(u.password);
    if (problem) return problem;
    try {
      await api("/users", { method: "POST", body: { username: name, password: u.password, role: u.role } });
      await refreshUsers();
      return null;
    } catch (e) {
      return err(e);
    }
  };

  const toggleActive = async (username: string, active: boolean): Promise<string | null> => {
    if (!needSuper) return "Not allowed for this role.";
    try {
      await api(`/users/${encodeURIComponent(username)}/active`, {
        method: "PATCH",
        params: { active: active ? 1 : 0 },
      });
      await refreshUsers();
      return null;
    } catch (e) {
      return err(e);
    }
  };

  const resetPassword = async (username: string, password: string): Promise<string | null> => {
    if (!needSuper) return "Not allowed for this role.";
    if (!password) return "Password is required.";
    const problem = passwordProblem(password);
    if (problem) return problem;
    try {
      await api(`/users/${encodeURIComponent(username)}/password`, {
        method: "PATCH",
        body: { password },
      });
      return null;
    } catch (e) {
      return err(e);
    }
  };

  const removeUser = async (username: string): Promise<string | null> => {
    if (!needSuper) return "Not allowed for this role.";
    try {
      await api(`/users/${encodeURIComponent(username)}`, { method: "DELETE" });
      await refreshUsers();
      return null;
    } catch (e) {
      return err(e);
    }
  };

  return (
    <AuthContext.Provider
      value={{ token, currentUser, users, loading, ready: true, login, logout, refreshUsers, addUser, toggleActive, resetPassword, removeUser }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
