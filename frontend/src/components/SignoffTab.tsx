import { CheckCircle2, Lock, Stethoscope } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import type { AuthUser, RunDetail } from "../types";

interface SignoffTabProps {
  run: RunDetail;
  user: AuthUser | null;
  onSignoffSaved: () => Promise<void>;
}

export function SignoffTab({ run, user, onSignoffSaved }: SignoffTabProps) {
  const isPublishable = run.manifest?.overall_status === "PUBLISHABLE";
  const [reviewerName, setReviewerName] = useState(
    run.signoff?.reviewer_name || user?.full_name || ""
  );
  const [reviewerRole, setReviewerRole] = useState(
    run.signoff?.reviewer_role || user?.role || "Campus Counsellor"
  );
  const [decision, setDecision] = useState<"APPROVED" | "CHANGES_REQUESTED">(
    run.signoff?.decision || "APPROVED"
  );
  const [notes, setNotes] = useState(run.signoff?.notes || "");
  const [check1, setCheck1] = useState(Boolean(run.signoff?.checklist_confirmed));
  const [check2, setCheck2] = useState(Boolean(run.signoff?.checklist_confirmed));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    if (!check1 || !check2) {
      setError("Please confirm both safety review checkboxes before submitting.");
      return;
    }
    setSubmitting(true);
    try {
      await api.submitSignoff(run.run_id, {
        reviewer_name: reviewerName,
        reviewer_role: reviewerRole,
        decision,
        notes,
        checklist_confirmed: true,
      });
      setSuccessMsg("Sign-off recorded and embedded into the compiled PDF.");
      await onSignoffSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to record sign-off.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      {run.signoff && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4">
          <div className="flex items-center gap-2 text-sm font-bold text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
            Recorded Decision: {run.signoff.decision}
          </div>
          <div className="mt-1 text-xs text-emerald-800">
            Reviewed by {run.signoff.reviewer_name} ({run.signoff.reviewer_role}) at{" "}
            {run.signoff.recorded_at}
          </div>
          {run.signoff.notes && (
            <div className="mt-2 rounded bg-white/70 px-3 py-2 text-xs text-emerald-950">
              {run.signoff.notes}
            </div>
          )}
        </div>
      )}

      {!isPublishable ? (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-6 text-center">
          <Lock className="mx-auto h-7 w-7 text-rose-500" />
          <h3 className="mt-2 text-base font-bold text-rose-900">Counsellor Sign-Off Locked</h3>
          <p className="mt-1 text-xs text-rose-700">
            All 8 chapters must reach ACCEPTED|PASS and overall status must be PUBLISHABLE before human
            approval can be recorded. Repair failing chapters in Tab 1 first.
          </p>
        </div>
      ) : (
        <form
          onSubmit={handleSubmit}
          className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs sm:p-6"
        >
          <div className="flex items-center gap-2.5 border-b border-slate-100 pb-4">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
              <Stethoscope className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-slate-900">Mandatory Human Counsellor Sign-Off</h3>
              <p className="text-xs text-slate-500">
                Records approval into human_signoff.json and updates the downloadable PDF.
              </p>
            </div>
          </div>

          {error && (
            <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-700">
              {error}
            </div>
          )}
          {successMsg && (
            <div className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-700">
              {successMsg}
            </div>
          )}

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-semibold text-slate-700">Reviewer Name</label>
              <input
                type="text"
                required
                value={reviewerName}
                onChange={(e) => setReviewerName(e.target.value)}
                placeholder="Dr. A. Rao"
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-700">Role / Title</label>
              <input
                type="text"
                required
                value={reviewerRole}
                onChange={(e) => setReviewerRole(e.target.value)}
                placeholder="Chief Campus Counsellor"
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="mt-4">
            <label className="block text-xs font-semibold text-slate-700">Decision</label>
            <div className="mt-1.5 flex flex-col gap-2.5 sm:flex-row sm:gap-3">
              {(["APPROVED", "CHANGES_REQUESTED"] as const).map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => setDecision(opt)}
                  className={`flex-1 rounded-xl border px-3 py-2 text-xs font-semibold transition ${
                    decision === opt
                      ? opt === "APPROVED"
                        ? "border-emerald-500 bg-emerald-50 text-emerald-800"
                        : "border-amber-500 bg-amber-50 text-amber-800"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  {opt === "APPROVED" ? "Approve for Campus Rollout" : "Request Revisions"}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-4 space-y-2 rounded-xl bg-slate-50 p-3.5 text-xs text-slate-700">
            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={check1}
                onChange={(e) => setCheck1(e.target.checked)}
                className="mt-0.5 rounded border-slate-300 text-blue-600"
              />
              <span>
                I verified emergency helplines (112, Tele-MANAS 14416) and campus clinic extensions match
                current campus duty rosters.
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={check2}
                onChange={(e) => setCheck2(e.target.checked)}
                className="mt-0.5 rounded border-slate-300 text-blue-600"
              />
              <span>
                I confirmed all steps follow MHCA 2017 non-punitive care rules with zero coercive or
                seclusion instructions.
              </span>
            </label>
          </div>

          <div className="mt-4">
            <label className="block text-xs font-semibold text-slate-700">Review Notes (Optional)</label>
            <textarea
              rows={3}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Observations, shift handoff updates, or revision requests…"
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
            />
          </div>

          <div className="mt-5 flex justify-end">
            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-xl bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:bg-emerald-700 disabled:opacity-50 sm:w-auto"
            >
              {submitting ? "Saving Sign-Off…" : "Record Counsellor Sign-Off"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
