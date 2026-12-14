import {
  Activity,
  BookOpen,
  Coins,
  Download,
  Loader2,
  Menu,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Stethoscope,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { AuditTraceTab } from "./components/AuditTraceTab";
import { AuthView } from "./components/AuthView";
import { LandingHomePage } from "./components/LandingHomePage";
import { LauncherView } from "./components/LauncherView";
import { ReaderTab } from "./components/ReaderTab";
import { ScorecardTab } from "./components/ScorecardTab";
import { Sidebar } from "./components/Sidebar";
import { SignoffTab } from "./components/SignoffTab";
import type { AuthUser, MetaResponse, RunDetail, RunEvent, RunSummary, UsageResponse } from "./types";

type ActiveTab = "scorecard" | "reader" | "audit" | "signoff";
type ScreenView = "home" | "login" | "signup" | "workspace";

interface LiveJobState {
  jobId: string;
  runId: string;
  action: string;
  events: RunEvent[];
  chapterStates: Record<string, string>;
  error: string | null;
}

export default function App() {
  const [screen, setScreen] = useState<ScreenView>("home");
  const [authReady, setAuthReady] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [usage, setUsage] = useState<UsageResponse | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<RunDetail | null>(null);
  const [activeTab, setActiveTab] = useState<ActiveTab>("scorecard");
  const [readerChapterId, setReaderChapterId] = useState<string | undefined>(undefined);
  const [liveJob, setLiveJob] = useState<LiveJobState | null>(null);
  const [loadingRun, setLoadingRun] = useState(false);

  const refreshGlobals = useCallback(async () => {
    const [m, u, r] = await Promise.all([api.getMeta(), api.getUsage(), api.listRuns()]);
    setMeta(m);
    setUsage(u);
    setRuns(r.runs);
  }, []);

  const loadRunDetail = useCallback(async (runId: string) => {
    setLoadingRun(true);
    try {
      const detail = await api.getRun(runId);
      setRunDetail(detail);
    } finally {
      setLoadingRun(false);
    }
  }, []);

  useEffect(() => {
    Promise.all([api.getMe().catch(() => ({ authenticated: false, user: null })), refreshGlobals()])
      .then(([me]) => {
        if (me.authenticated && me.user) {
          setUser(me.user);
          setScreen("workspace");
        }
      })
      .finally(() => setAuthReady(true));
  }, [refreshGlobals]);

  useEffect(() => {
    if (selectedRunId) {
      loadRunDetail(selectedRunId).catch(console.error);
    } else {
      setRunDetail(null);
    }
  }, [selectedRunId, loadRunDetail]);

  const startJobWithStream = async (params: {
    action: "run" | "resume" | "repair";
    runId: string;
    provider: string;
    faultScenario?: string;
    repairChapters?: string;
    files?: File[];
  }) => {
    const res = await api.launchRun(params);
    setLiveJob({
      jobId: res.job_id,
      runId: res.run_id,
      action: params.action,
      events: [],
      chapterStates: {},
      error: null,
    });

    const es = new EventSource(`/api/jobs/${encodeURIComponent(res.job_id)}/stream`);
    es.onmessage = async (msg) => {
      try {
        const payload = JSON.parse(msg.data);
        if (payload.type === "event" && payload.event) {
          const ev: RunEvent = payload.event;
          setLiveJob((prev) => {
            if (!prev) return prev;
            const nextChapters = { ...prev.chapterStates };
            if (ev.chapter_id) {
              nextChapters[String(ev.chapter_id)] = String(ev.status || ev.event);
            }
            return {
              ...prev,
              events: [...prev.events.slice(-40), ev],
              chapterStates: nextChapters,
            };
          });
        } else if (payload.type === "completed" || payload.type === "failed") {
          es.close();
          await refreshGlobals();
          setSelectedRunId(res.run_id);
          await loadRunDetail(res.run_id);
          if (payload.type === "failed" && payload.error) {
            setLiveJob((prev) => (prev ? { ...prev, error: String(payload.error) } : null));
          } else {
            setLiveJob(null);
          }
        }
      } catch {
        // ignore parse errors
      }
    };
    es.onerror = async () => {
      es.close();
      await refreshGlobals();
      setSelectedRunId(res.run_id);
      setLiveJob(null);
    };
  };

  const handleLogout = async () => {
    await api.logout().catch(() => undefined);
    setUser(null);
    setSelectedRunId(null);
    setScreen("home");
  };

  const handleDeleteRun = async (runId: string) => {
    await api.deleteRun(runId);
    if (selectedRunId === runId) {
      setSelectedRunId(null);
      setRunDetail(null);
      setActiveTab("scorecard");
    }
    await refreshGlobals();
  };

  const handleNewPlaybook = () => {
    setSelectedRunId(null);
    setActiveTab("scorecard");
    setReaderChapterId(undefined);
  };

  const nextDefaultRunName = (() => {
    const existing = new Set(runs.map((r) => r.run_id));
    let idx = 1;
    while (existing.has(`campus_playbook_${idx}`)) idx += 1;
    return `campus_playbook_${idx}`;
  })();

  if (!authReady) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">
        <Loader2 className="mr-2 h-5 w-5 animate-spin text-blue-600" />
        Loading AegisCampus…
      </div>
    );
  }

  if (screen === "home") {
    return (
      <LandingHomePage
        user={user}
        savedCount={runs.length}
        usage={usage}
        onOpenLogin={() => setScreen("login")}
        onOpenSignup={() => setScreen("signup")}
        onEnterWorkspace={() => setScreen("workspace")}
      />
    );
  }

  if (screen === "login" || screen === "signup") {
    return (
      <AuthView
        key={screen}
        initialMode={screen}
        onBackHome={() => setScreen("home")}
        onSuccess={(authenticatedUser) => {
          setUser(authenticatedUser);
          setScreen("workspace");
        }}
      />
    );
  }

  const isBusy = Boolean(liveJob && !liveJob.error);
  const activeOverall = runDetail?.manifest?.overall_status;
  const approvedBy = runDetail?.manifest?.human_approved_by;

  return (
    <div className="flex min-h-screen overflow-x-hidden bg-slate-50 text-slate-900 lg:h-screen lg:overflow-hidden">
      <Sidebar
        runs={runs}
        selectedRunId={selectedRunId}
        user={user}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        onSelectRun={(id) => {
          setSelectedRunId(id);
          setActiveTab("scorecard");
          setReaderChapterId(undefined);
          setLiveJob(null);
        }}
        onDeleteRun={handleDeleteRun}
        onNewPlaybook={handleNewPlaybook}
        onGoHome={() => setScreen("home")}
        onOpenLogin={() => setScreen("login")}
        onLogout={handleLogout}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-x-hidden lg:overflow-hidden">
        {/* Sticky Responsive Header Bar */}
        <header className="sticky top-0 z-30 flex shrink-0 flex-col gap-2.5 border-b border-slate-200 bg-white px-4 py-3 sm:px-6 sm:py-3.5 xl:flex-row xl:items-center xl:justify-between">
          <div className="flex min-w-0 items-center justify-between gap-2.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <button
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 lg:hidden"
                aria-label="Open navigation menu"
              >
                <Menu className="h-4 w-4" />
              </button>
              <h2 className="truncate text-sm font-bold text-slate-900 sm:text-base">
                {runDetail ? runDetail.display_name : "Create Campus Playbook"}
              </h2>
              {runDetail && (
                <span
                  className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold sm:text-xs ${
                    activeOverall === "PUBLISHABLE" && approvedBy
                      ? "bg-emerald-100 text-emerald-800"
                      : activeOverall === "PUBLISHABLE"
                      ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                      : activeOverall === "BLOCKED" || activeOverall === "STATIC_ERROR"
                      ? "bg-rose-50 text-rose-700 ring-1 ring-rose-200"
                      : "bg-amber-50 text-amber-800 ring-1 ring-amber-200"
                  }`}
                >
                  {activeOverall === "PUBLISHABLE" && approvedBy
                    ? "Approved"
                    : activeOverall || "DRAFT"}
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Live Credits Pill */}
            <div className="inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-[11px] font-medium text-slate-700 sm:rounded-full sm:text-xs">
              <Coins className="h-3.5 w-3.5 shrink-0 text-amber-500" />
              {runDetail ? (
                <span className="truncate sm:whitespace-normal">
                  Playbook:{" "}
                  <strong className="font-mono">
                    {runDetail.usage_inr !== null ? `₹${runDetail.usage_inr.toFixed(2)}` : "N/A"}
                  </strong>{" "}
                  ({runDetail.api_calls}) · Total:{" "}
                  <strong className="font-mono">
                    ₹{(usage?.project_total_inr ?? 0).toFixed(2)}
                  </strong>
                </span>
              ) : (
                <span>
                  Project Credits:{" "}
                  <strong className="font-mono">
                    ₹{(usage?.project_total_inr ?? 0).toFixed(2)}
                  </strong>{" "}
                  ({usage?.project_total_calls ?? 0} calls)
                </span>
              )}
            </div>

            {runDetail && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() =>
                    startJobWithStream({
                      action: "resume",
                      runId: runDetail.run_id,
                      provider: runDetail.manifest?.provider || "mock",
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 sm:px-3"
                >
                  <RefreshCw className="h-3.5 w-3.5" /> Resume
                </button>
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() =>
                    startJobWithStream({
                      action: "run",
                      runId: runDetail.run_id,
                      provider: runDetail.manifest?.provider || "mock",
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 sm:px-3"
                >
                  <RotateCcw className="h-3.5 w-3.5" /> Re-run
                </button>
                {runDetail.has_pdf && (
                  <a
                    href={`/api/runs/${encodeURIComponent(runDetail.run_id)}/pdf?download=1`}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
                  >
                    <Download className="h-3.5 w-3.5" /> PDF
                  </a>
                )}
              </div>
            )}
          </div>
        </header>

        {/* Main Scrollable Canvas */}
        <main className="flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
          {/* Live SSE Progress Banner */}
          {liveJob && (
            <div
              className={`mx-auto mb-5 max-w-5xl rounded-2xl border p-4 shadow-sm ${
                liveJob.error
                  ? "border-rose-200 bg-rose-50"
                  : "border-blue-200 bg-blue-50/70"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-bold text-slate-900 sm:text-sm">
                  {!liveJob.error && <Loader2 className="h-4 w-4 shrink-0 animate-spin text-blue-600" />}
                  <span className="break-words">
                    {liveJob.error
                      ? `Run failed (${liveJob.runId}): ${liveJob.error}`
                      : `Executing ${liveJob.action} on "${liveJob.runId}"…`}
                  </span>
                </div>
                <span className="font-mono text-xs text-slate-500">
                  {liveJob.events.length} live events
                </span>
              </div>
              {!liveJob.error && (
                <div className="mt-3 flex flex-wrap gap-1.5 sm:gap-2">
                  {(meta?.chapters || []).map((ch) => {
                    const st = liveJob.chapterStates[ch.id];
                    return (
                      <span
                        key={ch.id}
                        className={`rounded-lg px-2 py-1 font-mono text-[11px] font-semibold ${
                          st === "ACCEPTED|PASS"
                            ? "bg-emerald-100 text-emerald-800"
                            : st?.includes("FAIL")
                            ? "bg-rose-100 text-rose-800"
                            : st
                            ? "bg-blue-100 text-blue-800"
                            : "bg-white/80 text-slate-500 ring-1 ring-slate-200"
                        }`}
                      >
                        {ch.id} {st ? `· ${st}` : ""}
                      </span>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {selectedRunId === null ? (
            <LauncherView
              meta={meta}
              runs={runs}
              initialName={nextDefaultRunName}
              isBusy={isBusy}
              onLaunch={(p) => startJobWithStream({ action: "run", ...p })}
              onSelectRun={(id) => {
                setSelectedRunId(id);
                setActiveTab("scorecard");
              }}
            />
          ) : loadingRun && !runDetail ? (
            <div className="flex h-64 items-center justify-center text-sm text-slate-500">
              <Loader2 className="mr-2 h-5 w-5 animate-spin text-blue-600" />
              Loading playbook…
            </div>
          ) : runDetail ? (
            <div className="mx-auto max-w-6xl space-y-5">
              {/* Responsive 4-Tab Bar */}
              <nav className="grid grid-cols-2 gap-2 border-b border-slate-200 pb-3 sm:flex sm:flex-wrap">
                {[
                  { id: "scorecard", label: "Safety Scorecard", icon: ShieldCheck },
                  { id: "reader", label: "Playbook & Sources", icon: BookOpen },
                  { id: "audit", label: "Checks & Repairs", icon: Activity },
                  { id: "signoff", label: "Counsellor Sign-Off", icon: Stethoscope },
                ].map((tab) => {
                  const active = activeTab === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveTab(tab.id as ActiveTab)}
                      className={`inline-flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold transition sm:justify-start sm:px-4 sm:text-sm ${
                        active
                          ? "bg-slate-900 text-white shadow-xs"
                          : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50 hover:text-slate-900"
                      }`}
                    >
                      <tab.icon className="h-4 w-4 shrink-0" />
                      <span className="truncate">{tab.label}</span>
                    </button>
                  );
                })}
              </nav>

              {activeTab === "scorecard" && (
                <ScorecardTab
                  run={runDetail}
                  isBusy={isBusy}
                  onRepairChapter={(cid) =>
                    startJobWithStream({
                      action: "repair",
                      runId: runDetail.run_id,
                      provider: runDetail.manifest?.provider || "mock",
                      repairChapters: cid,
                    })
                  }
                  onOpenChapterInReader={(cid) => {
                    setReaderChapterId(cid);
                    setActiveTab("reader");
                  }}
                />
              )}
              {activeTab === "reader" && (
                <ReaderTab run={runDetail} initialChapterId={readerChapterId} />
              )}
              {activeTab === "audit" && <AuditTraceTab run={runDetail} />}
              {activeTab === "signoff" && (
                <SignoffTab
                  run={runDetail}
                  user={user}
                  onSignoffSaved={async () => {
                    await refreshGlobals();
                    await loadRunDetail(runDetail.run_id);
                  }}
                />
              )}
            </div>
          ) : null}

          <footer className="mx-auto mt-10 max-w-6xl border-t border-slate-200 pt-4 text-center text-xs text-slate-400">
            {meta?.safety_banner ||
              "Draft for human counsellor review. Synthetic institutional data only. Not for standalone emergency use (Call 112 or Tele-MANAS 14416)."}
          </footer>
        </main>
      </div>
    </div>
  );
}
