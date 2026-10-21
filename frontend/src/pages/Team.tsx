import { useMemo, useRef, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import { Download, Plus, Search, Trash2 } from "lucide-react";
import { useAuth, type CrmUser, type Role } from "../auth";
import { darkGrid, lightGrid } from "../gridTheme";
import { downloadExcel } from "../exportExcel";
import { useTheme } from "../theme";
import { cn, plural } from "../lib/utils";
import { PASSWORD_RULE } from "../lib/password";
import { useViewportWidth } from "../lib/useViewport";
import { useDialog } from "../components/useDialog";

const ROLE_TONE: Record<Role, string> = {
  super_admin: "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
  manager: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  employee: "bg-muted text-muted-foreground",
};

const ROLE_LABEL: Record<Role, string> = {
  super_admin: "Super admin",
  manager: "Manager",
  employee: "Employee",
};

function RoleBadge(props: ICellRendererParams<CrmUser>) {
  const r = props.value as Role;
  return (
    <span className={cn("rounded-full px-2.5 py-1 text-[11px] font-bold", ROLE_TONE[r])}>
      {ROLE_LABEL[r]}
    </span>
  );
}

function StatusBadge(props: ICellRendererParams<CrmUser>) {
  const active = (props.data as CrmUser).active;
  return active ? (
    <span className="rounded-full bg-emerald-500/10 px-2.5 py-1 text-[11px] font-bold text-emerald-800 dark:text-emerald-300">
      Active
    </span>
  ) : (
    <span className="rounded-full bg-red-500/10 px-2.5 py-1 text-[11px] font-bold text-[#9e0a0a] dark:text-red-400">
      Disabled
    </span>
  );
}

export function Team() {
  const { theme } = useTheme();
  const { currentUser, users, addUser, toggleActive, resetPassword, removeUser } = useAuth();
  const isSuper = currentUser?.role === "super_admin";
  const [checked, setChecked] = useState(0);
  const [q, setQ] = useState("");
  const [showAdd, setShowAdd] = useState(false);
  const [showReset, setShowReset] = useState(false);
  const [showDelete, setShowDelete] = useState(false);
  const [nu, setNu] = useState("");
  const [np, setNp] = useState("");
  const [nr, setNr] = useState<Role>("manager");
  const [nerr, setNerr] = useState("");
  const [newPw, setNewPw] = useState("");
  const [err, setErr] = useState("");
  const gridRef = useRef<AgGridReact<CrmUser>>(null);
  const vw = useViewportWidth();
  const mobile = vw < 768;
  const [picked, setPicked] = useState<string[]>([]);
  const addDialog = useDialog(showAdd, () => setShowAdd(false), "Add team member");
  const resetDialog = useDialog(showReset, () => setShowReset(false), "Reset password");
  const delDialog = useDialog(showDelete, () => setShowDelete(false), "Delete members");

  const selected = () =>
    mobile
      ? users.filter((u) => picked.includes(u.username))
      : gridRef.current?.api.getSelectedRows() ?? [];
  const checkedCount = mobile ? picked.length : checked;
  // Never touch yourself; never disable/delete the last active super admin.
  const lastSuper = (u: CrmUser) =>
    u.role === "super_admin" &&
    u.active &&
    users.filter((x) => x.role === "super_admin" && x.active).length <= 1;
  const editable = () =>
    selected().filter((u) => u.username !== currentUser?.username && !lastSuper(u));
  const resetTarget = selected().length === 1 ? selected()[0] : null;
  const rows = useMemo(
    () => users.filter((u) => u.username.includes(q.trim().toLowerCase())),
    [users, q]
  );
  const roleCount = (r: Role) => users.filter((u) => u.role === r).length;

  const cols = useMemo<ColDef<CrmUser>[]>(
    () => [
      { field: "username", headerName: "Username", sortable: true, filter: true, flex: 1.4, minWidth: 90 },
      { field: "role", headerName: "Role", sortable: true, filter: true, cellRenderer: RoleBadge, flex: 0.9, minWidth: 80 },
      { headerName: "Status", sortable: true, flex: 0.8, minWidth: 75, cellRenderer: StatusBadge, valueGetter: (p) => (p.data?.active ? "Active" : "Disabled") },
    ],
    [vw]
  );

  const create = async () => {
    const errMsg = await addUser({ username: nu, password: np, role: nr });
    if (errMsg) {
      setNerr(errMsg);
      return;
    }
    setShowAdd(false);
    setNu("");
    setNp("");
    setNr("manager");
    setNerr("");
  };

  const setAll = async (list: CrmUser[], active: boolean) => {
    setErr("");
    for (const u of list) {
      const msg = await toggleActive(u.username, active);
      if (msg) setErr(msg);
    }
  };

  const exportRows = () => {
    const picked = selected();
    const data = picked.length > 0 ? picked : users;
    downloadExcel(
      "team-report.xlsx",
      "Team",
      ["Username", "Role", "Status"],
      data.map((u) => [u.username, ROLE_LABEL[u.role], u.active ? "Active" : "Disabled"])
    );
  };

  const input =
    "h-12 w-full rounded-2xl border border-border bg-background px-4 text-[16px] outline-none placeholder:text-muted-foreground";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[13px] font-semibold text-muted-foreground">Team</p>
          <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.5px]">
            {plural(users.length, "member")}
          </h1>
          <p className="mt-1 text-[14px] text-muted-foreground">
            Only the super admin can manage the team, change passwords and edit settings.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            onClick={exportRows}
            className="flex h-12 items-center gap-1.5 rounded-full border border-border bg-card px-5 text-[14px] font-bold hover:text-foreground"
          >
            <Download size={15} /> Excel{checkedCount > 0 ? ` (${checkedCount})` : ""}
          </button>
          {isSuper && (
            <button
              onClick={() => setShowAdd(true)}
              className="flex h-12 items-center gap-1.5 rounded-full bg-[#e60023] px-5 text-[14px] font-bold text-white hover:bg-[#cc001f]"
            >
              <Plus size={15} /> Add member
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        {([
          ["Super admin", roleCount("super_admin"), "Full access"],
          ["Manager", roleCount("manager"), "View only"],
          ["Employee", roleCount("employee"), "View only"],
        ] as const).map(([label, count, sub]) => (
          <div key={label} className="rounded-2xl border border-border bg-card p-5">
            <p className="text-[34px] font-bold leading-none tracking-tight tabular-nums">{count}</p>
            <p className="mt-2 text-[14px] font-bold">{label}</p>
            <p className="text-[12px] text-muted-foreground">{sub}</p>
          </div>
        ))}
      </div>

      {err && (
        <p
          role="alert"
          className="rounded-2xl border border-[#e60023]/30 bg-[#e60023]/5 px-4 py-2 text-[14px] font-medium text-[#9e0a0a] dark:text-red-400"
        >
          {err}
        </p>
      )}

      <div className="flex h-12 max-w-sm items-center gap-2 rounded-full border border-border bg-card px-4">
        <Search size={15} className="shrink-0 text-muted-foreground" />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search members"
          className="w-full bg-transparent text-[16px] outline-none placeholder:text-muted-foreground"
        />
      </div>

      {isSuper && (
        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => setAll(editable().filter((u) => u.active), false)}
            disabled={editable().length === 0}
            className="h-10 rounded-full border border-border bg-card px-4 text-[13px] font-bold text-muted-foreground hover:text-foreground disabled:opacity-40"
          >
            Disable selected
          </button>
          <button
            onClick={() => setAll(editable().filter((u) => !u.active), true)}
            disabled={editable().length === 0}
            className="h-10 rounded-full border border-border bg-card px-4 text-[13px] font-bold text-muted-foreground hover:text-foreground disabled:opacity-40"
          >
            Enable selected
          </button>
          <button
            onClick={() => {
              if (!resetTarget) return;
              setErr("");
              setNewPw("");
              setShowReset(true);
            }}
            disabled={!resetTarget}
            className="h-10 rounded-full border border-border bg-card px-4 text-[13px] font-bold text-muted-foreground hover:text-foreground disabled:opacity-40"
          >
            Reset password
          </button>
          <button
            onClick={() => editable().length > 0 && setShowDelete(true)}
            disabled={editable().length === 0}
            className="flex h-10 items-center gap-1.5 rounded-full border border-border bg-card px-4 text-[13px] font-bold text-muted-foreground hover:text-[#e60023] disabled:opacity-40"
          >
            <Trash2 size={13} /> Delete
          </button>
        </div>
      )}

      {rows.length > 0 ? (
        mobile ? (
          <div className="space-y-2">
            <label className="flex items-center gap-2 px-1 text-[13px] font-semibold text-muted-foreground">
              <input
                type="checkbox"
                className="h-4 w-4 accent-[#e60023]"
                checked={picked.length > 0 && picked.length === rows.length}
                onChange={(e) =>
                  setPicked(e.target.checked ? rows.map((u) => u.username) : [])
                }
              />
              Select all ({rows.length})
            </label>
            {rows.map((u) => (
              <div
                key={u.username}
                className="flex items-center gap-3 rounded-2xl border border-border bg-card p-4"
              >
                <input
                  type="checkbox"
                  className="h-4 w-4 shrink-0 accent-[#e60023]"
                  checked={picked.includes(u.username)}
                  onChange={(e) =>
                    setPicked((p) =>
                      e.target.checked
                        ? [...p, u.username]
                        : p.filter((x) => x !== u.username)
                    )
                  }
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[15px] font-bold">{u.username}</p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    <span
                      className={cn(
                        "rounded-full px-2.5 py-1 text-[11px] font-bold",
                        ROLE_TONE[u.role]
                      )}
                    >
                      {ROLE_LABEL[u.role]}
                    </span>
                    <span
                      className={cn(
                        "rounded-full px-2.5 py-1 text-[11px] font-bold",
                        u.active
                          ? "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                          : "bg-red-500/10 text-[#9e0a0a] dark:text-red-400"
                      )}
                    >
                      {u.active ? "Active" : "Disabled"}
                    </span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
        <div className="rounded-2xl border border-border bg-card">
          <AgGridReact<CrmUser>
            ref={gridRef}
            theme={theme === "dark" ? darkGrid : lightGrid}
            rowData={rows}
            columnDefs={cols}
            defaultColDef={{ sortable: true, filter: true, resizable: true }}
            rowSelection={{ mode: "multiRow", checkboxes: true, headerCheckbox: true }}
            onSelectionChanged={() => setChecked(selected().length)}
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
            ? "No member matches that search."
            : "No team members yet. Use Add member to create the first one."}
        </p>
      )}
      {showAdd && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...addDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">Add team member</h2>
            <p className="mt-1 text-[14px] text-muted-foreground">
              The new member can sign in immediately with these credentials.
            </p>
            <div className="mt-4 space-y-3">
              <input value={nu} onChange={(e) => setNu(e.target.value)} placeholder="Username" className={input} />
              <input value={np} onChange={(e) => setNp(e.target.value)} type="password" placeholder="Password" className={input} />
              <p className="text-[12px] leading-relaxed text-muted-foreground">{PASSWORD_RULE}</p>
              <div className="flex gap-2">
                {(["super_admin", "manager", "employee"] as Role[]).map((r) => (
                  <button
                    key={r}
                    onClick={() => setNr(r)}
                    className={cn(
                      "h-10 flex-1 rounded-full border px-2 text-[12px] font-bold",
                      nr === r ? "border-transparent bg-foreground text-background" : "border-border text-muted-foreground"
                    )}
                  >
                    {ROLE_LABEL[r]}
                  </button>
                ))}
              </div>
              {nerr && <p className="text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">{nerr}</p>}
            </div>
            <div className="mt-5 flex gap-2">
              <button onClick={() => setShowAdd(false)} className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold">
                Cancel
              </button>
              <button onClick={create} className="flex h-12 flex-1 items-center justify-center gap-1.5 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]">
                <Plus size={14} /> Create
              </button>
            </div>
          </div>
        </div>
      )}

      {showReset && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...resetDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">Reset password</h2>
            <p className="mt-1 text-[14px] text-muted-foreground">
              New password for {resetTarget?.username}.
            </p>
            <input
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              type="password"
              placeholder="New password"
              className={`${input} mt-4`}
            />
            <p className="mt-2 text-[12px] leading-relaxed text-muted-foreground">{PASSWORD_RULE}</p>
            {err && <p className="mt-2 text-[13px] font-medium text-[#9e0a0a] dark:text-red-400">{err}</p>}
            <div className="mt-5 flex gap-2">
              <button onClick={() => setShowReset(false)} className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold">
                Cancel
              </button>
              <button
                onClick={async () => {
                  setErr("");
                  if (!newPw || !resetTarget) {
                    setErr("Password is required.");
                    return;
                  }
                  const msg = await resetPassword(resetTarget.username, newPw);
                  if (msg) {
                    setErr(msg);
                    return;
                  }
                  setNewPw("");
                  setShowReset(false);
                }}
                className="h-12 flex-1 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}

      {showDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div {...delDialog} className="w-full max-w-sm rounded-[32px] bg-card p-6 text-card-foreground shadow-xl">
            <h2 className="text-[18px] font-bold tracking-tight">Delete members?</h2>
            <p className="mt-2 text-[14px] leading-relaxed text-muted-foreground">
              {editable().map((u) => u.username).join(", ")} will lose access
              immediately. Are you sure?
            </p>
            <div className="mt-5 flex gap-2">
              <button onClick={() => setShowDelete(false)} className="h-12 flex-1 rounded-2xl bg-muted text-[14px] font-bold">
                Keep them
              </button>
              <button
                onClick={async () => {
                  setErr("");
                  for (const u of editable()) {
                    const msg = await removeUser(u.username);
                    if (msg) setErr(msg);
                  }
                  setShowDelete(false);
                }}
                className="h-12 flex-1 rounded-2xl bg-[#e60023] text-[14px] font-bold text-white hover:bg-[#cc001f]"
              >
                Yes, delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
