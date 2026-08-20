"use client";

import { useState } from "react";

/**
 * The opening screen: one textarea, not an intake form.
 *
 * The brief is explicit that a patient describes their situation in their own
 * words. Prompts sit beneath the field as hints rather than as fields, so
 * nobody is blocked by a question they cannot answer.
 */

const HINTS = [
  "your diagnosis, and the stage if you know it",
  "treatments you have already had",
  "any test results you know, such as receptor status",
  "where you live and how far you can travel",
];

const EXAMPLE =
  "I am a 60 year old woman in Copenhagen with stage 2 breast cancer. " +
  "I have already done chemo and tamoxifen and I am looking for new options. " +
  "I can travel within Denmark but not abroad.";

export function Intake({
  onSubmit,
  busy,
}: {
  onSubmit: (message: string) => void;
  busy: boolean;
}) {
  const [text, setText] = useState("");
  const canSubmit = text.trim().length > 0 && !busy;

  return (
    <section aria-labelledby="intake-heading" className="space-y-8">
      <header className="space-y-3">
        <h1
          id="intake-heading"
          className="font-serif text-3xl leading-tight text-ink sm:text-4xl"
        >
          Find clinical trials that may fit your situation
        </h1>
        <p className="max-w-reading text-base leading-relaxed text-ink-soft">
          Describe your diagnosis, treatment history, and where you are able to
          travel. We only ask follow-up questions when the answer could
          meaningfully change which trials fit.
        </p>
      </header>

      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (canSubmit) onSubmit(text.trim());
        }}
      >
        <div className="space-y-2">
          <label htmlFor="situation" className="block text-sm font-medium text-ink">
            Tell us about your situation
          </label>
          <textarea
            id="situation"
            name="situation"
            rows={7}
            value={text}
            disabled={busy}
            onChange={(event) => setText(event.target.value)}
            placeholder="In your own words…"
            aria-describedby="intake-hints"
            className="w-full resize-y rounded-lg border border-edge bg-paper-raised p-4 text-base leading-relaxed text-ink placeholder:text-ink-faint disabled:opacity-60"
          />
        </div>

        <div id="intake-hints" className="text-sm text-ink-soft">
          <p className="mb-1.5">Helpful to include, if you know it:</p>
          <ul className="list-inside list-disc space-y-1 marker:text-ink-faint">
            {HINTS.map((hint) => (
              <li key={hint}>{hint}</li>
            ))}
          </ul>
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <button
            type="submit"
            disabled={!canSubmit}
            className="rounded-md bg-accent px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-accent-ring disabled:cursor-not-allowed disabled:bg-edge disabled:text-ink-soft"
          >
            Find trials
          </button>
          <button
            type="button"
            onClick={() => setText(EXAMPLE)}
            disabled={busy}
            className="rounded-md px-3 py-2.5 text-sm text-ink-soft underline underline-offset-4 hover:text-ink"
          >
            Use an example
          </button>
        </div>
      </form>
    </section>
  );
}
