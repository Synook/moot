// Unit tests for useRetry timeout and minimum in-flight display behavior using
// fake timers. Checking, Left, and LoggingOut cover end-to-end screen flows.

import { StrictMode, createElement, useState } from "react";
import { createRoot } from "react-dom/client";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, NetworkError, unreachable } from "../../moot";
import { FIRST_CHECK_RETRY, SHORTEST_TRY, TRY_TIMEOUT, useRetry, type RetryOptions } from "./useRetry";

describe("useRetry", () => {
  afterEach(() => vi.useRealTimers());

  /** Advance fake timers by ms and flush pending microtasks. */
  const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
  const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });

  /** Render useRetry with test spies and helpers. */
  function hook(ask: RetryOptions<string>["ask"], start: RetryOptions<string>["start"] = "idle") {
    const onAnswer = vi.fn();
    const onRefused = vi.fn();
    const { result, unmount } = renderHook(() => useRetry({ ask, onAnswer, onRefused, start }));
    const state = () => ({ busy: result.current.busy, retrying: result.current.retrying });
    const now = () => act(() => result.current.now());
    const stopUnlessBusy = () => {
      let stopped: boolean | undefined;
      act(() => {
        stopped = result.current.stopUnlessBusy();
      });
      return stopped;
    };
    return { state, now, stopUnlessBusy, onAnswer, onRefused, unmount };
  }

  it("gives up a try that has no answer after TRY_TIMEOUT, and tries again on the usual wait", async () => {
    const signals: AbortSignal[] = [];
    const ask = vi.fn((signal: AbortSignal) => {
      signals.push(signal);
      return new Promise<string>(() => {}); // intentionally never settles
    });
    fakeClock();
    const { state, now, onAnswer, onRefused } = hook(ask);
    now();
    expect(ask).toHaveBeenCalledTimes(1);
    await tick(TRY_TIMEOUT - 1);
    expect(state()).toEqual({ busy: true, retrying: false });
    expect(signals[0].aborted).toBe(false);
    await tick(1);
    // Abort the request and enter retry backoff on timeout.
    expect(signals[0].aborted).toBe(true);
    expect(state()).toEqual({ busy: false, retrying: true });
    expect([onAnswer.mock.calls.length, onRefused.mock.calls.length]).toEqual([0, 0]);
    await tick(FIRST_CHECK_RETRY - 1);
    expect(ask).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(ask).toHaveBeenCalledTimes(2);
    expect(signals[1].aborted).toBe(false); // fresh signal per attempt
    expect(state()).toEqual({ busy: true, retrying: true });
  });

  it("gives up a try the same way when the request ends as its signal is aborted", async () => {
    // Simulate fetch rejecting with NetworkError when its AbortSignal fires.
    const failures: unknown[] = [];
    const ask = vi.fn(
      (signal: AbortSignal) =>
        new Promise<string>((_, reject) =>
          signal.addEventListener("abort", () => {
            const failure = new NetworkError();
            failures.push(failure);
            reject(failure);
          }),
        ),
    );
    fakeClock();
    const { state, now, onRefused } = hook(ask);
    now();
    await tick(TRY_TIMEOUT);
    expect(failures).toHaveLength(1);
    expect(unreachable(failures[0])).toBe(true);
    expect(state()).toEqual({ busy: false, retrying: true });
    expect(onRefused).not.toHaveBeenCalled();
  });

  it("shows a try that fails at once as in flight for SHORTEST_TRY, and an answer at once", async () => {
    const refused = new ApiError(500, "That did not work. The server answered 500.", undefined);
    const ask = vi
      .fn<RetryOptions<string>["ask"]>()
      .mockRejectedValueOnce(new NetworkError())
      .mockRejectedValueOnce(refused)
      .mockResolvedValueOnce("alice");
    fakeClock();
    const { state, now, onAnswer, onRefused } = hook(ask);
    now();
    await tick();
    expect(ask).toHaveBeenCalledTimes(1);
    await tick(SHORTEST_TRY - 1);
    expect(state()).toEqual({ busy: true, retrying: false });
    // Ignore manual and online triggers while the attempt is still shown as busy.
    now();
    window.dispatchEvent(new Event("online"));
    expect(ask).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(state()).toEqual({ busy: false, retrying: true });
    // Backoff counts from the failure time, overlapping the minimum busy window.
    await tick(FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(ask).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(ask).toHaveBeenCalledTimes(2);
    // Immediate server refusals still wait out SHORTEST_TRY before notifying.
    await tick(SHORTEST_TRY - 1);
    expect(state()).toEqual({ busy: true, retrying: true });
    expect(onRefused).not.toHaveBeenCalled();
    await tick(1);
    expect(onRefused).toHaveBeenCalledExactlyOnceWith(refused);
    expect(state()).toEqual({ busy: false, retrying: false });
    // Successful responses resolve immediately without waiting.
    now();
    expect(ask).toHaveBeenCalledTimes(3);
    await tick();
    expect(onAnswer).toHaveBeenCalledExactlyOnceWith("alice");
    expect(state()).toEqual({ busy: false, retrying: false });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("shows the failure of a try that took longer than SHORTEST_TRY at once", async () => {
    let fail = (_: unknown) => {};
    const ask = vi.fn(() => new Promise<string>((_, reject) => (fail = reject)));
    fakeClock();
    const { state, now } = hook(ask);
    now();
    await tick(SHORTEST_TRY + 500);
    expect(state()).toEqual({ busy: true, retrying: false });
    fail(new NetworkError());
    await tick();
    expect(state()).toEqual({ busy: false, retrying: true });
  });

  it("shows the failure of the try it starts with at once, because the component shows nothing of that one", async () => {
    const ask = vi.fn<RetryOptions<string>["ask"]>().mockRejectedValue(new NetworkError());
    fakeClock();
    const { state } = hook(ask, "now");
    await tick();
    expect(ask).toHaveBeenCalledTimes(1); // StrictMode double-effect shares one request
    expect(state()).toEqual({ busy: false, retrying: true });
  });

  it("stops with stopUnlessBusy only while no try is in flight, as the page shows it", async () => {
    let fail = (_: unknown) => {};
    const ask = vi.fn(() => new Promise<string>((_, reject) => (fail = reject)));
    fakeClock();
    const { state, now, stopUnlessBusy } = hook(ask);
    now();
    expect(stopUnlessBusy()).toBe(false);
    expect(state()).toEqual({ busy: true, retrying: false });
    fail(new NetworkError());
    await tick(SHORTEST_TRY - 1);
    expect(stopUnlessBusy()).toBe(false); // still inside the SHORTEST_TRY window
    await tick(1);
    expect(state()).toEqual({ busy: false, retrying: true });
    expect(stopUnlessBusy()).toBe(true);
    expect(state()).toEqual({ busy: false, retrying: false });
    expect(vi.getTimerCount()).toBe(0);
    window.dispatchEvent(new Event("online"));
    await tick(4 * FIRST_CHECK_RETRY);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("stops everything once it is gone, a failure it holds included", async () => {
    const ask = vi.fn<RetryOptions<string>["ask"]>().mockRejectedValue(new NetworkError());
    fakeClock();
    const { state, now, unmount } = hook(ask);
    now();
    await tick();
    expect(state().busy).toBe(true);
    expect(vi.getTimerCount()).toBe(2); // next-retry timer plus SHORTEST_TRY timer
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    window.dispatchEvent(new Event("online"));
    await tick(4 * FIRST_CHECK_RETRY);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("answers now() and stopUnlessBusy() right after DOM commit, and finishes under StrictMode", async () => {
    const refused = new ApiError(500, "That did not work. The server answered 500.", undefined);
    const ask = vi.fn<RetryOptions<string>["ask"]>().mockRejectedValue(refused);
    const onRefused = vi.fn();
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    let retry!: ReturnType<typeof useRetry<string>>;
    let show!: () => void;
    function Child() {
      retry = useRetry({ ask, onAnswer: vi.fn(), onRefused, start: "idle" });
      return createElement("p", { role: "alert" }, "failed");
    }
    function Parent() {
      const [shown, setShown] = useState(false);
      show = () => setShown(true);
      return shown ? createElement(Child) : null;
    }
    try {
      fakeClock();
      await act(async () => {
        root.render(createElement(StrictMode, null, createElement(Parent)));
      });
      // Mirror findByRole's MutationObserver firing right after DOM commit, before React's passive/StrictMode pass.
      const observed = new Promise<void>((resolve) => {
        const observer = new MutationObserver(() => {
          observer.disconnect();
          resolve();
        });
        observer.observe(host, { childList: true, subtree: true });
      });
      show();
      await observed;
      expect(retry.stopUnlessBusy()).toBe(true);
      retry.now();
      expect(ask).toHaveBeenCalledTimes(1);
      // Let StrictMode's simulated unmount/remount and SHORTEST_TRY settle.
      await tick(SHORTEST_TRY);
      expect(onRefused).toHaveBeenCalledExactlyOnceWith(refused);
      expect(retry.busy).toBe(false);
    } finally {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    }
  });
});
