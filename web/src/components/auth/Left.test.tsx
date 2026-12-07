// Unit tests for the post-`@quit` Left screen using fake timers and stubbed
// api.me / api.logout. Full `@quit` navigation flows live in App.test.tsx.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, NetworkError, unreachable, type Me } from "../../moot";
import { CONNECTING_AGAIN, CONNECTING_NOW, LEFT, Left, STILL_LOGGED_IN } from "./Left";
import { FIRST_CHECK_RETRY, LAST_CHECK_RETRY, SHORTEST_TRY, TRY_TIMEOUT } from "../common/useRetry";
import { LOGGED_OUT } from "../workspace/Workspace";

const ALICE: Me = { login: "alice", player: 8, name: "Alice" };

describe("Left", () => {
  afterEach(() => {
    vi.useRealTimers();
    // Restore jsdom's default visible document state.
    Reflect.deleteProperty(document, "hidden");
    Reflect.deleteProperty(document, "visibilityState");
  });

  /** Advance fake timers by ms and flush pending microtasks. */
  const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
  const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const retrying = () => screen.queryByRole("status")?.textContent === CONNECTING_AGAIN;

  /**
   * Assert all in-flight indicators (aria-disabled, spinner, status text) stay
   * synchronized on Connect again while Log out remains enabled.
   */
  function inFlight(): boolean {
    const again = screen.getByRole("button", { name: "Connect again" });
    const signs = [
      again.getAttribute("aria-disabled") === "true",
      again.querySelector(".spinner") !== null,
      screen.queryByRole("status")?.textContent === CONNECTING_NOW,
    ];
    expect(signs.every((sign) => sign === signs[0]), `the signs of a try in flight: ${signs}`).toBe(true);
    expect(screen.getByRole("button", { name: "Log out" }).getAttribute("aria-disabled")).toBeNull();
    return signs[0];
  }
  const busy = () => new ApiError(503, "The world is busy. Try again in a moment.", null);
  const notLoggedIn = () => new ApiError(401, "Not logged in.", { error: "Not logged in." });
  const broken = () => new ApiError(500, "That did not work. The server answered 500.", undefined);

  /** Stub api.me to reject with NetworkError by default. */
  const meSpy = () => vi.spyOn(api, "me").mockRejectedValue(new NetworkError());

  /** Render Left with spy callbacks and button handles. */
  function page() {
    const connected = vi.fn();
    const loggedOut = vi.fn();
    const stillLoggedIn = vi.fn();
    const { unmount } = render(
      <Left onConnected={connected} onLoggedOut={loggedOut} onStillLoggedIn={stillLoggedIn} />,
    );
    const again = screen.getByRole("button", { name: "Connect again" }) as HTMLButtonElement;
    const logOut = screen.getByRole("button", { name: "Log out" }) as HTMLButtonElement;
    return { connected, loggedOut, stillLoggedIn, again, logOut, unmount };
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

  it("tries again on the first check's waits while the server can't be reached, then connects", async () => {
    const me = meSpy().mockRejectedValueOnce(new NetworkError()).mockRejectedValueOnce(busy()).mockResolvedValueOnce(ALICE);
    fakeClock();
    const { connected, again } = page();
    expect(inFlight()).toBe(false);
    fireEvent.click(again);
    expect(inFlight()).toBe(true);
    await tick();
    expect(me).toHaveBeenCalledTimes(1);
    // Immediate failure still shows in-flight state for SHORTEST_TRY before switching to retrying.
    await tick(SHORTEST_TRY - 1);
    expect(inFlight()).toBe(true);
    await tick(1);
    expect(inFlight()).toBe(false);
    expect(retrying()).toBe(true);
    // Heading and subtitle stay intact without showing an error alert.
    expect(screen.getByRole("heading", { level: 1, name: LEFT })).toBeDefined();
    expect(screen.getByText(STILL_LOGGED_IN)).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
    // Backoff is measured from failure time, overlapping the SHORTEST_TRY window.
    await tick(FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(me).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(2); // 503 triggers exponential backoff
    await tick(SHORTEST_TRY);
    expect(retrying()).toBe(true);
    await tick(2 * FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(me).toHaveBeenCalledTimes(2);
    expect(connected).not.toHaveBeenCalled();
    await tick(1);
    // Successful response connects immediately.
    expect(me).toHaveBeenCalledTimes(3);
    expect(connected).toHaveBeenCalledExactlyOnceWith(ALICE);
  });

  it("waits at most half a minute between tries", async () => {
    const me = meSpy();
    fakeClock();
    fireEvent.click(page().again);
    await tick();
    let waited = 0;
    for (let wait = FIRST_CHECK_RETRY; wait < LAST_CHECK_RETRY; wait *= 2) {
      await tick(wait);
      waited++;
    }
    expect(me).toHaveBeenCalledTimes(waited + 1);
    for (let i = 1; i <= 2; i++) {
      await tick(LAST_CHECK_RETRY - 1);
      expect(me).toHaveBeenCalledTimes(waited + i);
      await tick(1);
      expect(me).toHaveBeenCalledTimes(waited + i + 1);
    }
  });

  it("goes to the login page for a 401, whether or not a try before it could reach the server", async () => {
    for (const before of [0, 1]) {
      const me = meSpy();
      if (before) me.mockRejectedValueOnce(new NetworkError());
      me.mockRejectedValueOnce(notLoggedIn());
      fakeClock();
      const { connected, loggedOut, again, unmount } = page();
      fireEvent.click(again);
      await tick(SHORTEST_TRY); // even 401 failures respect SHORTEST_TRY
      if (before) {
        expect(retrying()).toBe(true);
        await tick(FIRST_CHECK_RETRY);
      }
      expect(loggedOut, String(before)).toHaveBeenCalledExactlyOnceWith(LOGGED_OUT);
      expect(connected).not.toHaveBeenCalled();
      // Stop retrying once the server responds.
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      expect(me).toHaveBeenCalledTimes(before + 1);
      vi.useRealTimers();
      me.mockRestore();
      unmount();
    }
  });

  it("says why it could not connect again for a 500, and tries no more until Connect again is pressed", async () => {
    const me = meSpy().mockRejectedValueOnce(new NetworkError()).mockRejectedValue(broken());
    fakeClock();
    const { connected, loggedOut, again } = page();
    fireEvent.click(again);
    await tick(SHORTEST_TRY);
    expect(retrying()).toBe(true);
    await tick(FIRST_CHECK_RETRY);
    expect(screen.getByRole("alert").textContent).toBe(
      "Could not connect again: That did not work. The server answered 500.",
    );
    expect(retrying()).toBe(false);
    expect(again.disabled).toBe(false);
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    expect(me).toHaveBeenCalledTimes(2);
    fireEvent.click(again); // manual retry clears the alert and tries once more
    expect(screen.queryByRole("alert")).toBeNull();
    await tick(SHORTEST_TRY);
    expect(me).toHaveBeenCalledTimes(3);
    expect(screen.getByRole("alert").textContent).toMatch(/^Could not connect again: /);
    expect([connected.mock.calls.length, loggedOut.mock.calls.length]).toEqual([0, 0]);
  });

  it("tries again at once when the browser is online, the page is shown again, or Connect again is pressed", async () => {
    const me = meSpy();
    fakeClock();
    const { again } = page();
    fireEvent.click(again);
    await tick();
    await tick(FIRST_CHECK_RETRY);
    expect(me).toHaveBeenCalledTimes(2); // backoff has doubled
    // Ignore online events while the attempt is still within SHORTEST_TRY.
    window.dispatchEvent(new Event("online"));
    expect(me).toHaveBeenCalledTimes(2);
    await tick(SHORTEST_TRY);

    window.dispatchEvent(new Event("online"));
    expect(me).toHaveBeenCalledTimes(3);
    await tick(SHORTEST_TRY);
    setHidden(true); // hiding the tab does not trigger a retry
    expect(me).toHaveBeenCalledTimes(3);
    setHidden(false);
    expect(me).toHaveBeenCalledTimes(4);
    await tick(SHORTEST_TRY);
    expect(document.activeElement).toBe(again);
    fireEvent.click(again);
    expect(me).toHaveBeenCalledTimes(5);
    await tick(SHORTEST_TRY);
    // Each manual or event-driven retry resets backoff to FIRST_CHECK_RETRY.
    await tick(FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(me).toHaveBeenCalledTimes(5);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(6);
  });

  it("never asks twice at once, and keeps the focus on Connect again", async () => {
    const failures: (() => void)[] = [];
    const me = vi
      .spyOn(api, "me")
      .mockImplementation(() => new Promise((_, reject) => failures.push(() => reject(new NetworkError()))));
    fakeClock();
    const { again } = page();
    fireEvent.click(again);
    expect(again.className).toMatch(/\bbusy\b/);
    expect(inFlight()).toBe(true);
    fireEvent.click(again);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    await tick(TRY_TIMEOUT - 1); // just before timeout
    expect(me).toHaveBeenCalledTimes(1);
    expect(again.disabled).toBe(false);
    expect(document.activeElement).toBe(again);
    expect(retrying()).toBe(false); // slow attempt still shows in-flight status, not retrying
    expect(inFlight()).toBe(true);

    failures.shift()!();
    await tick(); // elapsed > SHORTEST_TRY, so failure switches to retrying immediately
    expect(retrying()).toBe(true);
    expect(inFlight()).toBe(false);
    expect(again.className).not.toMatch(/\bbusy\b/);
    expect(vi.getTimerCount()).toBe(1); // single backoff timer
    fireEvent.click(again);
    expect(me).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(2); // timeout timer plus SHORTEST_TRY timer, no backoff timer
  });

  it("logs out while it tries, and tries no more, letting a try in flight go", async () => {
    for (const when of ["waiting", "asking"]) {
      let answer = (_: Me) => {};
      const me = meSpy()
        .mockRejectedValueOnce(new NetworkError())
        .mockImplementationOnce(() => new Promise<Me>((done) => (answer = done)));
      const logout = vi.spyOn(api, "logout").mockResolvedValue({});
      fakeClock();
      const { connected, loggedOut, stillLoggedIn, again, logOut, unmount } = page();
      fireEvent.click(again);
      await tick(SHORTEST_TRY);
      expect(retrying()).toBe(true);
      if (when === "asking") {
        await tick(FIRST_CHECK_RETRY);
        expect(me).toHaveBeenCalledTimes(2);
        // Log out stays enabled during /api/me retries because /api/me is read-only.
        expect(inFlight()).toBe(true);
      }
      expect(logOut.disabled, when).toBe(false);
      fireEvent.click(logOut);
      expect(retrying()).toBe(false);
      expect(screen.queryByRole("status")).toBeNull();
      expect([again.disabled, logOut.disabled]).toEqual([true, true]);
      await tick();
      expect(logout).toHaveBeenCalledTimes(1);
      expect(loggedOut).toHaveBeenCalledExactlyOnceWith("");
      expect(stillLoggedIn).not.toHaveBeenCalled();
      answer(ALICE); // stale /api/me settlement must be ignored after logout
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      setHidden(false);
      expect(me).toHaveBeenCalledTimes(when === "asking" ? 2 : 1);
      expect(connected).not.toHaveBeenCalled();
      vi.useRealTimers();
      me.mockRestore();
      logout.mockRestore();
      unmount();
    }
  });

  it("logs out only when the server confirms it, and otherwise says the player is still logged in", async () => {
    // Only a 2xx clears the session cookie; errors keep the player logged in.
    for (const failure of [new NetworkError(), busy(), broken(), new ApiError(403, "Forbidden.", null)]) {
      const me = meSpy();
      const logout = vi.spyOn(api, "logout").mockRejectedValueOnce(failure);
      fakeClock();
      const { connected, loggedOut, stillLoggedIn, again, logOut, unmount } = page();
      fireEvent.click(again); // start reconnect retries before clicking Log out
      await tick(SHORTEST_TRY);
      expect(retrying()).toBe(true);
      fireEvent.click(logOut);
      await tick();
      expect(logout).toHaveBeenCalledTimes(1);
      expect(stillLoggedIn, failure.message).toHaveBeenCalledExactlyOnceWith(failure);
      expect(loggedOut).not.toHaveBeenCalled();
      // Clicking Log out stops reconnect retries permanently.
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      expect(me).toHaveBeenCalledTimes(1);
      expect(connected).not.toHaveBeenCalled();
      vi.useRealTimers();
      me.mockRestore();
      logout.mockRestore();
      unmount();
    }
  });

  it("gives up a Log out that has no answer after TRY_TIMEOUT, and says the player is still logged in", async () => {
    const signals: AbortSignal[] = [];
    const logout = vi.spyOn(api, "logout").mockImplementation((signal) => {
      signals.push(signal!);
      return new Promise(() => {}); // simulates a hanging network request
    });
    fakeClock();
    const { connected, loggedOut, stillLoggedIn, again, logOut } = page();
    fireEvent.click(logOut);
    expect(logout).toHaveBeenCalledTimes(1);
    await tick(TRY_TIMEOUT - 1);
    expect([again.disabled, logOut.disabled]).toEqual([true, true]);
    expect(stillLoggedIn).not.toHaveBeenCalled();
    expect(signals[0].aborted).toBe(false);
    await tick(1);
    // Aborting prevents Set-Cookie processing, so treat the session as still active.
    expect(signals[0].aborted).toBe(true);
    expect(stillLoggedIn).toHaveBeenCalledTimes(1);
    expect(unreachable(stillLoggedIn.mock.calls[0][0])).toBe(true); // LoggingOut will retry with backoff
    expect([connected.mock.calls.length, loggedOut.mock.calls.length]).toEqual([0, 0]);
  });

  it("tries nothing by itself before Connect again is pressed", async () => {
    const me = meSpy();
    fakeClock();
    const { connected, loggedOut } = page();
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    setHidden(true);
    setHidden(false);
    await tick(4 * LAST_CHECK_RETRY);
    expect(me).not.toHaveBeenCalled();
    expect(retrying()).toBe(false);
    expect([connected.mock.calls.length, loggedOut.mock.calls.length]).toEqual([0, 0]);
  });
});
