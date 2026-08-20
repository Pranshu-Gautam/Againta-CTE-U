"use client";

import { useState } from "react";

import type { SessionResponse } from "@/lib/types";

import { TrialCard } from "./TrialCard";

/**
 * The answer, including the answers nobody wants.
 *
 * Empty, partial and failed are first-class outcomes here, not error states
 * bolted on. The distinction that matters most: a search that found nothing and
 * a search that could not run must never look the same, because one is
 * information about the patient and the other is information about us.
 */
export function Results({
  session,
  developer,
}: {
  session: SessionResponse;
  developer: boolean;
}) {
  const results = session.results ?? [];
  const otherReviewed = session.other_reviewed ?? [];
  const { status, failure } = session;

  return (
    <section aria-labelledby="results-heading" className="space-y-6">
      <h2 id="results-heading" className="sr-only">
        Results
      </h2>

      {status === "FAILED" && failure ? (
        <ServiceProblem message={failure.message} />
      ) : (
        <>
          {(status === "PARTIAL" || status === "BUDGET_EXHAUSTED") && failure && (
            <PartialNotice message={failure.message} />
          )}

          {results.length > 0 ? (
            <div className="space-y-4">
              <p className="text-sm text-ink-soft">
                {results.length === 1
                  ? "1 trial to discuss with your doctor"
                  : `${results.length} trials to discuss with your doctor`}
              </p>
              {results.map((trial) => (
                <TrialCard key={trial.nct_id} trial={trial} developer={developer} />
              ))}
            </div>
          ) : (
            <NothingFound />
          )}
        </>
      )}

      {otherReviewed.length > 0 && (
        <OtherReviewed count={otherReviewed.length}>
          {otherReviewed.map((trial) => (
            <TrialCard key={trial.nct_id} trial={trial} developer={developer} />
          ))}
        </OtherReviewed>
      )}
    </section>
  );
}

/**
 * No strong candidate *in this search*.
 *
 * Carefully not: no trials exist, no options exist, or stop looking. The
 * registry holds hundreds of thousands of studies and this searched a slice of
 * them under one set of constraints.
 */
function NothingFound() {
  return (
    <div className="card p-6">
      <h3 className="font-serif text-lg text-ink">
        No strong candidates in this search
      </h3>
      <p className="mt-2 text-sm leading-relaxed text-ink-soft">
        We did not find a recruiting trial that clearly fits what you have told us
        so far. That is not the same as there being nothing available — the
        registry is large, new studies open regularly, and eligibility often turns
        on details a search cannot see.
      </p>
      <p className="mt-3 text-sm leading-relaxed text-ink-soft">
        Adding more detail below may help. Your doctor or treatment centre can
        also check for studies that are not listed the way we searched.
      </p>
    </div>
  );
}

function PartialNotice({ message }: { message: string }) {
  return (
    <div
      role="status"
      className="rounded-lg border border-caution/30 bg-caution-soft px-4 py-3"
    >
      <p className="text-sm font-medium text-caution">The search ended early</p>
      <p className="mt-1 text-sm text-ink-soft">{message}</p>
    </div>
  );
}

function ServiceProblem({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded-lg border border-alert/30 bg-alert-soft px-4 py-4">
      <p className="text-sm font-medium text-alert">We could not finish the search</p>
      <p className="mt-1 text-sm text-ink-soft">{message}</p>
      <p className="mt-2 text-sm text-ink-soft">
        This is a problem on our side, not a result about your situation.
      </p>
    </div>
  );
}

function OtherReviewed({
  count,
  children,
}: {
  count: number;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);

  return (
    <div className="border-t border-edge pt-5">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="text-sm text-ink-soft underline underline-offset-4 hover:text-ink"
      >
        {open ? "Hide" : "Show"} {count} other trial{count === 1 ? "" : "s"} we reviewed
      </button>
      {open && <div className="mt-4 space-y-4">{children}</div>}
    </div>
  );
}
