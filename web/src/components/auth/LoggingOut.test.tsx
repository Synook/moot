// Unit tests for the LoggingOut recovery screen using fake timers and stubbed
// api.logout. Full integration flows live in App.test.tsx; retry timing edge
// cases live in useRetry.test.ts.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, NetworkError } from "../../moot";
import { STILL_LOGGED_IN } from "./Left";
import { LOGGING_OUT_AGAIN, LOGGING_OUT_NOW, LoggingOut, logoutProblem } from "./LoggingOut";
import { FIRST_CHECK_RETRY, LAST_CHECK_RETRY, SHORTEST_TRY, TRY_TIMEOUT } from "../common/useRetry";

describe("LoggingOut", () => {
  afterEach(() => {
    vi.useRealTimers();
    // Restore jsdom's default visible document state.
    Reflect.deleteProperty(document, "hidden");
    Reflect.deleteProperty(document, "visibilityState");
  });

  /** Advance fake timers by ms and flush pending microtasks. */
  const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
  const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const retrying = () => screen.queryByRole("status")?.textContent === LOGGING_OUT_AGAIN;

  /**
   * Assert all in-flight indicators stay synchronized across both buttons and
   * status text while avoiding native `disabled` so Try now retains focus.
   */
  function inFlight(): boolean {
    const tryNow = screen.getByRole("button", { name: "Try now" }) as HTMLButtonElement;
    const stayIn = screen.getByRole("button", { name: "Stay logged in" }) as HTMLButtonElement;
    const signs = [
      tryNow.getAttribute("aria-disabled") === "true",
      stayIn.getAttribute("aria-disabled") === "true",
      tryNow.querySelector(".spinner") !== null,
      screen.queryByRole("status")?.textContent === LOGGING_OUT_NOW,
    ];
    expect(signs.every((sign) => sign === signs[0]), `the signs of a try in flight: ${signs}`).toBe(true);
    expect([tryNow.disabled, stayIn.disabled]).toEqual([false, false]);
    return signs[0];
  }
  const busy = () => new ApiError(503, "The world is busy. Try again in a moment.", null);
  const broken = () => new ApiError(500, "That did not work. The server answered 500.", undefined);
  const forbidden = () => new ApiError(403, "That did not work. The server answered 403.", undefined);

  /** Stub api.logout to reject with NetworkError by default. */
  const logoutSpy = () => vi.spyOn(api, "logout").mockRejectedValue(new NetworkError());

  /** Render LoggingOut with spy callbacks and button handles. */
  function page(failure: unknown = new NetworkError()) {
    const loggedOut = vi.fn();
    const stay = vi.fn();
    const { unmount } = render(<LoggingOut failure={failure} onLoggedOut={loggedOut} onStay={stay} />);
    const tryNow = screen.getByRole("button", { name: "Try now" }) as HTMLButtonElement;
    const stayIn = screen.getByRole("button", { name: "Stay logged in" }) as HTMLButtonElement;
    return { loggedOut, stay, tryNow, stayIn, unmount };
  }

  /** Simulate switching document visibility and fire visibilitychange. */
  function setHidden(hidden: boolean) {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => (hidden ? "hidden" : "visible"),
    });
    document.dispatchEvent(new Event("visibilitychange"));
  }

  it("says the player is still logged in, and tries again on the first check's waits, then logs out", async () => {
    const logout = logoutSpy().mockRejectedValueOnce(busy()).mockRejectedValueOnce(new NetworkError());
    logout.mockResolvedValueOnce({});
    fakeClock();
    const { loggedOut, stay, tryNow } = page();
    expect(screen.getByRole("heading", { level: 1, name: STILL_LOGGED_IN })).toBeDefined();
    expect(retrying()).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.activeElement).toBe(tryNow);
    // Initial logout already failed, so start in backoff before the first retry.
    await tick(FIRST_CHECK_RETRY - 1);
    expect(logout).not.toHaveBeenCalled();
    expect(inFlight()).toBe(false);
    await tick(1);
    expect(logout).toHaveBeenCalledTimes(1); // 503 response
    // Immediate failure stays visibly in flight for SHORTEST_TRY before returning to backoff.
    expect(inFlight()).toBe(true);
    await tick(SHORTEST_TRY - 1);
    expect(inFlight()).toBe(true);
    await tick(1);
    expect(inFlight()).toBe(false);
    expect(retrying()).toBe(true);
    // Backoff is measured from failure time, overlapping the SHORTEST_TRY window.
    await tick(2 * FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(logout).toHaveBeenCalledTimes(2); // offline NetworkError
    await tick(4 * FIRST_CHECK_RETRY - 1);
    expect(logout).toHaveBeenCalledTimes(2);
    expect(loggedOut).not.toHaveBeenCalled();
    await tick(1);
    // Successful logout finishes immediately.
    expect(logout).toHaveBeenCalledTimes(3);
    expect(loggedOut).toHaveBeenCalledExactlyOnceWith();
    expect(stay).not.toHaveBeenCalled();
    // Stop retrying after confirmation.
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(3);
  });

  it("waits at most half a minute between tries", async () => {
    const logout = logoutSpy();
    fakeClock();
    page();
    let waited = 0;
    for (let wait = FIRST_CHECK_RETRY; wait < LAST_CHECK_RETRY; wait *= 2) {
      await tick(wait);
      waited++;
    }
    expect(logout).toHaveBeenCalledTimes(waited);
    for (let i = 1; i <= 2; i++) {
      await tick(LAST_CHECK_RETRY - 1);
      expect(logout).toHaveBeenCalledTimes(waited + i - 1);
      await tick(1);
      expect(logout).toHaveBeenCalledTimes(waited + i);
    }
  });

  it("says what went wrong for a 500 or a 403, tries nothing by itself, and asks again with Try now", async () => {
    for (const failure of [broken(), forbidden()]) {
      const logout = logoutSpy().mockRejectedValueOnce(failure).mockRejectedValueOnce(new NetworkError());
      logout.mockResolvedValueOnce({});
      fakeClock();
      const { loggedOut, stay, tryNow, unmount } = page(failure);
      const status = String(failure.status);
      expect(screen.getByRole("heading", { level: 1, name: STILL_LOGGED_IN }), status).toBeDefined();
      expect(screen.getByRole("alert").textContent).toBe(`Could not log out: ${failure.message}`);
      expect(retrying()).toBe(false);
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      setHidden(false);
      expect(logout).not.toHaveBeenCalled();
      // Try now triggers an immediate retry; server refusals still wait out SHORTEST_TRY.
      fireEvent.click(tryNow);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(tryNow.className).toMatch(/\bbusy\b/);
      expect(inFlight()).toBe(true);
      await tick();
      expect(logout).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("alert")).toBeNull();
      await tick(SHORTEST_TRY);
      expect(inFlight()).toBe(false);
      expect(screen.getByRole("alert").textContent).toBe(logoutProblem(failure));
      expect(retrying()).toBe(false);
      await tick(4 * LAST_CHECK_RETRY);
      expect(logout).toHaveBeenCalledTimes(1);
      expect(loggedOut).not.toHaveBeenCalled();
      // A subsequent unreachable Try now enters automatic backoff until logout succeeds.
      fireEvent.click(tryNow);
      await tick(SHORTEST_TRY);
      expect(logout).toHaveBeenCalledTimes(2);
      expect(retrying()).toBe(true);
      expect(screen.queryByRole("alert")).toBeNull();
      await tick(FIRST_CHECK_RETRY - SHORTEST_TRY);
      expect(logout).toHaveBeenCalledTimes(3);
      expect(loggedOut).toHaveBeenCalledExactlyOnceWith();
      expect(stay).not.toHaveBeenCalled();
      unmount();
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });

  it("stops trying and says what went wrong when a try after one that failed is refused", async () => {
    const logout = logoutSpy().mockRejectedValueOnce(broken());
    fakeClock();
    const { loggedOut } = page();
    expect(retrying()).toBe(true);
    await tick(FIRST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(SHORTEST_TRY);
    expect(screen.getByRole("alert").textContent).toBe("Could not log out: That did not work. The server answered 500.");
    expect(retrying()).toBe(false);
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(1);
    expect(loggedOut).not.toHaveBeenCalled();
  });

  it("tries again at once when the browser is online, the page is shown again, or Try now is pressed", async () => {
    const logout = logoutSpy();
    fakeClock();
    const { tryNow } = page();
    await tick(FIRST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1); // backoff has doubled
    // Ignore online events while the attempt is still within SHORTEST_TRY.
    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(SHORTEST_TRY);

    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(2);
    await tick(SHORTEST_TRY);
    setHidden(true); // hiding the tab does not trigger a retry
    expect(logout).toHaveBeenCalledTimes(2);
    setHidden(false);
    expect(logout).toHaveBeenCalledTimes(3);
    await tick(SHORTEST_TRY);
    expect(document.activeElement).toBe(tryNow);
    fireEvent.click(tryNow);
    expect(logout).toHaveBeenCalledTimes(4);
    await tick(SHORTEST_TRY);
    expect(retrying()).toBe(true);
    // Each manual or event-driven retry resets backoff to FIRST_CHECK_RETRY.
    await tick(FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(logout).toHaveBeenCalledTimes(4);
    await tick(1);
    expect(logout).toHaveBeenCalledTimes(5);
  });

  it("never asks twice at once, and keeps the focus on Try now", async () => {
    const failures: (() => void)[] = [];
    const logout = vi
      .spyOn(api, "logout")
      .mockImplementation(() => new Promise((_, reject) => failures.push(() => reject(new NetworkError()))));
    fakeClock();
    const { tryNow } = page();
    fireEvent.click(tryNow);
    expect(tryNow.className).toMatch(/\bbusy\b/);
    expect(inFlight()).toBe(true);
    fireEvent.click(tryNow);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    await tick(TRY_TIMEOUT - 1); // just before timeout
    expect(logout).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(tryNow);
    expect(inFlight()).toBe(true); // slow attempt still shows in-flight status

    failures.shift()!();
    await tick(); // elapsed > SHORTEST_TRY, so failure switches to retrying immediately
    expect(tryNow.className).not.toMatch(/\bbusy\b/);
    expect(inFlight()).toBe(false);
    expect(retrying()).toBe(true);
    expect(vi.getTimerCount()).toBe(1); // single backoff timer
    fireEvent.click(tryNow);
    expect(logout).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(2); // timeout timer plus SHORTEST_TRY timer, no backoff timer
  });

  it("gives up a try that has no answer, aborting it, and goes on saying the player is still logged in", async () => {
    const signals: AbortSignal[] = [];
    const logout = vi.spyOn(api, "logout").mockImplementation((signal) => {
      signals.push(signal!);
      return new Promise(() => {}); // simulates a hanging network request
    });
    fakeClock();
    const { loggedOut, stay } = page();
    await tick(FIRST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(TRY_TIMEOUT - 1);
    expect(inFlight()).toBe(true);
    expect(signals[0].aborted).toBe(false);
    await tick(1);
    // Aborting prevents Set-Cookie processing, so keep retrying.
    expect(signals[0].aborted).toBe(true);
    expect(inFlight()).toBe(false);
    expect(retrying()).toBe(true);
    expect(screen.getByRole("heading", { level: 1, name: STILL_LOGGED_IN })).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
    // Next retry follows doubled backoff.
    await tick(2 * FIRST_CHECK_RETRY - 1);
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(logout).toHaveBeenCalledTimes(2);
    expect(signals[1].aborted).toBe(false);
    expect([loggedOut.mock.calls.length, stay.mock.calls.length]).toEqual([0, 0]);
  });

  it("stays logged in with Stay logged in, and tries no more", async () => {
    const logout = logoutSpy();
    fakeClock();
    const { loggedOut, stay, stayIn } = page();
    await tick(); // flush jsdom's internal focus timer
    expect(vi.getTimerCount()).toBe(1); // single backoff timer
    fireEvent.click(stayIn);
    expect(stay).toHaveBeenCalledExactlyOnceWith();
    expect(retrying()).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    expect(logout).not.toHaveBeenCalled();
    expect(loggedOut).not.toHaveBeenCalled();
  });

  it("does nothing with Stay logged in while a try is in flight, because the try may still log the player out", async () => {
    let fail = (_: unknown) => {};
    const logout = logoutSpy().mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)));
    fakeClock();
    const { loggedOut, stay, tryNow, stayIn } = page();
    await tick(FIRST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
    expect(inFlight()).toBe(true);
    expect(screen.getByRole("status").textContent).toBe(LOGGING_OUT_NOW);
    fireEvent.click(stayIn);
    fireEvent.click(tryNow);
    expect(stay).not.toHaveBeenCalled();
    expect(logout).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("heading", { level: 1, name: STILL_LOGGED_IN })).toBeDefined();
    // Stay logged in remains blocked until SHORTEST_TRY finishes.
    fail(new NetworkError());
    await tick(SHORTEST_TRY - 1);
    expect(inFlight()).toBe(true);
    fireEvent.click(stayIn);
    expect(stay).not.toHaveBeenCalled();
    await tick(1);
    expect(inFlight()).toBe(false);
    expect(retrying()).toBe(true);
    // Once idle, Stay logged in succeeds and cancels all timers.
    fireEvent.click(stayIn);
    expect(stay).toHaveBeenCalledExactlyOnceWith();
    expect(vi.getTimerCount()).toBe(0);
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    expect(logout).toHaveBeenCalledTimes(1);
    expect(loggedOut).not.toHaveBeenCalled();
  });

  it("stops everything once it is gone", async () => {
    const logout = logoutSpy();
    fakeClock();
    const { loggedOut, stay, unmount } = page();
    await tick(FIRST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    unmount();
    await tick(); // flush jsdom's internal focus timer
    expect(vi.getTimerCount()).toBe(0);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    await tick(4 * LAST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
    expect([loggedOut.mock.calls.length, stay.mock.calls.length]).toEqual([0, 0]);
  });
});
