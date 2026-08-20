"use client";

import { useState } from "react";

import { Clarification } from "@/components/Clarification";
import { FollowUp } from "@/components/FollowUp";
import { Intake } from "@/components/Intake";
import { ModeToggle } from "@/components/ModeToggle";
import { Progress } from "@/components/Progress";
import { Results } from "@/components/Results";
import { SafetyNotice } from "@/components/SafetyNotice";
import { Understanding } from "@/components/Understanding";
import { DemoPanel } from "@/components/demo/DemoPanel";
import { useSession } from "@/lib/useSession";

/**
 * One screen, four states: intake, working, a question, results.
 *
 * There is no chat transcript. Canonical state on the backend is the memory, so
 * the interface shows what is currently known rather than a scroll of messages
 * to re-read — which is also why a correction sent after results can quietly
 * update the answer instead of starting again.
 */
export default function Home() {
  const [developer, setDeveloper] = useState(false);
  const { session, busy, error, submit, reset } = useSession(developer);

  const waiting = session?.status === "WAITING_FOR_USER";
  const finished =
    session !== null && !busy && !waiting && session.status !== "RUNNING";
  const started = session !== null || busy;

  return (
    <main className="mx-auto min-h-screen w-full max-w-3xl px-5 py-10 sm:px-8 sm:py-14">
      <div className="mb-10 flex items-start justify-between gap-4">
        <p className="text-sm font-medium tracking-wide text-ink-soft">
          Clinical Trial Finder
        </p>
        <ModeToggle developer={developer} onChange={setDeveloper} />
      </div>

      <div className="space-y-8">
        {!started && <Intake onSubmit={submit} busy={busy} />}

        {error && (
          <div role="alert" className="rounded-lg border border-alert/30 bg-alert-soft px-4 py-3">
            <p className="text-sm text-alert">{error}</p>
            <button
              type="button"
              onClick={reset}
              className="mt-2 text-sm text-ink-soft underline underline-offset-4 hover:text-ink"
            >
              Start again
            </button>
          </div>
        )}

        {busy && <Progress session={session} />}

        {session && !busy && (
          <>
            <Understanding
              items={session.understanding}
              conflicts={session.conflicts}
            />

            {waiting && session.clarification && (
              <Clarification
                clarification={session.clarification}
                onAnswer={submit}
                busy={busy}
              />
            )}

            {finished && <Results session={session} developer={developer} />}

            {finished && <FollowUp onSubmit={submit} busy={busy} />}

            {developer && <DemoPanel session={session} />}
          </>
        )}

        {session && <SafetyNotice notice={session.safety_notice} />}

        {!session && !busy && (
          <SafetyNotice notice="These are candidate matches, not confirmed eligibility. Final eligibility is decided by the study team. Please discuss any trial with your doctor." />
        )}
      </div>
    </main>
  );
}
