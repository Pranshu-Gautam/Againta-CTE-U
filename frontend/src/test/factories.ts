/** Session payloads shaped exactly like the backend returns them. */

import type { SessionResponse, TrialResult } from "@/lib/types";

export const SAFETY =
  "These are candidate matches, not confirmed eligibility. Final eligibility is " +
  "decided by the study team. Please discuss any trial with your doctor.";

export function trial(overrides: Partial<TrialResult> = {}): TrialResult {
  return {
    nct_id: "NCT04512345",
    title: "Extended Endocrine Therapy After Tamoxifen",
    phase: "Phase 3",
    status: "recruiting",
    nearest_location: "Copenhagen, Denmark",
    classification: "LIKELY_ELIGIBLE",
    why_it_may_fit: ["Hormone-receptor-positive disease matches the requirement"],
    why_it_may_not_fit: [],
    needs_confirmation: [],
    registry_url: "https://clinicaltrials.gov/study/NCT04512345",
    synthetic: false,
    requires_clinical_confirmation: true,
    evidence: [],
    ...overrides,
  };
}

export function session(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    session_id: "session_000000000001",
    status: "COMPLETED",
    safety_notice: SAFETY,
    clarification: null,
    understanding: [],
    conflicts: [],
    in_progress: null,
    completed_actions: [],
    results: [],
    other_reviewed: [],
    summary: null,
    failure: null,
    message_count: 1,
    trace: [],
    metrics: null,
    ...overrides,
  };
}
