"use client";

import { useState } from "react";

/**
 * Adding or correcting something after results have been shown.
 *
 * Stays in the same session on purpose. The backend reconciles the new message
 * into canonical state and invalidates only the assessments that depended on
 * what changed, so correcting one detail does not throw away the rest of the
 * work — and the patient does not start over.
 */
export function FollowUp({
  onSubmit,
  busy,
}: {
  onSubmit: (message: string) => void;
  busy: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const canSubmit = text.trim().length > 0 && !busy;

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="text-sm text-accent underline underline-offset-4 hover:text-accent-ring"
      >
        Add or correct something
      </button>
    );
  }

  return (
    <form
      className="card space-y-3 p-5"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSubmit) {
          onSubmit(text.trim());
          setText("");
          setOpen(false);
        }
      }}
    >
      <label htmlFor="followup" className="block text-sm font-medium text-ink">
        Anything to add or correct?
      </label>
      <p className="text-sm text-ink-soft">
        We will update what is affected and keep the rest of the results.
      </p>
      <textarea
        id="followup"
        rows={3}
        value={text}
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
        placeholder="For example: my HER2 test was actually positive"
        className="w-full resize-y rounded-lg border border-edge bg-paper-raised p-3 text-base text-ink placeholder:text-ink-faint disabled:opacity-60"
      />
      <div className="flex gap-3">
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-ring disabled:cursor-not-allowed disabled:bg-edge disabled:text-ink-soft"
        >
          Update results
        </button>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="rounded-md px-3 py-2 text-sm text-ink-soft hover:text-ink"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
