"use client";

import type { SessionResponse } from "@/lib/types";

/**
 * The developer view: what the agent did, and what it cost.
 *
 * Built to answer one question in an interview — *did this thing actually
 * decide anything?* — so the action timeline leads and the efficiency numbers
 * sit right beneath it.
 *
 * Everything shown here comes from the backend developer DTO, which carries no
 * reasoning, no prompts and no provider output. There is nothing to redact
 * because none of it is recorded anywhere in the system.
 */

const ACTION_LABELS: Record<string, string> = {
  SEARCH_TRIALS: "Searched",
  INSPECT_TRIALS: "Inspected",
  ASK_USER: "Asked",
  FINISH: "Finished",
};

export function DemoPanel({ session }: { session: SessionResponse }) {
  const trace = session.trace ?? [];
  const metrics = session.metrics;
  if (!metrics && trace.length === 0) return null;

  return (
    <section aria-labelledby="demo-heading" className="space-y-5">
      <h2
        id="demo-heading"
        className="text-sm font-medium uppercase tracking-wide text-ink-soft"
      >
        How this answer was produced
      </h2>

      {metrics && <Selectivity metrics={metrics} />}
      {trace.length > 0 && <Timeline session={session} />}
      {metrics && <Runtime metrics={metrics} />}
    </section>
  );
}

/**
 * The efficiency claim, made legible.
 *
 * Discovery is cheap and inspection is selective — this is where an evaluator
 * should be able to see that in one glance rather than take it on trust.
 */
function Selectivity({ metrics }: { metrics: NonNullable<SessionResponse["metrics"]> }) {
  const cells = [
    { label: "Discovered", value: metrics.trials_discovered, tone: "text-ink" },
    { label: "Inspected", value: metrics.trials_inspected, tone: "text-accent" },
    { label: "Model calls", value: metrics.model_calls, tone: "text-ink" },
    {
      label: "Calls avoided",
      value: metrics.avoided_model_calls,
      tone: "text-accent",
      hint: "Trials a deterministic check settled, so no model was called",
    },
  ];

  return (
    <div className="card p-5">
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        {cells.map((cell) => (
          <div key={cell.label} title={cell.hint}>
            <dt className="text-xs uppercase tracking-wide text-ink-faint">
              {cell.label}
            </dt>
            <dd className={`mt-0.5 font-serif text-2xl ${cell.tone}`}>{cell.value}</dd>
          </div>
        ))}
      </dl>

      {metrics.inspection_rate !== null && (
        <p className="mt-4 border-t border-edge pt-3 text-sm text-ink-soft">
          {Math.round(metrics.inspection_rate * 100)}% of discovered trials were read
          closely. Discovery is cheap; deep inspection is selective.
        </p>
      )}
    </div>
  );
}

/** The action timeline. A decision history, not a log dump. */
function Timeline({ session }: { session: SessionResponse }) {
  return (
    <div className="card p-5">
      <h3 className="mb-4 text-sm font-medium text-ink">Action timeline</h3>
      <ol className="space-y-4">
        {(session.trace ?? []).map((entry, index) => {
          const rejected = (entry.result_summary ?? "").startsWith(
            "That action was rejected",
          );
          return (
            <li key={`${entry.step}-${index}`} className="flex gap-3">
              <span className="mt-0.5 font-mono text-xs text-ink-faint">
                {String(entry.step).padStart(2, "0")}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${
                      rejected
                        ? "bg-alert-soft text-alert line-through"
                        : "bg-accent-soft text-accent"
                    }`}
                  >
                    {ACTION_LABELS[entry.action] ?? entry.action}
                  </span>
                  {entry.duration_ms !== null && (
                    <span className="font-mono text-[11px] text-ink-faint">
                      {(entry.duration_ms / 1000).toFixed(1)}s
                    </span>
                  )}
                  {rejected && (
                    <span className="text-[11px] uppercase tracking-wide text-alert">
                      blocked by runtime
                    </span>
                  )}
                </div>
                <p className="mt-1 text-sm text-ink">{entry.decision_summary}</p>
                {entry.result_summary && (
                  <p className="mt-0.5 text-sm text-ink-soft">{entry.result_summary}</p>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function Runtime({ metrics }: { metrics: NonNullable<SessionResponse["metrics"]> }) {
  const rows: [string, string | number][] = [
    ["Steps", metrics.steps],
    ["Searches", metrics.searches],
    ["Questions asked", metrics.clarifications],
    ["Duplicate actions blocked", metrics.duplicates_blocked],
    ["Assessments invalidated", metrics.assessments_invalidated],
    ["Failures handled", metrics.failures],
    ["Elapsed", `${(metrics.elapsed_ms / 1000).toFixed(1)}s`],
  ];

  return (
    <div className="card p-5">
      <h3 className="mb-3 text-sm font-medium text-ink">Runtime</h3>
      <dl className="grid gap-x-8 gap-y-1.5 text-sm sm:grid-cols-2">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-ink-soft">{label}</dt>
            <dd className="font-mono text-ink">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
