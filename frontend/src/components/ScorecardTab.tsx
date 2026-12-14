import { AlertTriangle, ArrowRight, CheckCircle2, Lock, Wrench, XCircle } from "lucide-react";
import { useState } from "react";
import type { ChapterDetail, RubricCriterion, RunDetail } from "../types";

interface ScorecardTabProps {
  run: RunDetail;
  isBusy: boolean;
  onRepairChapter: (chapterId: string) => void;
  onOpenChapterInReader: (chapterId: string) => void;
}

const RUBRIC_KEYS = [
  "schema_completeness",
  "legal_accuracy",
  "clinical_safety",
  "evidence_integrity",
  "static_fidelity",
  "cross_chapter_consistency",
  "operational_clarity",
] as const;

function StatusBadge({ status }: { status: string }) {
  if (status === "ACCEPTED|PASS") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700 ring-1 ring-emerald-200">
        <CheckCircle2 className="h-3 w-3" /> PASS
      </span>
    );
  }
  if (status === "ACCEPTED|FAIL" || status === "UNAUDITED") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700 ring-1 ring-rose-200">
        <XCircle className="h-3 w-3" /> {status}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800 ring-1 ring-amber-200">
      <AlertTriangle className="h-3 w-3" /> {status}
    </span>
  );
}

export function ScorecardTab({
  run,
  isBusy,
  onRepairChapter,
  onOpenChapterInReader,
}: ScorecardTabProps) {
  const defaultFocus =
    run.chapters.find((c) => c.status !== "ACCEPTED|PASS")?.chapter_id ||
    run.chapters[0]?.chapter_id ||
    "CH-01";
  const [selectedChapterId, setSelectedChapterId] = useState<string>(defaultFocus);

  const manifest = run.manifest;
  const passedCount = run.chapters.filter((c) => c.status === "ACCEPTED|PASS").length;
  const effScore = manifest?.effective_publishable_score ?? 0;
  const diagMean = manifest?.diagnostic_only_mean;
  const minScore = manifest?.min_chapter_score;
  const approvedBy = manifest?.human_approved_by;
  const overall = manifest?.overall_status ?? "UNKNOWN";
  const signoffText = approvedBy ? "Approved" : overall === "PUBLISHABLE" ? "Pending Review" : "Locked";

  const activeChapter: ChapterDetail | undefined =
    run.chapters.find((c) => c.chapter_id === selectedChapterId) || run.chapters[0];

  const failingChapters = run.chapters.filter(
    (c) => c.status !== "ACCEPTED|PASS" && c.status !== "MISSING"
  );

  const docsHashes = manifest?.college_docs_hashes || {};

  return (
    <div className="space-y-6">
      {/* KPI Summary Grid */}
      <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Publication Score</div>
          <div className="mt-1 flex items-baseline gap-1">
            <span className="text-2xl font-bold text-slate-900">{effScore.toFixed(0)}</span>
            <span className="text-xs text-slate-400">/ 100</span>
          </div>
          <div className="mt-1 text-[11px] text-slate-500">Requires 85+ &amp; zero gate failures</div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Chapter Mean</div>
          <div className="mt-1 flex items-baseline gap-1">
            <span className="text-2xl font-bold text-slate-900">
              {diagMean !== null && diagMean !== undefined ? diagMean.toFixed(1) : "N/A"}
            </span>
            {diagMean !== null && diagMean !== undefined && (
              <span className="text-xs text-slate-400">/ 100</span>
            )}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Min chapter: {minScore !== null && minScore !== undefined ? `${minScore.toFixed(1)} / 100` : "N/A"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Chapters Passing</div>
          <div className="mt-1 flex items-baseline gap-1">
            <span className="text-2xl font-bold text-slate-900">{passedCount}</span>
            <span className="text-xs text-slate-400">/ {run.chapters.length}</span>
          </div>
          <div className="mt-1 text-[11px] text-slate-500">Every chapter must score 80+</div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-semibold text-slate-500">Counsellor Sign-Off</div>
          <div className="mt-1 text-2xl font-bold text-slate-900">{signoffText}</div>
          <div className="mt-1 truncate text-[11px] text-slate-500">
            {approvedBy || "Mandatory human gate before rollout"}
          </div>
        </div>
      </div>

      {/* Actionable Blocked Banner with 1-Click Repair */}
      {(manifest?.active_hard_fail_gates?.length || manifest?.block_reasons?.length) ? (
        <div className="rounded-xl border border-rose-200 bg-rose-50/90 p-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-bold text-rose-900">
                <AlertTriangle className="h-4 w-4 text-rose-600" />
                Publication Blocked by Safety or Quality Gates
              </h3>
              <ul className="mt-2 space-y-1 text-xs text-rose-800">
                {(manifest?.block_reasons || []).map((reason, idx) => (
                  <li key={idx}>• {reason}</li>
                ))}
              </ul>
            </div>
            {failingChapters.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {failingChapters.map((ch) => (
                  <button
                    key={ch.chapter_id}
                    type="button"
                    disabled={isBusy}
                    onClick={() => onRepairChapter(ch.chapter_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:bg-rose-700 disabled:opacity-50"
                  >
                    <Wrench className="h-3.5 w-3.5" />
                    Repair {ch.chapter_id}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      {/* Main Split: 8-Chapter Matrix + 7-Parameter Inspector */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="xl:col-span-7">
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
            <div className="border-b border-slate-100 px-4 py-3">
              <h3 className="text-sm font-bold text-slate-900">8-Chapter Safety Matrix</h3>
              <p className="text-xs text-slate-500">
                Click any chapter row to inspect its 7-parameter rubric breakdown.
              </p>
            </div>
            <div className="divide-y divide-slate-100">
              {run.chapters.map((ch) => {
                const isSelected = ch.chapter_id === activeChapter?.chapter_id;
                const isFailed = ch.status !== "ACCEPTED|PASS";
                return (
                  <div
                    key={ch.chapter_id}
                    onClick={() => setSelectedChapterId(ch.chapter_id)}
                    className={`flex cursor-pointer flex-col gap-2.5 px-4 py-3 transition sm:flex-row sm:items-center sm:justify-between sm:gap-3 ${
                      isSelected ? "bg-blue-50/70" : "hover:bg-slate-50"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="shrink-0 whitespace-nowrap font-mono text-xs font-bold text-slate-900">
                          {ch.chapter_id}
                        </span>
                        <span className="min-w-0 text-sm font-semibold text-slate-800">
                          {ch.title}
                        </span>
                        {ch.is_static && (
                          <span
                            className="inline-flex shrink-0 items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600"
                            title="Deterministic static canonical rules"
                          >
                            <Lock className="h-2.5 w-2.5" /> Canonical
                          </span>
                        )}
                      </div>
                      {ch.plain_errors.length > 0 && (
                        <div className="mt-1 text-xs text-rose-700">
                          {ch.plain_errors.join("; ")}
                        </div>
                      )}
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 sm:justify-end sm:gap-2.5">
                      <span className="font-mono text-xs font-semibold text-slate-700">
                        {ch.score !== null ? `${ch.score.toFixed(1)}` : "NOT_SCORED"}
                      </span>
                      <StatusBadge status={ch.status} />
                      {isFailed && ch.status !== "MISSING" && (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={(e) => {
                            e.stopPropagation();
                            onRepairChapter(ch.chapter_id);
                          }}
                          className="rounded-lg border border-rose-200 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                        >
                          Repair
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenChapterInReader(ch.chapter_id);
                        }}
                        className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-blue-600"
                        title="Open in Reader"
                      >
                        <ArrowRight className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* 7-Parameter Rubric Breakdown */}
        <div className="xl:col-span-5">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="mb-4 flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  {activeChapter?.chapter_id} · 7-Parameter Rubric
                </h3>
                <p className="text-xs text-slate-500">{activeChapter?.title}</p>
              </div>
              {activeChapter && <StatusBadge status={activeChapter.status} />}
            </div>

            {activeChapter?.audit?.rubric ? (
              <div className="space-y-3.5">
                {RUBRIC_KEYS.map((key) => {
                  const item = activeChapter.audit?.rubric?.[key] as RubricCriterion | undefined;
                  if (!item || typeof item !== "object") return null;
                  const pct = Math.max(0, Math.min(100, (item.score / (item.weight || 1)) * 100));
                  const barCls =
                    pct >= 80 ? "bg-emerald-500" : pct >= 50 ? "bg-amber-500" : "bg-rose-500";
                  return (
                    <div key={key}>
                      <div className="flex items-center justify-between text-xs font-semibold text-slate-800">
                        <span>{item.parameter}</span>
                        <span className="font-mono">
                          {item.score.toFixed(1)} / {item.weight.toFixed(0)}
                        </span>
                      </div>
                      <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${barCls}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500">{item.rationale}</p>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
                No scored rubric available for {activeChapter?.chapter_id}.
              </div>
            )}

            {Object.keys(docsHashes).length > 0 && (
              <div className="mt-5 border-t border-slate-100 pt-4">
                <div className="text-xs font-bold text-slate-700">
                  Ingested College Documents ({Object.keys(docsHashes).length})
                </div>
                <ul className="mt-2 space-y-1">
                  {Object.entries(docsHashes).map(([fname, sha]) => (
                    <li key={fname} className="truncate font-mono text-[11px] text-slate-500">
                      • {fname} ({String(sha).slice(0, 12)}…)
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
