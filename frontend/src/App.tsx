import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useEffect, useState, type ReactNode } from "react";
import { AuthProvider, useAuth } from "./auth";
import { ThemeProvider } from "./theme";
import { Login } from "./pages/Login";
import { Shell } from "./pages/Shell";
import { Dashboard } from "./pages/Dashboard";
import { Activity } from "./pages/Activity";
import { Watchlist } from "./pages/Watchlist";
import { Dummies } from "./pages/Dummies";
import { History } from "./pages/History";
import { Cycle } from "./pages/Cycle";
import { Team } from "./pages/Team";
import { Settings } from "./pages/Settings";

function RequireSuper({ children }: { children: ReactNode }) {
  const { currentUser, loading } = useAuth();
  const [slow, setSlow] = useState(false);
  // Wait for the session restore before deciding: on a hard load of /team or
  // /settings the user is still null for a moment, and redirecting then threw
  // even the super admin back to the dashboard. But never sit on a spinner
  // forever — after 10s offer a way out.
  useEffect(() => {
    if (!loading) {
      setSlow(false);
      return;
    }
    const t = setTimeout(() => setSlow(true), 10000);
    return () => clearTimeout(t);
  }, [loading]);
  if (loading) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        Loading your session…
        {slow && (
          <span className="mt-2 block">
            The server is not answering.{" "}
            <button className="font-bold underline" onClick={() => location.reload()}>
              Reload the page
            </button>
          </span>
        )}
      </div>
    );
  }
  if (!currentUser) return <Navigate to="/login" replace />;
  if (currentUser.role !== "super_admin") return <Navigate to="/" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route element={<Shell />}>
              <Route index element={<Dashboard />} />
              <Route path="/activity" element={<Activity />} />
              <Route path="/watchlist" element={<Watchlist />} />
              <Route path="/sessions" element={<Dummies />} />
              <Route path="/dummies" element={<Navigate to="/sessions" replace />} />
              <Route path="/history" element={<History />} />
              <Route path="/cycle" element={<Cycle />} />
              <Route path="/team" element={<RequireSuper><Team /></RequireSuper>} />
              <Route path="/settings" element={<RequireSuper><Settings /></RequireSuper>} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}
