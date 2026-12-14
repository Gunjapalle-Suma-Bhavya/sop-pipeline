import { BookOpen, Plus, Search, ShieldCheck, ChevronDown, ChevronRight, Phone } from "lucide-react";
import { useState } from "react";
import type { RunSummary } from "../types";

interface SidebarProps {
  runs: RunSummary[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  onNewPlaybook: () => void;
}

function StatusDot({ status, approved }: { status: string; approved: boolean }) {
  if (status === "PUBLISHABLE" && approved) {
    return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-400 ring-4 ring-emerald-400/20" title="Approved" />;
  }
  if (status === "PUBLISHABLE") {
    return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-400" title="Publishable" />;
  }
  if (status === "BLOCKED" || status === "STATIC_ERROR") {
    return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-rose-400" title="Blocked" />;
  }
  return <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-amber-400" title={status} />;
}

export function Sidebar({ runs, selectedRunId, onSelectRun, onNewPlaybook }: SidebarProps) {
  const [query, setQuery] = useState("");
  const [showExamples, setShowExamples] = useState(false);

  const filtered = runs.filter(
    (r) =>
      r.display_name.toLowerCase().includes(query.toLowerCase()) ||
      r.run_id.toLowerCase().includes(query.toLowerCase())
  );
  const userRuns = filtered.filter((r) => !r.is_example);
  const exampleRuns = filtered.filter((r) => r.is_example);

  return (
    <aside className="flex h-screen w-72 shrink-0 flex-col border-r border-slate-800 bg-slate-950 text-slate-100">
      {/* Brand Header */}
      <div className="flex items-center gap-3 px-4 pt-5 pb-4">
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
      </div>

      {/* Primary Action */}
      <div className="px-4 pb-3">
        <button
          type="button"
          onClick={onNewPlaybook}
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
          <div className="space-y-1">
            {userRuns.map((run) => {
              const active = run.run_id === selectedRunId;
              return (
                <button
                  key={run.run_id}
                  type="button"
                  onClick={() => onSelectRun(run.run_id)}
                  className={`group flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition ${
                    active
                      ? "bg-blue-600/20 text-white ring-1 ring-blue-500/50"
                      : "text-slate-300 hover:bg-slate-900 hover:text-white"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <StatusDot status={run.overall_status} approved={Boolean(run.human_approved_by)} />
                    <div className="min-w-0">
                      <div className="truncate text-xs font-semibold">{run.display_name}</div>
                      <div className="truncate text-[10px] text-slate-400">
                        {run.passed_count}/{run.total_count} chapters · {run.provider}
                      </div>
                    </div>
                  </div>
                  {run.usage_inr !== null && run.usage_inr > 0 && (
                    <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                      ₹{run.usage_inr.toFixed(2)}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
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
                {exampleRuns.map((run) => {
                  const active = run.run_id === selectedRunId;
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => onSelectRun(run.run_id)}
                      className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                        active
                          ? "bg-blue-600/20 text-white ring-1 ring-blue-500/50"
                          : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                      }`}
                    >
                      <StatusDot status={run.overall_status} approved={Boolean(run.human_approved_by)} />
                      <span className="truncate">{run.display_name}</span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Emergency Footer */}
      <div className="border-t border-slate-800/80 bg-slate-900/60 px-4 py-3 text-[11px] text-slate-400">
        <div className="flex items-center gap-1.5 font-semibold text-slate-300">
          <Phone className="h-3.5 w-3.5 text-teal-400" />
          24x7 National Helplines
        </div>
        <div className="mt-0.5 text-slate-400">Emergency: 112 · Tele-MANAS: 14416</div>
      </div>
    </aside>
  );
}
