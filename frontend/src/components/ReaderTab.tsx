import { Ban, BookOpen, Code2, Download, FileText, Lock, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { EvidenceChunk, RunDetail } from "../types";

interface ReaderTabProps {
  run: RunDetail;
  initialChapterId?: string;
}

export function ReaderTab({ run, initialChapterId }: ReaderTabProps) {
  const [viewMode, setViewMode] = useState<"pdf" | "interactive" | "all">("interactive");
  const [activeChapterId, setActiveChapterId] = useState<string>(initialChapterId || "CH-01");
  const [citations, setCitations] = useState<Record<string, EvidenceChunk>>({});
  const [highlightedCit, setHighlightedCit] = useState<string | null>(null);
  const [showTex, setShowTex] = useState(false);
  const [texText, setTexText] = useState<string>("");
  const citRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    if (initialChapterId) {
      setActiveChapterId(initialChapterId);
      setViewMode("interactive");
    }
  }, [initialChapterId]);

  useEffect(() => {
    let cancelled = false;
    api
      .getCitations(run.run_id)
      .then((res) => {
        if (!cancelled) setCitations(res.citations);
      })
      .catch(() => {
        if (!cancelled) setCitations({});
      });
    return () => {
      cancelled = true;
    };
  }, [run.run_id]);

  useEffect(() => {
    if (!showTex || texText) return;
    api
      .getTexText(run.run_id)
      .then(setTexText)
      .catch(() => setTexText("% Failed to load LaTeX source."));
  }, [showTex, texText, run.run_id]);

  useEffect(() => {
    setTexText("");
    setShowTex(false);
    setHighlightedCit(null);
  }, [run.run_id]);

  const activeChapter =
    run.chapters.find((c) => c.chapter_id === activeChapterId) || run.chapters[0];

  const uniqueCits: string[] = [];
  if (activeChapter?.draft) {
    for (const step of activeChapter.draft.steps) {
      for (const eid of step.evidence_ids) {
        if (!uniqueCits.includes(eid)) uniqueCits.push(eid);
      }
    }
  }
  if (uniqueCits.length === 0 && activeChapter?.evidence_ids) {
    for (const eid of activeChapter.evidence_ids) {
      if (!uniqueCits.includes(eid)) uniqueCits.push(eid);
    }
  }

  const focusCitation = (cid: string) => {
    setHighlightedCit(cid);
    const el = citRefs.current[cid];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  return (
    <div className="space-y-4">
      {/* View Switcher & Export Bar */}
      <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="grid grid-cols-1 gap-1 rounded-lg bg-slate-100 p-1 sm:inline-flex">
          {[
            { id: "interactive", label: "Chapter + Cited Sources", icon: BookOpen },
            { id: "pdf", label: "Compiled LaTeX PDF", icon: FileText },
            { id: "all", label: "Full 8-Chapter Scroll", icon: ShieldCheck },
          ].map((tab) => {
            const active = viewMode === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setViewMode(tab.id as typeof viewMode)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  active ? "bg-white text-slate-900 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <tab.icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {run.has_pdf && (
            <a
              href={`/api/runs/${encodeURIComponent(run.run_id)}/pdf?download=1`}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
            >
              <Download className="h-3.5 w-3.5" /> Download PDF
            </a>
          )}
          {run.has_tex && (
            <a
              href={`/api/runs/${encodeURIComponent(run.run_id)}/tex?download=1`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" /> .tex
            </a>
          )}
          {run.has_md && (
            <a
              href={`/api/runs/${encodeURIComponent(run.run_id)}/md`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" /> .md
            </a>
          )}
        </div>
      </div>

      {/* Native PDF Mode */}
      {viewMode === "pdf" && (
        <div className="space-y-3">
          {run.has_pdf ? (
            <>
              <div className="relative isolate overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
                <iframe
                  title="Compiled Playbook PDF"
                  src={`/api/runs/${encodeURIComponent(run.run_id)}/pdf#navpanes=0&view=FitH`}
                  className="block h-[65vh] min-h-[460px] w-full border-0 sm:h-[780px]"
                />
              </div>
              {run.has_tex && (
                <div className="rounded-xl border border-slate-200 bg-white">
                  <button
                    type="button"
                    onClick={() => setShowTex((prev) => !prev)}
                    className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <span className="inline-flex items-center gap-2">
                      <Code2 className="h-4 w-4 text-slate-500" />
                      Inspect Generated LaTeX Source (published_sop.tex)
                    </span>
                    <span className="text-blue-600">{showTex ? "Hide" : "Show"}</span>
                  </button>
                  {showTex && (
                    <pre className="max-h-96 overflow-auto border-t border-slate-100 bg-slate-950 p-4 font-mono text-xs text-slate-200">
                      {texText || "Loading LaTeX source…"}
                    </pre>
                  )}
                </div>
              )}
            </>
          ) : (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500">
              No chapters have generated yet to render a PDF.
            </div>
          )}
        </div>
      )}

      {/* Interactive Split-Pane Reader */}
      {viewMode === "interactive" && (
        <div className="space-y-4">
          {/* Chapter Selector Pills */}
          <div className="flex flex-wrap gap-1.5">
            {run.chapters.map((ch) => {
              const selected = ch.chapter_id === activeChapter?.chapter_id;
              const passed = ch.status === "ACCEPTED|PASS";
              return (
                <button
                  key={ch.chapter_id}
                  type="button"
                  onClick={() => {
                    setActiveChapterId(ch.chapter_id);
                    setHighlightedCit(null);
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    selected
                      ? "bg-slate-900 text-white shadow-xs"
                      : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  <span
                    className={`h-2 w-2 rounded-full ${
                      passed ? "bg-emerald-400" : "bg-rose-400"
                    }`}
                  />
                  {ch.chapter_id}
                </button>
              );
            })}
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            {/* Left: Chapter Document */}
            <div className="space-y-4 lg:col-span-7">
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                  <div>
                    <span className="font-mono text-xs font-bold text-blue-600">
                      {activeChapter?.chapter_id}
                    </span>
                    <h2 className="text-lg font-bold text-slate-900">
                      {activeChapter?.draft?.title || activeChapter?.title}
                    </h2>
                  </div>
                  <div className="flex items-center gap-2">
                    {activeChapter?.is_static && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-700">
                        <Lock className="h-3 w-3" /> Canonical Verbatim
                      </span>
                    )}
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        activeChapter?.status === "ACCEPTED|PASS"
                          ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                          : "bg-rose-50 text-rose-700 ring-1 ring-rose-200"
                      }`}
                    >
                      {activeChapter?.status}
                    </span>
                  </div>
                </div>

                {activeChapter?.draft ? (
                  <div className="mt-4 space-y-3.5">
                    {activeChapter.draft.summary && (
                      <blockquote className="rounded-r-lg border-l-4 border-blue-500 bg-blue-50/50 px-4 py-2.5 text-sm leading-relaxed text-slate-700">
                        {activeChapter.draft.summary}
                      </blockquote>
                    )}

                    {activeChapter.draft.steps.map((step) => (
                      <div
                        key={step.order}
                        className="rounded-xl border border-slate-200 bg-slate-50/40 p-4 transition hover:border-slate-300"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="text-sm font-bold text-slate-900">
                            {step.order}. {step.owner}
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {step.sla_minutes !== null && step.sla_minutes !== undefined && (
                              <span className="rounded-full bg-blue-50 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-blue-700">
                                SLA {step.sla_minutes}m
                              </span>
                            )}
                            {step.contact && (
                              <span className="rounded-full bg-slate-200/70 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-800">
                                {step.contact}
                              </span>
                            )}
                          </div>
                        </div>

                        <p className="mt-2 text-sm leading-relaxed text-slate-700">{step.action}</p>

                        <div className="mt-3 flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] font-semibold text-slate-400">Sources:</span>
                          {step.evidence_ids.map((eid) => {
                            const isActiveCit = highlightedCit === eid;
                            return (
                              <button
                                key={eid}
                                type="button"
                                onClick={() => focusCitation(eid)}
                                className={`max-w-full rounded-md px-2 py-0.5 text-left font-mono text-[11px] font-medium break-all transition sm:break-normal ${
                                  isActiveCit
                                    ? "bg-blue-600 text-white shadow-xs"
                                    : "bg-blue-50 text-blue-700 ring-1 ring-blue-200 hover:bg-blue-100"
                                }`}
                              >
                                {eid}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ))}

                    {activeChapter.draft.prohibited_actions.length > 0 && (
                      <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-4">
                        <div className="flex items-center gap-1.5 text-xs font-bold tracking-wider text-rose-800 uppercase">
                          <Ban className="h-3.5 w-3.5" /> Prohibited Actions
                        </div>
                        <ul className="mt-2 space-y-1 text-xs text-rose-900">
                          {activeChapter.draft.prohibited_actions.map((item, idx) => (
                            <li key={idx}>• {item}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800">
                    No validated draft stored for {activeChapter?.chapter_id}. Issues:{" "}
                    {activeChapter?.plain_errors.join("; ") || "None"}
                  </div>
                )}
              </div>
            </div>

            {/* Right: Backing Sources (Highlighted on Citation Click) */}
            <div className="lg:col-span-5">
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:p-5 lg:sticky lg:top-20">
                <div className="mb-3 flex items-center justify-between border-b border-slate-100 pb-3">
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">
                      Backing Legal &amp; Campus Sources ({uniqueCits.length})
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      Click any citation pill to jump to its verified passage.
                    </p>
                  </div>
                </div>

                <div className="max-h-[420px] space-y-3 overflow-y-auto pr-1 lg:max-h-[650px]">
                  {uniqueCits.length === 0 ? (
                    <div className="text-xs text-slate-500">No citations recorded for this chapter.</div>
                  ) : (
                    uniqueCits.map((cid) => {
                      const chunk = citations[cid];
                      const active = highlightedCit === cid;
                      return (
                        <div
                          key={cid}
                          ref={(el) => {
                            citRefs.current[cid] = el;
                          }}
                          className={`rounded-xl border p-3.5 transition ${
                            active
                              ? "border-blue-500 bg-blue-50/70 ring-2 ring-blue-500/20"
                              : "border-slate-200 bg-slate-50/50"
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <span className="font-mono text-[11px] font-bold text-blue-700">{cid}</span>
                            {chunk && (
                              <span className="rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
                                {chunk.corpus} · Tier {chunk.authority_tier}
                              </span>
                            )}
                          </div>
                          {chunk ? (
                            <>
                              <div className="mt-1 text-[11px] text-slate-400">
                                Doc `{chunk.doc_id}` · Page {chunk.page_number} · {chunk.section_ref}
                              </div>
                              <p className="mt-2 text-xs leading-relaxed text-slate-700">{chunk.text}</p>
                            </>
                          ) : (
                            <p className="mt-1.5 text-xs text-rose-600">
                              Citation passage unavailable in corpus cache.
                            </p>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Full 8-Chapter Scroll */}
      {viewMode === "all" && (
        <div className="space-y-4">
          {run.chapters.map((ch) => (
            <div key={ch.chapter_id} className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
                <h3 className="text-base font-bold text-slate-900">
                  {ch.chapter_id} · {ch.draft?.title || ch.title}
                </h3>
                <span className="font-mono text-xs text-slate-500">{ch.status}</span>
              </div>
              {ch.draft ? (
                <div className="mt-3 space-y-2.5">
                  <p className="text-sm text-slate-600">{ch.draft.summary}</p>
                  <ol className="space-y-2">
                    {ch.draft.steps.map((s) => (
                      <li key={s.order} className="rounded-lg bg-slate-50 px-3.5 py-2.5 text-sm text-slate-800">
                        <span className="font-semibold">{s.order}. {s.owner}:</span> {s.action}
                        {s.contact ? <span className="ml-2 font-mono text-xs text-blue-700">({s.contact})</span> : null}
                      </li>
                    ))}
                  </ol>
                </div>
              ) : (
                <p className="mt-2 text-xs text-amber-700">Not drafted.</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
