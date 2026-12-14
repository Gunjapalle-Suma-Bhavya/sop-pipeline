import type {
  AuthResponse,
  EvidenceChunk,
  MetaResponse,
  RunDetail,
  RunSummary,
  SignoffRecord,
  UsageResponse,
} from "./types";

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { credentials: "include", ...init });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = String(data.detail);
    } catch {
      // ignore non-json error
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getMe: () => fetchJson<AuthResponse>("/api/auth/me"),
  signup: (payload: {
    full_name: string;
    email: string;
    institution: string;
    role: string;
    password: string;
  }) =>
    fetchJson<AuthResponse>("/api/auth/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  login: (payload: { email: string; password: string }) =>
    fetchJson<AuthResponse>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  logout: () =>
    fetchJson<{ authenticated: boolean }>("/api/auth/logout", {
      method: "POST",
    }),
  getMeta: () => fetchJson<MetaResponse>("/api/meta"),
  getUsage: () => fetchJson<UsageResponse>("/api/usage"),
  listRuns: () => fetchJson<{ runs: RunSummary[] }>("/api/runs"),
  deleteRun: (runId: string) =>
    fetchJson<{ deleted: boolean; run_id: string }>(`/api/runs/${encodeURIComponent(runId)}`, {
      method: "DELETE",
    }),
  getRun: (runId: string) => fetchJson<RunDetail>(`/api/runs/${encodeURIComponent(runId)}`),
  getCitations: (runId: string) =>
    fetchJson<{ run_id: string; citations: Record<string, EvidenceChunk> }>(
      `/api/runs/${encodeURIComponent(runId)}/citations`
    ),
  getTexText: async (runId: string) => {
    const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/tex`);
    if (!res.ok) throw new Error("Failed to load LaTeX source.");
    return res.text();
  },
  launchRun: async (params: {
    action: "run" | "resume" | "repair";
    runId: string;
    provider: string;
    faultScenario?: string;
    repairChapters?: string;
    files?: File[];
  }) => {
    const form = new FormData();
    form.append("action", params.action);
    form.append("run_id", params.runId);
    form.append("provider", params.provider);
    if (params.faultScenario) form.append("fault_scenario", params.faultScenario);
    if (params.repairChapters) form.append("repair_chapters", params.repairChapters);
    for (const file of params.files || []) {
      form.append("files", file);
    }
    return fetchJson<{ job_id: string; run_id: string; status: string }>("/api/runs/launch", {
      method: "POST",
      body: form,
    });
  },
  submitSignoff: (
    runId: string,
    payload: {
      reviewer_name: string;
      reviewer_role: string;
      decision: "APPROVED" | "CHANGES_REQUESTED";
      notes: string;
      checklist_confirmed: boolean;
    }
  ) =>
    fetchJson<{ signoff: SignoffRecord; human_approved_by?: string }>(
      `/api/runs/${encodeURIComponent(runId)}/signoff`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),
};
