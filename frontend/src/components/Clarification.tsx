"use client";

import { useState } from "react";

import type { ClarificationView } from "@/lib/types";

/**
 * One question, asked deliberately.
 *
 * The agent has already decided this question is worth a patient's attention,
 * so the interface gives it the whole screen rather than burying it in a chat
 * log. "I do not know" is a first-class answer, not a way out: an explicit
 * unknown is recorded as evidence and stops the question being asked again.
 */
export function Clarification({
  clarification,
  onAnswer,
  busy,
}: {
  clarification: ClarificationView;
  onAnswer: (answer: string) => void;
  busy: boolean;
}) {
  const [answer, setAnswer] = useState("");
  const canSubmit = answer.trim().length > 0 && !busy;

  return (
    <section
      aria-labelledby="clarification-heading"
      className="card border-accent/25 bg-accent-soft/40 p-6"
    >
      <p
        id="clarification-heading"
        className="text-sm font-medium uppercase tracking-wide text-accent"
      >
        One detail could improve these matches
      </p>

      <h2 className="mt-3 font-serif text-xl leading-snug text-ink">
        {clarification.question}
      </h2>

      {clarification.why_it_matters && (
        <p className="mt-2 text-sm text-ink-soft">{clarification.why_it_matters}</p>
      )}

      <form
        className="mt-5 space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (canSubmit) onAnswer(answer.trim());
        }}
      >
        <label htmlFor="answer" className="sr-only">
          Your answer
        </label>
        <textarea
          id="answer"
          rows={3}
          value={answer}
          disabled={busy}
          onChange={(event) => setAnswer(event.target.value)}
          placeholder="Your answer…"
          className="w-full resize-y rounded-lg border border-edge bg-paper-raised p-3 text-base text-ink placeholder:text-ink-faint disabled:opacity-60"
        />

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={!canSubmit}
            className="rounded-md bg-accent px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-accent-ring disabled:cursor-not-allowed disabled:bg-edge disabled:text-ink-soft"
          >
            Send answer
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onAnswer("I don't know.")}
            className="rounded-md border border-edge bg-paper-raised px-4 py-2.5 text-sm text-ink-soft transition-colors hover:text-ink disabled:opacity-60"
          >
            I don&apos;t know
          </button>
        </div>

        <p className="text-sm text-ink-faint">
          It is fine not to know. We will carry on and say what still needs
          confirming.
        </p>
      </form>
    </section>
  );
}
