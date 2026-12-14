import { Activity, ChevronDown, ChevronRight, Wrench } from "lucide-react";
import { useState } from "react";
import type { RunDetail } from "../types";

interface AuditTraceTabProps {
  run: RunDetail;
}

export function AuditTraceTab({ run }: AuditTraceTabProps) {
  const [filter, setFilter] = useState<"all" | "repairs" | "warnings">("all");
  const [expandedCh, setExpandedCh] = useState<string | null>(null);

  const filteredEvents = run.events.filter((ev) => {
    const name = String(ev.event || "");
    if (filter === "repairs") {
      return name.includes("REPAIR") || name.includes("REGEN") || name.includes("TRUNCATION");
    }
    if (filter === "warnings") {
      return (
        name.includes("FAIL") ||
        name.includes("GATE") ||
        name.includes("TIMEOUT") ||
        name.includes("QUARANTINE") ||
        name.includes("CONFLICT")
      );
    }
    return true;
  });

  const totalRepairs = run.chapters.reduce(
    (sum, ch) => sum + ch.attempts.filter((a) => a.kind === "targeted_repair").length,
    0
  );

  return (
    <div className="space-y-6">
      {/* Quick Metrics */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Drafting Engine</div>
          <div className="mt-1 text-base font-bold text-slate-900">
            {run.manifest?.provider || "mock"} · {run.manifest?.model || "default"}
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Auto-Repairs Applied</div>
          <div className="mt-1 text-base font-bold text-slate-900">{totalRepairs}</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Logged Pipeline Events</div>
          <div className="mt-1 text-base font-bold text-slate-900">{run.events.length}</div>
        </div>
      </div>

      {/* Attempt History Per Chapter */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-100 px-5 py-3.5">
          <h3 className="flex items-center gap-2 text-sm font-bold text-slate-900">
            <Wrench className="h-4 w-4 text-blue-600" />
            Chapter Generation &amp; Repair Attempts
          </h3>
        </div>
        <div className="divide-y divide-slate-100">
          {run.chapters.map((ch) => {
            const isOpen = expandedCh === ch.chapter_id;
            return (
              <div key={ch.chapter_id}>
                <button
                  type="button"
                  onClick={() => setExpandedCh(isOpen ? null : ch.chapter_id)}
                  className="flex w-full items-center justify-between px-5 py-3 text-left text-xs hover:bg-slate-50"
                >
                  <div className="flex items-center gap-2.5">
                    {isOpen ? (
                      <ChevronDown className="h-4 w-4 text-slate-400" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-slate-400" />
                    )}
                    <span className="font-mono font-bold text-slate-900">{ch.chapter_id}</span>
                    <span className="font-medium text-slate-700">{ch.title}</span>
                  </div>
                  <span className="font-mono text-slate-500">
                    {ch.attempts.length} attempt(s) · {ch.status}
                  </span>
                </button>
                {isOpen && (
                  <div className="space-y-2 border-t border-slate-100 bg-slate-50/70 px-5 py-3">
                    {ch.attempts.length === 0 ? (
                      <div className="text-xs text-slate-500">No generation attempts recorded.</div>
                    ) : (
                      ch.attempts.map((att) => (
                        <div
                          key={att.attempt_number}
                          className="rounded-lg border border-slate-200 bg-white p-3 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold text-slate-900">
                              Attempt #{att.attempt_number} ({att.kind})
                            </span>
                            <span
                              className={`font-mono ${
                                att.errors.length === 0 ? "text-emerald-600" : "text-rose-600"
                              }`}
                            >
                              {att.errors.length === 0 ? "PASSED" : att.errors.join(", ")}
                            </span>
                          </div>
                          {att.repaired_fields.length > 0 && (
                            <div className="mt-1 font-mono text-[11px] text-slate-500">
                              Targeted fields: {att.repaired_fields.join(", ")}
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Event Stream */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-3.5">
          <h3 className="flex items-center gap-2 text-sm font-bold text-slate-900">
            <Activity className="h-4 w-4 text-teal-600" />
            Verification Event Timeline
          </h3>
          <div className="inline-flex rounded-lg bg-slate-100 p-1">
            {[
              { id: "all", label: "All Events" },
              { id: "repairs", label: "Repairs" },
              { id: "warnings", label: "Warnings & Gates" },
            ].map((pill) => (
              <button
                key={pill.id}
                type="button"
                onClick={() => setFilter(pill.id as typeof filter)}
                className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${
                  filter === pill.id ? "bg-white text-slate-900 shadow-xs" : "text-slate-600"
                }`}
              >
                {pill.label}
              </button>
            ))}
          </div>
        </div>
        <div className="max-h-96 divide-y divide-slate-100 overflow-y-auto">
          {filteredEvents.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">No matching events.</div>
          ) : (
            filteredEvents.map((ev, idx) => (
              <div key={idx} className="flex flex-col gap-1 px-4 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between sm:gap-2 sm:px-5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-800">
                    {ev.event}
                  </span>
                  {ev.chapter_id && (
                    <span className="font-mono font-bold text-blue-700">{ev.chapter_id}</span>
                  )}
                  {ev.status && <span className="text-slate-600">{ev.status}</span>}
                  {ev.detail && <span className="break-words text-slate-500">{ev.detail}</span>}
                </div>
                {ev.ts && (
                  <span className="font-mono text-[11px] text-slate-400">
                    {String(ev.ts).replace("T", " ").slice(0, 19)}
                  </span>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
