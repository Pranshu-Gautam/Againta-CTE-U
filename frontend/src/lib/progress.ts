/**
 * Turning runtime state into something honest to show while waiting.
 *
 * Every line here is derived from an action the backend actually took or is
 * taking right now. There is no rotating list of reassuring phrases: if the
 * runtime has not told us what it is doing, we say "Working" and nothing more.
 */

import type { SessionResponse, TraceEntry } from "./types";

const IN_FLIGHT: Record<string, string> = {
  SEARCH_TRIALS: "Searching recruiting trials",
  INSPECT_TRIALS: "Reading eligibility criteria",
  ASK_USER: "Preparing a question",
  FINISH: "Preparing your results",
};

const COMPLETED: Record<string, string> = {
  SEARCH_TRIALS: "Searched recruiting trials",
  INSPECT_TRIALS: "Reviewed selected trials",
  ASK_USER: "Asked a question",
  FINISH: "Prepared results",
};

export interface ProgressStep {
  label: string;
  detail: string | null;
  done: boolean;
}

/**
 * The actions that have completed.
 *
 * Built from `completed_actions`, which patient mode receives, rather than from
 * the trace, which it does not. Rendered review caught this: gating progress on
 * the developer trace meant a patient watched a spinner with no steps beneath
 * it for the whole run.
 *
 * Detail lines come from the trace when it is present, so developer mode gains
 * the result summaries without patient mode needing them.
 *
 * The action in flight is deliberately excluded: `currentActivity` names it in
 * the header, and listing it twice put the same sentence on screen twice.
 */
export function progressSteps(session: SessionResponse | null): ProgressStep[] {
  if (!session) return [];

  // Tolerate a field the API did not send. A schema drift between a running
  // backend and a newer frontend should degrade the progress list, not take
  // down the whole page -- which is exactly what an unguarded `.map` did.
  const trace = session.trace ?? [];
  const completed = session.completed_actions ?? [];

  const details = new Map<number, string | null>(
    trace.map((entry: TraceEntry, index) => [index, entry.result_summary]),
  );

  return completed.map((action, index) => ({
    label: COMPLETED[action] ?? action,
    detail: details.get(index) ?? null,
    done: true,
  }));
}

/** One line for the header while a run is in flight. */
export function currentActivity(session: SessionResponse | null): string {
  if (session?.in_progress) {
    return IN_FLIGHT[session.in_progress] ?? "Working";
  }
  if (session?.trace.length) {
    return "Deciding what to do next";
  }
  return "Reading what you told us";
}
