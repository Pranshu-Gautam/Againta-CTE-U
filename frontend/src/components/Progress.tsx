"use client";

import { currentActivity, progressSteps } from "@/lib/progress";
import type { SessionResponse } from "@/lib/types";

/**
 * What is happening, as it happens.
 *
 * Every line comes from an action the runtime completed or is executing right
 * now. Nothing here runs on a timer, and nothing is invented to fill silence —
 * if the backend has not said what it is doing, neither do we.
 */
export function Progress({ session }: { session: SessionResponse | null }) {
  const steps = progressSteps(session);

  return (
    <section aria-live="polite" aria-busy="true" className="space-y-5">
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-accent"
        />
        <p className="text-base text-ink">{currentActivity(session)}…</p>
      </div>

      {steps.length > 0 && (
        <ol className="space-y-2.5 border-l border-edge pl-5 text-sm">
          {steps.map((step, index) => (
            <li key={`${step.label}-${index}`} className="relative">
              <span
                aria-hidden="true"
                className={`absolute -left-[1.4rem] top-1.5 h-1.5 w-1.5 rounded-full ${
                  step.done ? "bg-accent" : "bg-ink-faint"
                }`}
              />
              <span className={step.done ? "text-ink" : "text-ink-soft"}>
                {step.label}
              </span>
              {step.detail && <span className="block text-ink-soft">{step.detail}</span>}
            </li>
          ))}
        </ol>
      )}

      <p className="text-sm text-ink-faint">
        This usually takes under a minute. Reading trial criteria closely is the
        slow part.
      </p>
    </section>
  );
}
