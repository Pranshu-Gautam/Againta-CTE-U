"use client";

/**
 * Session state, and the polling that makes a long run feel alive.
 *
 * The POST that runs the agent can take the better part of a minute. Measured
 * behaviour: the backend's GET endpoint takes no session lock and canonical
 * state is mutated in place, so a poller observes each action as it lands --
 * trace entries appear one by one while the POST is still open. That is why
 * this hook polls rather than reaching for a streaming transport.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, createSession, getSession, sendMessage } from "./api";
import type { SessionResponse } from "./types";

export const POLL_INTERVAL_MS = 1200;

export interface SessionState {
  session: SessionResponse | null;
  busy: boolean;
  error: string | null;
  submit: (message: string) => Promise<void>;
  reset: () => void;
}

export function useSession(developer: boolean): SessionState {
  const [session, setSession] = useState<SessionResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sessionId = useRef<string | null>(null);
  const polling = useRef<ReturnType<typeof setInterval> | null>(null);

  const onVisible = useRef<(() => void) | null>(null);

  const stopPolling = useCallback(() => {
    if (polling.current !== null) {
      clearInterval(polling.current);
      polling.current = null;
    }
    if (onVisible.current !== null) {
      document.removeEventListener("visibilitychange", onVisible.current);
      onVisible.current = null;
    }
  }, []);

  useEffect(() => stopPolling, [stopPolling]);

  // Switching to the developer view must show it now, not after the next
  // message. The trace and metrics are only returned when asked for, so the
  // flag change has to trigger a refetch -- rendered review caught the panel
  // staying empty until something else happened to hit the API.
  useEffect(() => {
    const id = sessionId.current;
    if (!id || busy) return;
    void getSession(id, developer)
      .then((snapshot) => setSession(snapshot))
      .catch(() => undefined);
  }, [developer, busy]);

  const submit = useCallback(
    async (message: string) => {
      setBusy(true);
      setError(null);
      try {
        if (!sessionId.current) {
          sessionId.current = (await createSession()).session_id;
        }
        const id = sessionId.current;

        // Poll while the run is in flight. Each tick reflects real state, so a
        // failed poll is skipped rather than surfaced -- the POST is the
        // authority on whether anything went wrong.
        stopPolling();
        const tick = () => {
          void getSession(id, developer)
            .then((snapshot) => setSession(snapshot))
            .catch(() => undefined);
        };
        polling.current = setInterval(tick, POLL_INTERVAL_MS);

        // Measured: with the tab hidden, Chrome stretches this interval well
        // past its nominal period -- gaps of 21s and 26s were recorded during
        // a real run. Correctness is unaffected, because the POST returns the
        // authoritative final state, but someone who switches away and back
        // would stare at stale progress until the next throttled tick. Poll
        // once on return instead.
        onVisible.current = () => {
          if (document.visibilityState === "visible") tick();
        };
        document.addEventListener("visibilitychange", onVisible.current);

        const result = await sendMessage(id, message, developer);
        setSession(result);
      } catch (caught) {
        setError(
          caught instanceof ApiError
            ? caught.message
            : "Something went wrong. Please try again.",
        );
        if (caught instanceof ApiError && caught.kind === "not_found") {
          sessionId.current = null;
        }
      } finally {
        stopPolling();
        setBusy(false);
      }
    },
    [developer, stopPolling],
  );

  const reset = useCallback(() => {
    stopPolling();
    sessionId.current = null;
    setSession(null);
    setError(null);
    setBusy(false);
  }, [stopPolling]);

  return { session, busy, error, submit, reset };
}
