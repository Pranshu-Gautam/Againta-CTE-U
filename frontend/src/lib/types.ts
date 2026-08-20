/**
 * Mirrors the backend public DTOs in `backend/app/api/schemas.py`.
 *
 * Hand-written rather than generated: the surface is small, and keeping it by
 * hand makes it obvious when the boundary changes. Nothing here exists that the
 * API does not return.
 */

export type TransportStatus =
  | "RUNNING"
  | "WAITING_FOR_USER"
  | "COMPLETED"
  | "PARTIAL"
  | "BUDGET_EXHAUSTED"
  | "FAILED";

export type Classification =
  | "LIKELY_ELIGIBLE"
  | "POSSIBLY_ELIGIBLE"
  | "LIKELY_NOT_ELIGIBLE";

export interface UnderstandingItem {
  concept: string;
  value: string;
  note: string | null;
  needs_confirmation: boolean;
}

export interface ConflictView {
  concept: string;
  description: string;
  values: string[];
}

export interface ClarificationView {
  question: string;
  why_it_matters: string | null;
}

export interface EvidenceView {
  criterion: string;
  criterion_type: string;
  outcome: string;
  reasoning: string;
  materiality: string;
  explanation: string;
  missing_information: string | null;
}

export interface TrialResult {
  nct_id: string;
  title: string;
  phase: string;
  status: string;
  nearest_location: string | null;
  classification: Classification;
  why_it_may_fit: string[];
  why_it_may_not_fit: string[];
  needs_confirmation: string[];
  registry_url: string | null;
  synthetic: boolean;
  requires_clinical_confirmation: boolean;
  evidence: EvidenceView[];
}

export interface TraceEntry {
  step: number;
  action: string;
  decision_summary: string;
  result_summary: string | null;
  duration_ms: number | null;
}

export interface Metrics {
  steps: number;
  searches: number;
  clarifications: number;
  trials_discovered: number;
  trials_inspected: number;
  model_calls: number;
  avoided_model_calls: number;
  duplicates_blocked: number;
  failures: number;
  assessments_invalidated: number;
  elapsed_ms: number;
  inspection_rate: number | null;
}

export interface FailureView {
  category: string;
  message: string;
}

export interface SessionResponse {
  session_id: string;
  status: TransportStatus;
  safety_notice: string;
  clarification: ClarificationView | null;
  understanding: UnderstandingItem[];
  conflicts: ConflictView[];
  in_progress: string | null;
  completed_actions: string[];
  results: TrialResult[];
  other_reviewed: TrialResult[];
  summary: string | null;
  failure: FailureView | null;
  message_count: number;
  trace: TraceEntry[];
  metrics: Metrics | null;
}
