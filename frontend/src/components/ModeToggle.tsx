"use client";

/**
 * Patient view versus how it works.
 *
 * Labelled for what each shows rather than "developer mode": the demo view is
 * for explaining the architecture, and a patient should never wonder whether
 * they are looking at the wrong thing.
 */
export function ModeToggle({
  developer,
  onChange,
}: {
  developer: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div
      role="group"
      aria-label="View mode"
      className="flex shrink-0 rounded-md border border-edge bg-paper-sunken p-0.5 text-xs"
    >
      {[
        { value: false, label: "Patient" },
        { value: true, label: "How it works" },
      ].map((option) => (
        <button
          key={option.label}
          type="button"
          aria-pressed={developer === option.value}
          onClick={() => onChange(option.value)}
          className={`rounded px-3 py-2 transition-colors ${
            developer === option.value
              ? "bg-paper-raised font-medium text-ink shadow-sm"
              : "text-ink-soft hover:text-ink"
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
