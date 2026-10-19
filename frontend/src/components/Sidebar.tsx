import { useEffect, useRef, useState } from "react";
import {
  Bell,
  CalendarDays,
  ChevronsLeft,
  ChevronsRight,
  History,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Moon,
  RotateCw,
  Search,
  Settings,
  Sun,
  UserRound,
  Users,
  type LucideIcon,
} from "lucide-react";
import { NavLink, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { cn } from "../lib/utils";
import { useTheme } from "../theme";

type Item = {
  to: string;
  label: string;
  icon: LucideIcon;
  badge?: string;
  roles?: string[];
};

const MONITORING: Item[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/activity", label: "Activity", icon: CalendarDays },
  { to: "/watchlist", label: "Watchlist", icon: ListChecks },
  { to: "/sessions", label: "Sessions", icon: Users },
  { to: "/history", label: "History", icon: History },
  { to: "/cycle", label: "Cycle", icon: RotateCw },
];

const SYSTEM: Item[] = [
  { to: "/team", label: "Team", icon: UserRound, roles: ["super_admin"] },
  { to: "/settings", label: "Settings", icon: Settings, roles: ["super_admin"] },
];


type RowProps = {
  item: Item;
  collapsed: boolean;
  isMobile: boolean;
  onNavigate?: () => void;
};

function MenuRow({ item, collapsed, isMobile, onNavigate }: RowProps) {
  const iconOnly = collapsed && !isMobile;
  return (
    <NavLink
      to={item.to}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] transition-all",
          isActive
            ? "bg-[#E60023]/10 font-bold text-[#FF4D67]"
            : "text-muted-foreground hover:bg-muted hover:text-foreground",
          iconOnly && "justify-center px-2"
        )
      }
    >
      <item.icon size={16} strokeWidth={2.1} className="shrink-0" />
      {!iconOnly && <span className="flex-1 truncate">{item.label}</span>}
      {iconOnly && (
        <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
          {item.label}
        </span>
      )}
    </NavLink>
  );
}

export function Sidebar({
  collapsed,
  onToggle,
  mobileOpen,
  onCloseMobile,
}: {
  collapsed: boolean;
  onToggle: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}) {
  const { theme, toggle } = useTheme();
  const { logout, currentUser } = useAuth();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

  // The "/" key on the search box is only honest if it actually works.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      const typing =
        !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
      if (typing || !searchRef.current) return;
      e.preventDefault();
      searchRef.current.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const q = query.trim().toLowerCase();
  const role = currentUser?.role ?? "super_admin";
  const visible = (i: Item) =>
    i.label.toLowerCase().includes(q) && (!i.roles || i.roles.includes(role));
  const monitoring = MONITORING.filter(visible);
  const system = SYSTEM.filter(visible);

  const panel = (isMobile: boolean) => {
    const iconOnly = collapsed && !isMobile;
    return (
      <div
        className={cn(
          "flex h-full flex-col border-r border-border bg-card text-card-foreground",
          iconOnly ? "w-[72px]" : "w-[272px]"
        )}
      >
        <div
          className={cn(
            "flex gap-3 px-4 pb-1 pt-5",
            iconOnly ? "flex-col items-center px-0" : "items-center"
          )}
        >
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-[#e60023] text-white">
            <Bell size={17} strokeWidth={2.2} />
          </div>
          {!iconOnly && (
            <div className="min-w-0 flex-1 leading-tight">
              <p className="truncate text-[15px] font-bold tracking-tight">
                Insta CRM
              </p>
              <p className="truncate text-[11px] text-muted-foreground">
                Private monitoring console
              </p>
            </div>
          )}
          {!isMobile && (
            <button
              onClick={onToggle}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="group relative rounded-lg border border-border p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              {collapsed ? <ChevronsRight size={14} /> : <ChevronsLeft size={14} />}
              <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                {collapsed ? "Expand" : "Collapse"}
              </span>
            </button>
          )}
        </div>

        {!iconOnly && (
          <div className="px-4 py-3">
            <div className="flex items-center gap-2 rounded-full border border-transparent bg-background px-4 py-3 transition-colors focus-within:border-foreground/30 focus-within:bg-card">
              <Search size={14} className="shrink-0 text-muted-foreground" />
              <input
                ref={searchRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search menu"
                className="w-full bg-transparent text-[13px] outline-none placeholder:text-muted-foreground"
              />
              <kbd className="rounded border border-border bg-muted px-1.5 text-[10px] text-muted-foreground">
                /
              </kbd>
            </div>
          </div>
        )}

        <nav
          className={cn(
            "flex-1 space-y-4 px-3 py-2",
            iconOnly
              ? "overflow-visible"
              : "overflow-y-auto overflow-x-hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          )}
        >
          {monitoring.length > 0 && (
            <div className="rounded-2xl border border-border p-2">
              {!iconOnly && (
                <div className="flex items-center justify-between px-2 pb-1.5 pt-1">
                  <p className="text-[12px] font-semibold text-muted-foreground">
                    Monitoring
                  </p>
                  <span className="rounded-full bg-muted px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
                    {monitoring.length}
                  </span>
                </div>
              )}
              <div className="space-y-0.5">
                {monitoring.map((item) => (
                  <MenuRow
                    key={item.to}
                    item={item}
                    collapsed={collapsed}
                    isMobile={isMobile}
                    onNavigate={isMobile ? onCloseMobile : undefined}
                  />
                ))}
              </div>
            </div>
          )}
          {system.length > 0 && (
            <div className="rounded-2xl border border-border p-2">
              {!iconOnly && (
                <div className="flex items-center justify-between px-2 pb-1.5 pt-1">
                  <p className="text-[12px] font-semibold text-muted-foreground">
                    System
                  </p>
                  <span className="rounded-full bg-muted px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
                    {system.length}
                  </span>
                </div>
              )}
              <div className="space-y-0.5">
                {system.map((item) => (
                  <MenuRow
                    key={item.to}
                    item={item}
                    collapsed={collapsed}
                    isMobile={isMobile}
                    onNavigate={isMobile ? onCloseMobile : undefined}
                  />
                ))}
              </div>
            </div>
          )}
          {monitoring.length === 0 && system.length === 0 && (
            <p className="px-3 py-4 text-center text-xs text-muted-foreground">
              No menu items found.
            </p>
          )}
        </nav>

        <div className="p-3">
          {!iconOnly ? (
            <div className="rounded-2xl border border-border bg-background p-3">
              <div className="flex items-center gap-2.5">
                <div className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-foreground text-xs font-bold text-background">
                  {(currentUser?.username ?? "A").slice(0, 1).toUpperCase()}
                  <span className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full bg-emerald-500 ring-2 ring-[hsl(var(--background))]" aria-hidden="true" />
                </div>
                <div className="min-w-0 flex-1 leading-tight">
                  <p className="truncate text-[13px] font-bold">
                    {currentUser?.username ?? "Admin"}
                  </p>
                  <p className="truncate font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
                    {(currentUser?.role ?? "super_admin").replace("_", " ")}
                  </p>
                </div>
                <button
                  onClick={toggle}
                  aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
                  className="group relative flex h-9 w-9 flex-none items-center justify-center rounded-xl border border-border bg-card text-muted-foreground transition-colors hover:text-foreground"
                >
                  {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
                  <span className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 -translate-x-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                    {theme === "dark" ? "Light mode" : "Dark mode"}
                  </span>
                </button>
                <button
                  onClick={() => {
                    logout();
                    navigate("/login");
                  }}
                  aria-label="Logout"
                  className="group relative flex h-9 w-9 flex-none items-center justify-center rounded-xl border border-border bg-card text-muted-foreground transition-colors hover:border-red-500 hover:text-red-500"
                >
                  <LogOut size={14} />
                  <span className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 -translate-x-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                    Logout
                  </span>
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5 overflow-visible">
              <div
                className="group relative flex h-10 w-10 items-center justify-center rounded-full bg-foreground text-xs font-bold text-background"
              >
                {(currentUser?.username ?? "A").slice(0, 1).toUpperCase()}
                <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                  {currentUser?.username ?? "Admin"}
                </span>
              </div>
              <button
                onClick={toggle}
                aria-label={theme === "dark" ? "Light mode" : "Dark mode"}
                className="group relative rounded-xl p-2.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
                <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                  {theme === "dark" ? "Light mode" : "Dark mode"}
                </span>
              </button>
              <button
                onClick={() => {
                  logout();
                  navigate("/login");
                }}
                aria-label="Log out"
                className="group relative rounded-xl p-2.5 text-muted-foreground hover:bg-muted hover:text-red-500"
              >
                <LogOut size={15} />
                <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-border bg-card px-3 py-1.5 font-mono text-[11px] tracking-[0.06em] text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
                  Logout
                </span>
              </button>
            </div>
          )}
        </div>
      </div>
    );
  };

  return (
    <>
      <aside className="hidden h-screen shrink-0 md:sticky md:top-0 md:block">{panel(false)}</aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <div
            className="absolute inset-0 bg-black/50"
            onClick={onCloseMobile}
          />
          <aside className="absolute left-0 top-0 h-full">{panel(true)}</aside>
        </div>
      )}
    </>
  );
}
