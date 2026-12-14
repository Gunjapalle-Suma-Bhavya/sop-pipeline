export interface ProviderOption {
  id: string;
  label: string;
  model: string;
  host: string;
  ready: boolean;
}

export interface ChapterMeta {
  id: string;
  title: string;
  chapter_type: string;
  dependencies: string[];
  is_static: boolean;
}

export interface MockScenarioMeta {
  id: string;
  label: string;
  description: string;
}

export interface MetaResponse {
  providers: ProviderOption[];
  chapters: ChapterMeta[];
  mock_scenarios: MockScenarioMeta[];
  allowed_byod_extensions: string[];
  safety_banner: string;
}

export interface UsageResponse {
  usd_to_inr: number;
  project_total_inr: number;
  project_total_calls: number;
}

export interface RunSummary {
  run_id: string;
  display_name: string;
  overall_status: string;
  passed_count: number;
  total_count: number;
  effective_publishable_score: number;
  diagnostic_only_mean: number | null;
  min_chapter_score: number | null;
  provider: string;
  model: string;
  usage_inr: number | null;
  api_calls: number;
  human_approved_by: string | null;
  college_docs_count: number;
  is_example: boolean;
  has_pdf: boolean;
  updated_at: number;
}

export interface StepItem {
  order: number;
  owner: string;
  action: string;
  sla_minutes: number | null;
  contact: string | null;
  evidence_ids: string[];
}

export interface ChapterDraft {
  id: string;
  title: string;
  summary: string;
  steps: StepItem[];
  prohibited_actions: string[];
  static_sha256: string | null;
  provisional: boolean;
}

export interface RubricCriterion {
  parameter: string;
  weight: number;
  anchor_fraction: number;
  score: number;
  rationale: string;
}

export interface ChapterAudit {
  chapter_id: string;
  status: string;
  rubric: Record<string, RubricCriterion | number> | null;
  hard_fail_gates: string[];
  errors: string[];
  findings: string[];
  scored: boolean;
}

export interface AttemptRecord {
  attempt_number: number;
  kind: string;
  raw_output: string;
  errors: string[];
  repaired_fields: string[];
}

export interface ChapterDetail {
  chapter_id: string;
  title: string;
  is_static: boolean;
  status: string;
  score: number | null;
  hard_fail_gates: string[];
  plain_errors: string[];
  draft: ChapterDraft | null;
  audit: ChapterAudit | null;
  attempts: AttemptRecord[];
  evidence_ids: string[];
  provisional: boolean;
}

export interface RunEvent {
  ts?: string;
  event: string;
  chapter_id?: string;
  status?: string;
  detail?: string;
  [key: string]: unknown;
}

export interface SignoffRecord {
  run_id: string;
  reviewer_name: string;
  reviewer_role: string;
  decision: "APPROVED" | "CHANGES_REQUESTED";
  notes: string;
  checklist_confirmed: boolean;
  recorded_at: string;
}

export interface AuthUser {
  id: number;
  full_name: string;
  email: string;
  institution: string;
  role: string;
  created_at: string;
}

export interface AuthResponse {
  authenticated: boolean;
  user: AuthUser | null;
}

export interface RunDetail {
  run_id: string;
  display_name: string;
  manifest: {
    run_id: string;
    provider: string;
    model: string;
    overall_status: string;
    effective_publishable_score: number;
    diagnostic_only_mean: number | null;
    min_chapter_score: number | null;
    active_hard_fail_gates: string[];
    block_reasons: string[];
    consistency_conflicts: string[];
    college_docs_hashes: Record<string, string>;
    human_approved_by?: string | null;
    usage_summary?: Record<string, unknown>;
  } | null;
  chapters: ChapterDetail[];
  signoff: SignoffRecord | null;
  events: RunEvent[];
  usage_inr: number | null;
  api_calls: number;
  has_pdf: boolean;
  has_tex: boolean;
  has_md: boolean;
  uploaded_docs: string[];
}

export interface EvidenceChunk {
  chunk_id: string;
  doc_id: string;
  corpus: string;
  authority_tier: number;
  jurisdiction: string;
  effective_date: string;
  status: string;
  page_number: number;
  section_ref: string;
  source_url: string;
  text: string;
}
