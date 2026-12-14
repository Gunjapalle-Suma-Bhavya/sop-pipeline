import {
  ArrowRight,
  Building2,
  CheckCircle2,
  FileCheck2,
  Lock,
  Phone,
  Scale,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Stethoscope,
} from "lucide-react";
import type { AuthUser, UsageResponse } from "../types";

interface LandingHomePageProps {
  user: AuthUser | null;
  savedCount: number;
  usage: UsageResponse | null;
  onOpenLogin: () => void;
  onOpenSignup: () => void;
  onEnterWorkspace: () => void;
}

export function LandingHomePage({
  user,
  savedCount,
  usage,
  onOpenLogin,
  onOpenSignup,
  onEnterWorkspace,
}: LandingHomePageProps) {
  return (
    <div className="min-h-screen bg-white text-slate-900">
      {/* Top Navigation */}
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3 sm:px-6 sm:py-3.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-teal-500 shadow-sm shadow-blue-600/20">
              <ShieldCheck className="h-5 w-5 text-white" />
            </div>
            <div className="min-w-0">
              <div className="truncate text-sm font-bold tracking-tight text-slate-900">AegisCampus</div>
              <div className="hidden truncate text-[11px] font-medium text-slate-500 sm:block">
                Campus Safety Governance
              </div>
            </div>
          </div>

          <nav className="hidden items-center gap-7 text-sm font-medium text-slate-600 md:flex">
            <a href="#how-it-works" className="transition hover:text-slate-900">
              How It Works
            </a>
            <a href="#safeguards" className="transition hover:text-slate-900">
              Safety Safeguards
            </a>
            <a href="#helplines" className="transition hover:text-slate-900">
              Helplines
            </a>
          </nav>

          <div className="flex shrink-0 items-center gap-2 sm:gap-2.5">
            {user ? (
              <button
                type="button"
                onClick={onEnterWorkspace}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-blue-700 sm:px-4 sm:text-sm"
              >
                <span className="hidden sm:inline">Open Workspace ({user.full_name.split(" ")[0]})</span>
                <span className="sm:hidden">Workspace</span>
                <ArrowRight className="h-4 w-4" />
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={onOpenLogin}
                  className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 sm:px-4 sm:py-2 sm:text-sm"
                >
                  Log In
                </button>
                <button
                  type="button"
                  onClick={onOpenSignup}
                  className="inline-flex items-center gap-1 rounded-xl bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:bg-blue-700 sm:gap-1.5 sm:px-4 sm:py-2 sm:text-sm"
                >
                  Sign Up
                  <ArrowRight className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <section className="relative overflow-hidden border-b border-slate-100 bg-gradient-to-b from-slate-50/90 via-white to-white">
        <div className="mx-auto grid max-w-6xl grid-cols-1 items-center gap-10 px-4 py-10 sm:px-6 sm:py-16 lg:grid-cols-12 lg:gap-12 lg:py-20">
          <div className="lg:col-span-7">
            <div className="inline-flex max-w-full items-center gap-2 rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-[11px] font-semibold text-blue-700 sm:px-3.5 sm:text-xs">
              <Sparkles className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">MHCA 2017 · Tele-MANAS 14416 · Verified Playbooks</span>
            </div>

            <h1 className="mt-5 text-3xl font-extrabold tracking-tight text-slate-900 sm:text-4xl lg:text-5xl">
              Campus crisis response playbooks,{" "}
              <span className="bg-gradient-to-r from-blue-600 to-teal-500 bg-clip-text text-transparent">
                verified before release.
              </span>
            </h1>

            <p className="mt-4 max-w-2xl text-sm leading-relaxed text-slate-600 sm:mt-5 sm:text-lg">
              Turn national mental health laws and your college&apos;s hostel &amp; clinic procedures
              into an 8-chapter emergency playbook—audited automatically for citations, statutory
              accuracy, and non-coercive safety before counsellor sign-off.
            </p>

            <div className="mt-7 flex flex-col gap-3 sm:mt-8 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3.5">
              {user ? (
                <button
                  type="button"
                  onClick={onEnterWorkspace}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-6 py-3 text-sm font-semibold text-white shadow-md shadow-blue-600/20 transition hover:bg-blue-700 sm:w-auto"
                >
                  Continue to Workspace
                  <ArrowRight className="h-4 w-4" />
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={onOpenSignup}
                    className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-6 py-3 text-sm font-semibold text-white shadow-md shadow-blue-600/20 transition hover:bg-blue-700 sm:w-auto"
                  >
                    Create Account
                    <ArrowRight className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    onClick={onOpenLogin}
                    className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-5 py-3 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 sm:w-auto"
                  >
                    Log In
                  </button>
                  <button
                    type="button"
                    onClick={onEnterWorkspace}
                    className="px-3 py-2 text-center text-sm font-semibold text-slate-500 underline-offset-4 transition hover:text-slate-800 hover:underline sm:text-left"
                  >
                    Continue as Guest
                  </button>
                </>
              )}
            </div>

            <div className="mt-7 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs font-medium text-slate-500 sm:mt-8">
              <span className="inline-flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" /> Zero PII in institutional runs
              </span>
              <span className="inline-flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" /> Printable LaTeX PDF output
              </span>
              <span className="inline-flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" /> {savedCount} saved campus playbooks
              </span>
            </div>
          </div>

          {/* Right Governance Snapshot Card */}
          <div className="lg:col-span-5">
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xl shadow-slate-200/60 sm:p-6">
              <div className="flex items-center justify-between border-b border-slate-100 pb-4">
                <div>
                  <div className="text-xs font-semibold tracking-wider text-slate-400 uppercase">
                    Live Safety Bar
                  </div>
                  <div className="mt-0.5 text-base font-bold text-slate-900">
                    8-Chapter Verification Gate
                  </div>
                </div>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700 ring-1 ring-emerald-200">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Fail-Closed
                </span>
              </div>

              <div className="mt-4 space-y-3">
                {[
                  {
                    label: "CH-02 Legal Rights (MHCA 2017)",
                    status: "Verbatim Locked",
                    badge: "bg-slate-100 text-slate-700",
                  },
                  {
                    label: "CH-05 24x7 Escalation (112 · 14416)",
                    status: "Exact Digits",
                    badge: "bg-slate-100 text-slate-700",
                  },
                  {
                    label: "Campus Hostel & Clinic Rules",
                    status: "Citation Grounded",
                    badge: "bg-blue-50 text-blue-700",
                  },
                  {
                    label: "Counsellor Review & Approval",
                    status: "Human Sign-Off",
                    badge: "bg-emerald-50 text-emerald-700",
                  },
                ].map((row) => (
                  <div
                    key={row.label}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3.5 py-2.5"
                  >
                    <span className="text-xs font-semibold text-slate-800">{row.label}</span>
                    <span className={`shrink-0 rounded-md px-2 py-0.5 text-[11px] font-semibold ${row.badge}`}>
                      {row.status}
                    </span>
                  </div>
                ))}
              </div>

              {usage && (
                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-900 px-4 py-3 text-xs text-slate-200">
                  <span>Total Workspace API Usage</span>
                  <span className="font-mono font-semibold text-teal-300">
                    ₹{usage.project_total_inr.toFixed(2)} ({usage.project_total_calls} calls)
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>
      </section>

      {/* How It Works */}
      <section id="how-it-works" className="mx-auto max-w-6xl px-4 py-12 sm:px-6 sm:py-16">
        <div className="max-w-2xl">
          <div className="text-xs font-bold tracking-wider text-blue-600 uppercase">Workflow</div>
          <h2 className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            From hostel policy docs to a counsellor-approved handbook in three steps
          </h2>
        </div>

        <div className="mt-10 grid grid-cols-1 gap-6 md:grid-cols-3">
          {[
            {
              step: "01",
              icon: Building2,
              title: "Upload Campus Rules",
              desc: "Attach your sanitized hostel, clinic, and warden schedules (PDF, Markdown, YAML, or TXT). PII is scanned and blocked automatically before drafting.",
            },
            {
              step: "02",
              icon: FileCheck2,
              title: "Audit & Auto-Repair",
              desc: "Every chapter is checked against a 100-point rubric, citation grounds, and cross-chapter consistency—with automatic targeted repair if checks fail.",
            },
            {
              step: "03",
              icon: Stethoscope,
              title: "Sign Off & Print PDF",
              desc: "Qualified campus counsellors review passages side-by-side with legal sources, sign off formally, and export a print-ready LaTeX PDF.",
            },
          ].map((item) => (
            <div
              key={item.step}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs transition hover:border-slate-300"
            >
              <div className="flex items-center justify-between">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-600">
                  <item.icon className="h-5 w-5" />
                </div>
                <span className="font-mono text-xs font-bold text-slate-400">STEP {item.step}</span>
              </div>
              <h3 className="mt-4 text-base font-bold text-slate-900">{item.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">{item.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Core Safeguards */}
      <section id="safeguards" className="border-y border-slate-100 bg-slate-50/70 py-12 sm:py-16">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <div className="max-w-2xl">
            <div className="text-xs font-bold tracking-wider text-teal-600 uppercase">Safeguards</div>
            <h2 className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              Engineered to never hallucinate emergency numbers or legal rights
            </h2>
          </div>

          <div className="mt-10 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-4">
            {[
              {
                icon: Scale,
                title: "Statutory Fidelity",
                desc: "MHCA 2017 sections and Supreme Court directives stay locked with SHA-256 verification.",
              },
              {
                icon: Lock,
                title: "Exact Helplines",
                desc: "112 and Tele-MANAS (14416) assemble deterministically without AI paraphrasing.",
              },
              {
                icon: ShieldAlert,
                title: "Coercion Blocked",
                desc: "Clause-level checks block punitive, seclusion, or solitary directives automatically.",
              },
              {
                icon: CheckCircle2,
                title: "Fail-Closed Audits",
                desc: "If an audit check fails or times out, release stays blocked until resolved.",
              },
            ].map((card) => (
              <div key={card.title} className="rounded-2xl border border-slate-200 bg-white p-5">
                <card.icon className="h-5 w-5 text-blue-600" />
                <h3 className="mt-3 text-sm font-bold text-slate-900">{card.title}</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{card.desc}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer id="helplines" className="bg-white py-8 sm:py-10">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 text-xs text-slate-500 sm:px-6">
          <div className="flex items-center gap-2 font-semibold text-slate-700">
            <Phone className="h-4 w-4 text-teal-600" />
            24x7 National Crisis Helplines: Emergency 112 · Tele-MANAS 14416
          </div>
          <div>
            AegisCampus · Draft governance software for qualified campus safety &amp; counselling teams.
          </div>
        </div>
      </footer>
    </div>
  );
}
