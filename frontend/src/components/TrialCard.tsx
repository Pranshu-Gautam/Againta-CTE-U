import type { Classification, TrialResult } from "@/lib/types";

/**
 * One candidate trial.
 *
 * Every line of content comes from the backend renderer. The frontend adds
 * layout and nothing else — no rephrasing of clinical text, no derived claims,
 * and no score. A number here would imply a precision the evidence does not
 * support, so the label is words and the reasoning is evidence.
 */

const LABELS: Record<Classification, { text: string; className: string }> = {
  LIKELY_ELIGIBLE: {
    text: "Likely eligible",
    className: "bg-accent-soft text-accent border-accent/30",
  },
  POSSIBLY_ELIGIBLE: {
    text: "Possibly eligible",
    className: "bg-caution-soft text-caution border-caution/30",
  },
  LIKELY_NOT_ELIGIBLE: {
    text: "Likely not eligible",
    className: "bg-paper-sunken text-ink-soft border-edge",
  },
};

export function TrialCard({
  trial,
  developer = false,
}: {
  trial: TrialResult;
  developer?: boolean;
}) {
  const label = LABELS[trial.classification];

  return (
    <article className="card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <span
          className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${label.className}`}
        >
          {label.text}
        </span>
        <span className="flex items-center gap-2 font-mono text-xs text-ink-faint">
          {trial.synthetic && (
            <span className="rounded bg-paper-sunken px-1.5 py-0.5">synthetic</span>
          )}
          {trial.nct_id}
        </span>
      </div>

      <h3 className="mt-3 font-serif text-lg leading-snug text-ink">{trial.title}</h3>

      <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm text-ink-soft">
        <div className="flex gap-1.5">
          <dt className="text-ink-faint">Status</dt>
          <dd>{trial.status}</dd>
        </div>
        <div className="flex gap-1.5">
          <dt className="text-ink-faint">Phase</dt>
          <dd>{trial.phase}</dd>
        </div>
        {trial.nearest_location && (
          <div className="flex gap-1.5">
            <dt className="text-ink-faint">Location</dt>
            <dd>{trial.nearest_location}</dd>
          </div>
        )}
      </dl>

      {(trial.why_it_may_fit ?? []).length > 0 && (
        <div className="mt-4">
          <p className="text-sm font-medium text-ink">Why this may fit</p>
          <ul className="mt-1.5 space-y-1 text-sm text-ink-soft">
            {(trial.why_it_may_fit ?? []).map((reason) => (
              <li key={reason} className="flex gap-2">
                <span aria-hidden="true" className="text-accent">
                  •
                </span>
                <span>{reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/*
        Shown above "needs confirming" on purpose. When a trial is ruled out,
        what ruled it out is the thing the patient came for — listing only the
        reasons it might fit, under a "likely not eligible" label, reads as an
        unexplained rejection.
      */}
      {(trial.why_it_may_not_fit ?? []).length > 0 && (
        <div className="mt-4">
          <p className="text-sm font-medium text-ink">What counts against it</p>
          <ul className="mt-1.5 space-y-1 text-sm text-ink-soft">
            {(trial.why_it_may_not_fit ?? []).map((reason) => (
              <li key={reason} className="flex gap-2">
                <span aria-hidden="true" className="text-alert">
                  ×
                </span>
                <span>{reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {(trial.needs_confirmation ?? []).length > 0 && (
        <div className="mt-4">
          <p className="text-sm font-medium text-ink">What still needs confirming</p>
          <ul className="mt-1.5 space-y-1 text-sm text-ink-soft">
            {(trial.needs_confirmation ?? []).map((item) => (
              <li key={item} className="flex gap-2">
                <span aria-hidden="true" className="text-caution">
                  ?
                </span>
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {developer && (trial.evidence ?? []).length > 0 && <EvidenceTable trial={trial} />}

      <div className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-edge pt-4">
        {trial.registry_url ? (
          <a
            href={trial.registry_url}
            target="_blank"
            rel="noreferrer noopener"
            className="text-sm font-medium text-accent underline underline-offset-4 hover:text-accent-ring"
          >
            View on ClinicalTrials.gov
          </a>
        ) : (
          // A synthetic record names no real study. Linking out would 404 at
          // best, and at worst send someone to an unrelated trial.
          <span className="text-sm text-ink-faint">
            Demonstration record — not a real study
          </span>
        )}
        {trial.requires_clinical_confirmation && (
          <span className="text-xs text-ink-faint">
            The study team confirms eligibility
          </span>
        )}
      </div>
    </article>
  );
}

/** Criterion-by-criterion evidence. Developer mode only. */
function EvidenceTable({ trial }: { trial: TrialResult }) {
  return (
    <details className="mt-4 rounded-md border border-edge bg-paper-sunken">
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-ink-soft">
        Evidence ({(trial.evidence ?? []).length})
      </summary>
      <ul className="divide-y divide-edge border-t border-edge">
        {(trial.evidence ?? []).map((item, index) => (
          <li key={`${item.criterion}-${index}`} className="px-3 py-2.5 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${
                  item.outcome === "MATCH"
                    ? "bg-accent-soft text-accent"
                    : item.outcome === "CONFLICT" || item.outcome === "FAIL"
                      ? "bg-alert-soft text-alert"
                      : "bg-caution-soft text-caution"
                }`}
              >
                {item.outcome}
              </span>
              <span
                className="rounded border border-edge px-1.5 py-0.5 font-mono text-[11px] text-ink-faint"
                title="Deterministic checks are arithmetic; semantic ones are read from free text"
              >
                {item.reasoning}
              </span>
              {item.materiality === "MATERIAL" && (
                <span className="font-mono text-[11px] text-ink-faint">material</span>
              )}
            </div>
            <p className="mt-1 text-ink">{item.criterion}</p>
            <p className="mt-0.5 text-ink-soft">{item.explanation}</p>
            {item.missing_information && (
              <p className="mt-0.5 text-caution">Needs: {item.missing_information}</p>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}
