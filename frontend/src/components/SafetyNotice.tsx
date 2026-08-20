/**
 * The framing that is never optional.
 *
 * Rendered from the backend notice rather than a hard-coded string, so the
 * safety wording has exactly one source of truth.
 */
export function SafetyNotice({ notice }: { notice: string }) {
  return (
    <aside
      role="note"
      className="rounded-lg border border-edge bg-paper-sunken px-4 py-3 text-sm leading-relaxed text-ink-soft"
    >
      {notice}
    </aside>
  );
}
