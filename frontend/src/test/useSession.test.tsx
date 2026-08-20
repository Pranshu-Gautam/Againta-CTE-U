/**
 * The polling behind the progress display.
 *
 * These exist because of a measurement rather than a guess: with the tab
 * hidden, Chrome stretched the 1200 ms interval to gaps of 21 s and 26 s while
 * a run was in flight. The run itself is unaffected — the POST returns the
 * authoritative final state — but the progress display goes stale, so the hook
 * polls once more the moment the tab becomes visible again.
 */

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { POLL_INTERVAL_MS, useSession } from "@/lib/useSession";

import { session } from "./factories";

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("useSession polling", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "createSession").mockResolvedValue({ session_id: "session_abc" });
    vi.spyOn(api, "getSession").mockResolvedValue(session());
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    setVisibility("visible");
  });

  it("polls while a run is in flight", async () => {
    let finish: (value: ReturnType<typeof session>) => void = () => {};
    vi.spyOn(api, "sendMessage").mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );

    const { result } = renderHook(() => useSession(false));
    act(() => {
      void result.current.submit("hello");
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 3);
    });
    expect(vi.mocked(api.getSession).mock.calls.length).toBeGreaterThanOrEqual(2);

    await act(async () => {
      finish(session());
    });
  });

  it("stops polling once the run returns", async () => {
    vi.spyOn(api, "sendMessage").mockResolvedValue(session());

    const { result } = renderHook(() => useSession(false));
    await act(async () => {
      await result.current.submit("hello");
    });

    const settled = vi.mocked(api.getSession).mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5);
    });
    expect(vi.mocked(api.getSession).mock.calls.length).toBe(settled);
  });

  it("polls immediately when a hidden tab becomes visible again", async () => {
    let finish: (value: ReturnType<typeof session>) => void = () => {};
    vi.spyOn(api, "sendMessage").mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );

    const { result } = renderHook(() => useSession(false));
    act(() => {
      void result.current.submit("hello");
    });
    await waitFor(() => expect(api.createSession).toHaveBeenCalled());

    setVisibility("hidden");
    const whileHidden = vi.mocked(api.getSession).mock.calls.length;

    await act(async () => {
      setVisibility("visible");
    });

    expect(vi.mocked(api.getSession).mock.calls.length).toBeGreaterThan(whileHidden);

    await act(async () => {
      finish(session());
    });
  });

  it("does not keep listening for visibility after the run ends", async () => {
    vi.spyOn(api, "sendMessage").mockResolvedValue(session());

    const { result } = renderHook(() => useSession(false));
    await act(async () => {
      await result.current.submit("hello");
    });

    const settled = vi.mocked(api.getSession).mock.calls.length;
    await act(async () => {
      setVisibility("hidden");
      setVisibility("visible");
    });

    expect(vi.mocked(api.getSession).mock.calls.length).toBe(settled);
  });
});
