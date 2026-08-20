import type { ConflictView, UnderstandingItem } from "@/lib/types";

/**
 * What we believe, and how sure we are.
 *
 * Certainty is shown in words, never as a percentage. "You were not sure" is
 * something a patient can act on; 0.62 is not, and would imply a precision this
 * system does not have.
 *
 * Known facts and explicit unknowns are separated after rendered review: a
 * single "I don't know" can record half a dozen unknowns at once, and giving
 * each the same weight as the diagnosis buried what we actually know under a
 * wall of "not known". The unknowns still appear — they are evidence that the
 * question was asked and answered — just not at the top.
 *
 * A contradiction is surfaced as something to clarify, never resolved by
 * picking whichever value came last.
 */
export function Understanding({
  items,
  conflicts,
}: {
  items: UnderstandingItem[];
  conflicts: ConflictView[];
}) {
  const all = items ?? [];
  const contradictions = conflicts ?? [];
  const known = all.filter((item) => item.value !== "not known");
  const unknown = all.filter((item) => item.value === "not known");

  if (all.length === 0 && contradictions.length === 0) return null;

  return (
    <section aria-labelledby="understanding-heading" className="card p-5">
      <h2
        id="understanding-heading"
        className="mb-4 text-sm font-medium uppercase tracking-wide text-ink-soft"
      >
        What we understand
      </h2>

      {known.length > 0 && (
        <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
          {known.map((item) => (
            <div key={`${item.concept}-${item.value}`}>
              <dt className="text-sm text-ink-soft">{item.concept}</dt>
              <dd className="text-base text-ink">
                {item.value}
                {(item.note ?? item.needs_confirmation) && (
                  <span className="ml-2 align-middle text-xs text-caution">
                    {item.note ?? "worth confirming"}
                  </span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {unknown.length > 0 && (
        <div className={known.length > 0 ? "mt-5 border-t border-edge pt-4" : ""}>
          <p className="text-sm text-ink-soft">
            You told us you do not know:{" "}
            <span className="text-ink">
              {unknown.map((item) => item.concept.toLowerCase()).join(", ")}
            </span>
          </p>
          <p className="mt-1 text-sm text-ink-faint">
            That is fine — we note it and say what would still need confirming.
          </p>
        </div>
      )}

      {contradictions.length > 0 && (
        <div className="mt-5 rounded-md border border-caution/30 bg-caution-soft px-4 py-3">
          <p className="text-sm font-medium text-caution">One detail needs clarifying</p>
          {contradictions.map((conflict) => (
            <div key={conflict.concept} className="mt-1 text-sm text-ink-soft">
              <span>{conflict.concept}</span>
              {conflict.values.length > 0 && (
                <span className="ml-1 text-ink">— {conflict.values.join(" or ")}</span>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
