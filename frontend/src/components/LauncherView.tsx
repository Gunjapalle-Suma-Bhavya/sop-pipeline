import {
  Building2,
  CheckCircle2,
  FileUp,
  Play,
  Scale,
  ShieldAlert,
  Sparkles,
  Stethoscope,
  X,
} from "lucide-react";
import { useState, type DragEvent } from "react";
import type { MetaResponse, RunSummary } from "../types";

interface LauncherViewProps {
  meta: MetaResponse | null;
  runs: RunSummary[];
  initialName: string;
  isBusy: boolean;
  onLaunch: (params: {
    runId: string;
    provider: string;
    faultScenario?: string;
    files: File[];
  }) => Promise<void>;
  onSelectRun: (runId: string) => void;
}

export function LauncherView({
  meta,
  runs,
  initialName,
  isBusy,
  onLaunch,
  onSelectRun,
}: LauncherViewProps) {
  const readyOpenai = meta?.providers.find((p) => p.id === "openai")?.ready;
  const [runName, setRunName] = useState(initialName);
  const [provider, setProvider] = useState(readyOpenai ? "openai" : "mock");
  const [faultScenario, setFaultScenario] = useState("ok");
  const [files, setFiles] = useState<File[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [showStressTest, setShowStressTest] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sampleRun = runs.find((r) => r.overall_status === "PUBLISHABLE");

  const handleFilesAdded = (incoming: FileList | null) => {
    if (!incoming) return;
    const next = [...files];
    for (const f of Array.from(incoming)) {
      if (!next.some((existing) => existing.name === f.name && existing.size === f.size)) {
        next.push(f);
      }
    }
    setFiles(next);
  };

  const handleDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDragActive(false);
    handleFilesAdded(e.dataTransfer.files);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const trimmed = runName.trim();
    if (!/^[A-Za-z0-9_-]{1,40}$/.test(trimmed)) {
      setError("Playbook name must be 1–40 characters using letters, numbers, hyphens, or underscores.");
      return;
    }
    try {
      await onLaunch({
        runId: trimmed,
        provider,
        faultScenario: provider === "mock" ? faultScenario : undefined,
        files,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to launch playbook.");
    }
  };

  const selectedProvMeta = meta?.providers.find((p) => p.id === provider);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* Compact Hero */}
      <section className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-slate-900 via-blue-950 to-indigo-950 p-5 text-white shadow-xl sm:p-7">
        <div className="pointer-events-none absolute -top-24 -right-24 h-64 w-64 rounded-full bg-teal-400/15 blur-3xl" />
        <div className="relative flex flex-col justify-between gap-4 md:flex-row md:items-center">
          <div className="max-w-2xl">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-[11px] font-semibold tracking-wider text-sky-200 uppercase backdrop-blur">
              <Sparkles className="h-3.5 w-3.5 text-teal-300" />
              Campus Crisis Governance
            </span>
            <h1 className="mt-3 text-xl font-bold tracking-tight text-white sm:text-2xl md:text-3xl">
              Safer Campus Crisis Playbooks, Verified Before Release.
            </h1>
            <p className="mt-2 text-xs leading-relaxed text-slate-300 sm:text-sm">
              Blend Indian statutory mandates (MHCA 2017, SC orders, Tele-MANAS 14416) with your college
              hostel and clinic rules into an audited, printable LaTeX PDF handbook.
            </p>
          </div>
          {sampleRun && (
            <button
              type="button"
              onClick={() => onSelectRun(sampleRun.run_id)}
              className="inline-flex w-full shrink-0 items-center justify-center gap-2 rounded-xl bg-white/10 px-4 py-2.5 text-sm font-semibold text-white ring-1 ring-white/20 backdrop-blur transition hover:bg-white/20 md:w-auto"
            >
              <CheckCircle2 className="h-4 w-4 text-emerald-300" />
              Preview Passing Playbook
            </button>
          )}
        </div>
      </section>

      {/* 4 Clean Value Pillars */}
      <section className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
        {[
          {
            icon: Scale,
            title: "Helplines & Law Locked",
            desc: "112, Tele-MANAS 14416, and MHCA statutory rights assemble deterministically verbatim.",
            accent: "text-blue-600 bg-blue-50 border-blue-100",
          },
          {
            icon: Building2,
            title: "Tailored to Your Campus",
            desc: "Upload hostel rules, clinic hours, and warden directories (PII auto-scanned).",
            accent: "text-teal-600 bg-teal-50 border-teal-100",
          },
          {
            icon: ShieldAlert,
            title: "Fail-Closed Safety Gates",
            desc: "Catches blank fields, coercion, missing citations, or contradictions before review.",
            accent: "text-indigo-600 bg-indigo-50 border-indigo-100",
          },
          {
            icon: Stethoscope,
            title: "Counsellor Approval Gate",
            desc: "Outputs stay in draft until a qualified campus counsellor reviews and signs off.",
            accent: "text-emerald-600 bg-emerald-50 border-emerald-100",
          },
        ].map((card) => (
          <div
            key={card.title}
            className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-slate-300"
          >
            <div className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border ${card.accent}`}>
              <card.icon className="h-4 w-4" />
            </div>
            <h3 className="mt-3 text-sm font-semibold text-slate-900">{card.title}</h3>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">{card.desc}</p>
          </div>
        ))}
      </section>

      {/* Create Playbook Card */}
      <form
        onSubmit={handleSubmit}
        className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6"
      >
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
          <div>
            <h2 className="text-base font-bold text-slate-900 sm:text-lg">Create Your Campus Playbook</h2>
            <p className="text-xs text-slate-500">
              Configure a run below. All 8 chapters draft, audit, and compile into a formatted LaTeX PDF.
            </p>
          </div>
          {selectedProvMeta && (
            <span
              className={`inline-flex max-w-full items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
                selectedProvMeta.ready
                  ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                  : "bg-amber-50 text-amber-700 ring-1 ring-amber-200"
              }`}
            >
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${
                  selectedProvMeta.ready ? "bg-emerald-500" : "bg-amber-500"
                }`}
              />
              <span className="truncate">
                {selectedProvMeta.ready
                  ? `Connected: ${selectedProvMeta.model} (${selectedProvMeta.host})`
                  : `API key needed in .env for ${selectedProvMeta.id}`}
              </span>
            </span>
          )}
        </div>

        {error && (
          <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-medium text-rose-700">
            {error}
          </div>
        )}

        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <div>
            <label className="block text-xs font-semibold text-slate-700">
              1. Playbook Name
            </label>
            <input
              type="text"
              value={runName}
              onChange={(e) => setRunName(e.target.value)}
              maxLength={40}
              placeholder="e.g. campus_handbook_2026"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 focus:outline-none"
            />
            <p className="mt-1 text-[11px] text-slate-400">
              1–40 chars (letters, numbers, hyphens, underscores).
            </p>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-700">
              2. Drafting Engine
            </label>
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 focus:outline-none"
            >
              {(meta?.providers || [
                { id: "mock", label: "Offline Demo (No API key)", ready: true },
                { id: "openai", label: "Live AI (OpenAI-compatible)", ready: false },
              ]).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label} {p.ready ? "" : "(API key missing)"}
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-slate-400">
              CH-02 legal rights &amp; CH-05 contacts always assemble deterministically without LLM drift.
            </p>
          </div>
        </div>

        {/* Drag-and-Drop BYOD Zone */}
        <div className="mt-5">
          <label className="block text-xs font-semibold text-slate-700">
            3. College Hostel or Clinic Rules (Optional · BYOD)
          </label>
          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            className={`mt-1.5 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-6 text-center transition ${
              dragActive
                ? "border-blue-500 bg-blue-50/70"
                : "border-slate-300 bg-slate-50/60 hover:border-slate-400 hover:bg-slate-50"
            }`}
          >
            <FileUp className="h-6 w-6 text-blue-600" />
            <div className="mt-2 text-sm font-semibold text-slate-800">
              Drop college documents here or <span className="text-blue-600 underline">browse files</span>
            </div>
            <div className="mt-1 text-xs text-slate-500">
              Supports PDF, MD, TXT, YAML, JSON (sanitized institutional rules, no personal PII)
            </div>
            <input
              type="file"
              multiple
              accept=".pdf,.md,.txt,.yaml,.yml,.json"
              onChange={(e) => handleFilesAdded(e.target.files)}
              className="hidden"
            />
          </label>

          {files.length > 0 && (
            <div className="mt-2.5 flex flex-wrap gap-2">
              {files.map((f, idx) => (
                <span
                  key={`${f.name}-${idx}`}
                  className="inline-flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-800"
                >
                  {f.name}
                  <button
                    type="button"
                    onClick={() => setFiles(files.filter((_, i) => i !== idx))}
                    className="rounded p-0.5 hover:bg-blue-100"
                    title="Remove file"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Optional Fault Simulation for Mock Mode */}
        {provider === "mock" && (
          <div className="mt-5 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
            <button
              type="button"
              onClick={() => setShowStressTest((prev) => !prev)}
              className="flex w-full items-center justify-between text-left text-xs font-semibold text-slate-700"
            >
              <span>Safety Stress-Test Scenario (Optional · Offline Demo)</span>
              <span className="text-blue-600">{showStressTest ? "Hide" : "Configure"}</span>
            </button>
            {showStressTest && (
              <div className="mt-3">
                <select
                  value={faultScenario}
                  onChange={(e) => setFaultScenario(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
                >
                  {(meta?.mock_scenarios || []).map((sc) => (
                    <option key={sc.id} value={sc.id}>
                      {sc.label} — {sc.description}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
        )}

        <div className="mt-6 flex flex-wrap items-center justify-end gap-3">
          <button
            type="submit"
            disabled={isBusy}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto"
          >
            <Play className="h-4 w-4" />
            {isBusy ? "Running Safety Pipeline…" : "Build & Audit Playbook"}
          </button>
        </div>
      </form>
    </div>
  );
}
