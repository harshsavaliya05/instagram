import { useState } from "react";
import { Menu } from "lucide-react";
import { Navigate, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { useTheme } from "../theme";
import { Sidebar } from "../components/Sidebar";

export function Shell() {
  const { token, currentUser } = useAuth();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const isSuper = currentUser?.role === "super_admin";

  if (!token) return <Navigate to="/login" replace />;

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed((c) => !c)}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-border bg-card px-4 py-3 text-card-foreground">
          <div className="flex items-center gap-2">
            <button
              className="rounded-md p-1.5 hover:bg-muted md:hidden"
              onClick={() => setMobileOpen(true)}
              title="Menu"
            >
              <Menu size={18} />
            </button>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold">Insta CRM</p>
              <p className="truncate text-[11px] text-muted-foreground">
                Private monitoring console
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <div className="hidden text-right sm:block">
              <p className="text-xs font-medium leading-tight">
                {currentUser?.username ?? "Admin"}
              </p>
              <p className="text-[11px] capitalize leading-tight text-muted-foreground">
                {(currentUser?.role ?? "super_admin").replace("_", " ")}
              </p>
            </div>
            <button
              onClick={toggle}
              className="rounded-lg border border-border px-3 py-1.5 text-xs hover:bg-muted"
            >
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </button>
            {isSuper && (
              <button
                onClick={() => navigate("/settings")}
                className="rounded-2xl bg-[#e60023] px-4 py-2 text-xs font-bold text-white hover:bg-[#cc001f]"
              >
                Settings
              </button>
            )}
          </div>
        </header>
        <main className="min-w-0 flex-1 p-4 md:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
