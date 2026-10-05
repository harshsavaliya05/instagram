import { useState } from "react";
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
];

const SYSTEM: Item[] = [
  { to: "/team", label: "Team", icon: UserRound, roles: ["super_admin"] },
  { to: "/settings", label: "Settings", icon: Settings, roles: ["super_admin"] },
];

function Row({
  item,
  collapsed,
  isMobile,
  onNavigate,
}: {
  item: Item;
  collapsed: boolean;
  isMobile: boolean;
  onNavigate?: () => void;
}) {
  const iconOnly = collapsed && !isMobile;
  return (
    <NavLink
      to={item.to}
      onClick={onNavigate}
      title={iconOnly ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          "group relative flex items-center gap-3 rounded-xl px-3 py-[9px] text-[13px] transition-all",
          isActive
            ? "bg-foreground font-bold text-background"
            : "text-muted-foreground hover:bg-muted hover:text-foreground",
          iconOnly && "justify-center px-2 before:hidden"
        )
      }
    >
      <item.icon size={16} strokeWidth={2.1} className="shrink-0" />
      {!iconOnly && <span className="flex-1 truncate">{item.label}</span>}
      {iconOnly && (
        <span className="pointer-events-none absolute left-full top-1/2 z-50 ml-2 -translate-y-1/2 whitespace-nowrap rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-card-foreground opacity-0 shadow-xl group-hover:opacity-100">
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
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="rounded-lg border border-border p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              {collapsed ? <ChevronsRight size={14} /> : <ChevronsLeft size={14} />}
            </button>
          )}
        </div>

        {!iconOnly && (
          <div className="px-4 py-3">
            <div className="flex items-center gap-2 rounded-full border border-transparent bg-background px-4 py-3 transition-colors focus-within:border-foreground/30 focus-within:bg-card">
              <Search size={14} className="shrink-0 text-muted-foreground" />
              <input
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

        <nav className="flex-1 space-y-5 overflow-y-auto overflow-x-hidden px-3 py-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {monitoring.length > 0 && (
            <div>
              {!iconOnly && (
                <p className="px-3 pb-2 text-[12px] font-semibold text-muted-foreground">
                  Monitoring
                </p>
              )}
              <div className="space-y-1">
                {monitoring.map((item) => (
                  <Row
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
            <div>
              {!iconOnly && (
                <p className="px-3 pb-2 text-[12px] font-semibold text-muted-foreground">
                  System
                </p>
              )}
              <div className="space-y-1">
                {system.map((item) => (
                  <Row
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
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-foreground text-xs font-bold text-background">
                  {(currentUser?.username ?? "A").slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0 flex-1 leading-tight">
                  <p className="truncate text-[13px] font-bold">
                    {currentUser?.username ?? "Admin"}
                  </p>
                  <p className="truncate text-[11px] capitalize text-muted-foreground">
                    {(currentUser?.role ?? "super_admin").replace("_", " ")}
                  </p>
                </div>
              </div>
              <div className="mt-2.5 grid grid-cols-2 gap-1.5">
                <button
                  onClick={toggle}
                  className="flex items-center justify-center gap-1.5 rounded-lg border border-border bg-card py-1.5 text-[11px] font-medium text-muted-foreground transition-colors hover:text-foreground"
                >
                  {theme === "dark" ? <Sun size={13} /> : <Moon size={13} />}
                  {theme === "dark" ? "Light" : "Dark"}
                </button>
                <button
                  onClick={() => {
                    logout();
                    navigate("/login");
                  }}
                  className="flex items-center justify-center gap-1.5 rounded-lg border border-border bg-card py-1.5 text-[11px] font-medium text-muted-foreground transition-colors hover:text-red-500"
                >
                  <LogOut size={13} />
                  Logout
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5 overflow-hidden">
              <div
                title={currentUser?.username ?? "Admin"}
                className="flex h-10 w-10 items-center justify-center rounded-full bg-foreground text-xs font-bold text-background"
              >
                {(currentUser?.username ?? "A").slice(0, 1).toUpperCase()}
              </div>
              <button
                onClick={toggle}
                title={theme === "dark" ? "Light mode" : "Dark mode"}
                className="rounded-xl p-2.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
              </button>
              <button
                onClick={() => {
                  logout();
                  navigate("/login");
                }}
                title="Log out"
                className="rounded-xl p-2.5 text-muted-foreground hover:bg-muted hover:text-red-500"
              >
                <LogOut size={15} />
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
