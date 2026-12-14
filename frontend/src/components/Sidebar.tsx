import {
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Home,
  LogIn,
  LogOut,
  Phone,
  Plus,
  Search,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { useState } from "react";
import type { AuthUser, RunSummary } from "../types";

interface SidebarProps {
  runs: RunSummary[];
  selectedRunId: string | null;
  user: AuthUser | null;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onSelectRun: (runId: string) => void;
  onDeleteRun: (runId: string) => Promise<void>;
  onNewPlaybook: () => void;
  onGoHome: () => void;
  onOpenLogin: () => void;
  onLogout: () => void;
}

function StatusDot({ status, approved }: { status: string; approved: boolean }) {
  if (status === "PUBLISHABLE" && approved) {
    return (
      <span
        className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-400 ring-4 ring-emerald-400/20"
        title="Approved"
      />
    );
  }
  if (status === "PUBLISHABLE") {
    return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-400" title="Publishable" />;
  }
  if (status === "BLOCKED" || status === "STATIC_ERROR") {
    return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-rose-400" title="Blocked" />;
  }
  return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-amber-400" title={status} />;
}

export function Sidebar({
  runs,
  selectedRunId,
  user,
  mobileOpen,
  onCloseMobile,
  onSelectRun,
  onDeleteRun,
  onNewPlaybook,
  onGoHome,
  onOpenLogin,
  onLogout,
}: SidebarProps) {
  const [query, setQuery] = useState("");
  const [showExamples, setShowExamples] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const filtered = runs.filter(
    (r) =>
      r.display_name.toLowerCase().includes(query.toLowerCase()) ||
      r.run_id.toLowerCase().includes(query.toLowerCase())
  );
  const userRuns = filtered.filter((r) => !r.is_example);
  const exampleRuns = filtered.filter((r) => r.is_example);

  const initials = user
    ? user.full_name
        .split(" ")
        .filter(Boolean)
        .slice(0, 2)
        .map((w) => w[0]?.toUpperCase())
        .join("")
    : "G";

  const handleSelect = (id: string) => {
    setConfirmDeleteId(null);
    onSelectRun(id);
    onCloseMobile();
  };

  const handleDeleteConfirm = async (id: string) => {
    setDeletingId(id);
    try {
      await onDeleteRun(id);
      setConfirmDeleteId(null);
    } finally {
      setDeletingId(null);
    }
  };

  const renderRunRow = (run: RunSummary, compact = false) => {
    const active = run.run_id === selectedRunId;
    const isConfirming = confirmDeleteId === run.run_id;
    const isDeleting = deletingId === run.run_id;

    return (
      <div
        key={run.run_id}
        className={`group flex items-center justify-between gap-1.5 rounded-lg px-2 transition ${
          compact ? "py-1.5" : "py-2"
        } ${
          active
            ? "bg-blue-600/20 text-white ring-1 ring-blue-500/50"
            : compact
            ? "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
            : "text-slate-300 hover:bg-slate-900 hover:text-white"
        }`}
      >
        <button
          type="button"
          onClick={() => handleSelect(run.run_id)}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
        >
          <StatusDot status={run.overall_status} approved={Boolean(run.human_approved_by)} />
          <div className="min-w-0 flex-1">
            <div className="truncate text-xs font-semibold">{run.display_name}</div>
            {!compact && (
              <div className="truncate text-[10px] text-slate-400">
                {run.passed_count}/{run.total_count} chapters · {run.provider}
              </div>
            )}
          </div>
        </button>

        <div className="flex shrink-0 items-center gap-1">
          {!compact && run.usage_inr !== null && run.usage_inr > 0 && !isConfirming && (
            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              ₹{run.usage_inr.toFixed(2)}
            </span>
          )}

          {isConfirming ? (
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={isDeleting}
                onClick={(e) => {
                  e.stopPropagation();
                  handleDeleteConfirm(run.run_id);
                }}
                className="rounded bg-rose-600 px-1.5 py-1 text-[10px] font-semibold text-white hover:bg-rose-500 disabled:opacity-50"
                title={`Confirm delete ${run.display_name}`}
                aria-label={`Confirm delete ${run.run_id}`}
              >
                <Check className="h-3 w-3" />
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={(e) => {
                  e.stopPropagation();
                  setConfirmDeleteId(null);
                }}
                className="rounded bg-slate-800 px-1.5 py-1 text-[10px] font-semibold text-slate-300 hover:bg-slate-700"
                title="Cancel delete"
                aria-label={`Cancel delete ${run.run_id}`}
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setConfirmDeleteId(run.run_id);
              }}
              className="rounded p-1 text-slate-500 transition hover:bg-slate-800 hover:text-rose-400"
              title={`Delete ${run.display_name}`}
              aria-label={`Delete playbook ${run.run_id}`}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>
    );
  };

  return (
    <>
      {/* Mobile Backdrop */}
      {mobileOpen && (
        <div
          onClick={onCloseMobile}
          className="fixed inset-0 z-40 bg-slate-950/60 backdrop-blur-xs lg:hidden"
          aria-hidden="true"
        />
      )}

      <aside
        className={`fixed inset-y-0 left-0 z-50 flex h-screen w-72 shrink-0 flex-col border-r border-slate-800 bg-slate-950 text-slate-100 transition-transform duration-200 ease-out lg:static lg:translate-x-0 ${
          mobileOpen ? "translate-x-0 shadow-2xl" : "-translate-x-full"
        }`}
      >
        {/* Brand Header */}
        <div className="flex items-center justify-between gap-2 px-4 pt-5 pb-4">
          <button
            type="button"
            onClick={() => {
              onCloseMobile();
              onGoHome();
            }}
            className="flex min-w-0 items-center gap-3 text-left transition hover:opacity-90"
            title="Back to Home Page"
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-teal-400 shadow-lg shadow-blue-500/20">
              <ShieldCheck className="h-5 w-5 text-white" />
            </div>
            <div className="min-w-0">
              <div className="truncate bg-gradient-to-r from-sky-300 via-teal-200 to-indigo-200 bg-clip-text text-sm font-bold tracking-tight text-transparent">
                AegisCampus
              </div>
              <div className="truncate text-[11px] font-medium text-slate-400">
                Campus Safety Governance
              </div>
            </div>
          </button>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => {
                onCloseMobile();
                onGoHome();
              }}
              className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-white"
              title="Home Page"
            >
              <Home className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={onCloseMobile}
              className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-white lg:hidden"
              title="Close Menu"
              aria-label="Close navigation menu"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Primary Action */}
        <div className="px-4 pb-3">
          <button
            type="button"
            onClick={() => {
              onNewPlaybook();
              onCloseMobile();
            }}
            className={`flex w-full items-center justify-center gap-2 rounded-xl px-3.5 py-2.5 text-sm font-semibold transition ${
              selectedRunId === null
                ? "bg-blue-600 text-white shadow-md shadow-blue-600/30"
                : "bg-slate-900 text-slate-100 ring-1 ring-slate-700 hover:bg-slate-800"
            }`}
          >
            <Plus className="h-4 w-4" />
            Create New Playbook
          </button>
        </div>

        {/* Search */}
        <div className="px-4 pb-3">
          <div className="relative">
            <Search className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter playbooks…"
              className="w-full rounded-lg border border-slate-800 bg-slate-900 py-1.5 pr-3 pl-8 text-xs text-slate-200 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
            />
          </div>
        </div>

        {/* Scrollable Run List */}
        <div className="flex-1 overflow-y-auto px-3 pb-4">
          <div className="mb-2 px-2 text-[10px] font-bold tracking-wider text-slate-500 uppercase">
            Your Playbooks ({userRuns.length})
          </div>

          {userRuns.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 px-3 py-4 text-center text-xs text-slate-500">
              No custom playbooks yet. Create one to begin.
            </div>
          ) : (
            <div className="space-y-1">{userRuns.map((run) => renderRunRow(run, false))}</div>
          )}

          {exampleRuns.length > 0 && (
            <div className="mt-5">
              <button
                type="button"
                onClick={() => setShowExamples((prev) => !prev)}
                className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-[10px] font-bold tracking-wider text-slate-500 uppercase hover:text-slate-300"
              >
                <span className="flex items-center gap-1.5">
                  <BookOpen className="h-3 w-3" />
                  Verification &amp; Samples ({exampleRuns.length})
                </span>
                {showExamples ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              </button>
              {showExamples && (
                <div className="mt-1 space-y-1">
                  {exampleRuns.map((run) => renderRunRow(run, true))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Account & Emergency Footer */}
        <div className="space-y-3 border-t border-slate-800/80 bg-slate-900/60 p-3.5">
          {user ? (
            <div className="flex items-center justify-between gap-2 rounded-xl bg-slate-900 px-3 py-2 ring-1 ring-slate-800">
              <div className="flex min-w-0 items-center gap-2.5">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-blue-600 text-xs font-bold text-white">
                  {initials}
                </div>
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold text-white">{user.full_name}</div>
                  <div className="truncate text-[10px] text-slate-400">
                    {user.role}{user.institution ? ` · ${user.institution}` : ""}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  onCloseMobile();
                  onLogout();
                }}
                className="shrink-0 rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-rose-300"
                title="Log Out"
                aria-label="Log Out"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                onCloseMobile();
                onOpenLogin();
              }}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-semibold text-slate-200 transition hover:bg-slate-800"
            >
              <LogIn className="h-3.5 w-3.5 text-sky-400" />
              Log In / Sign Up
            </button>
          )}

          <div className="px-1 text-[11px] text-slate-400">
            <div className="flex items-center gap-1.5 font-semibold text-slate-300">
              <Phone className="h-3.5 w-3.5 text-teal-400" />
              24x7 National Helplines
            </div>
            <div className="mt-0.5 text-slate-400">Emergency: 112 · Tele-MANAS: 14416</div>
          </div>
        </div>
      </aside>
    </>
  );
}
