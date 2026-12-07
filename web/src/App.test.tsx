import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { FIRST_CHECK_RETRY, LAST_CHECK_RETRY, TRYING_AGAIN, TRYING_NOW, UNREACHABLE } from "./components/auth/Checking";
import { CONNECTING_AGAIN, LEFT, STILL_LOGGED_IN } from "./components/auth/Left";
import { LOGGING_OUT_AGAIN } from "./components/auth/LoggingOut";
import { SHORTEST_TRY, TRY_TIMEOUT } from "./components/common/useRetry";
import { LOGGED_OUT } from "./components/workspace/Workspace";
import { ALICE, FIRST_ROOM, MOCK_PASSWORD, ROOM, type MockServer } from "./mock/server";
import { api, ApiError, CLOSE_LEAVING, GUIDE_TAB, NetworkError } from "./moot";
import { codeView, logOut, mockServer, sent, setCode, signUp, startIn, verbNamed } from "./test/helpers";

async function logIn(login: string, password: string) {
  await userEvent.type(await screen.findByLabelText("Login"), login);
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

async function openVerb(name: string) {
  const verbs = await screen.findByRole("region", { name: "Verbs" });
  await userEvent.click(within(verbs).getByRole("button", { name: verbNamed(name) }));
  return codeView();
}

describe("App", () => {
  it("logs in, and says why it would not", async () => {
    const server = mockServer();
    render(<App />);
    await logIn("alice", "wrong password");
    expect((await screen.findByRole("alert")).textContent).toBe("Wrong login or password.");
    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(`Alice (#${ALICE})`)).toBeDefined();
    expect(await screen.findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
    expect(sent(server, "POST", "/api/login").map((r) => r.body)).toEqual([
      { login: "alice", password: "wrong password" },
      { login: "alice", password: MOCK_PASSWORD },
    ]);
  });

  it("signs up a new player", async () => {
    const server = mockServer();
    render(<App />);
    await signUp("Bob", "a long password");
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup")).toHaveLength(1);
  });

  // If a guide tab is reused to open the app, it must clear `window.name` so Help links do not navigate over the app.
  it("gives up the guides' tab's name, and keeps any other", async () => {
    try {
      for (const [name, kept] of [
        [GUIDE_TAB, ""],
        ["elsewhere", "elsewhere"],
      ]) {
        window.name = name;
        mockServer({ loggedIn: "alice" });
        const { unmount } = render(<App />);
        expect(await screen.findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
        expect(window.name, name).toBe(kept);
        unmount();
      }
    } finally {
      window.name = "";
    }
  });

  it("logs out", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByText(`Connected as Alice (#${ALICE}).`);
    await logOut();
    expect(await screen.findByRole("button", { name: "Sign up" })).toBeDefined();
    expect(server.session).toBeNull();
  });

  it("goes back to the login form when the session ends", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByText(`Connected as Alice (#${ALICE}).`);
    server.session = null;
    server.socket.drop();
    expect((await screen.findByRole("alert")).textContent).toBe("You are logged out. Log in again to carry on.");
  });

  it("goes back to the login form after a logout elsewhere, as the server closes the connection", async () => {
    // Logging out in another tab invalidates the session and closes this socket with code 4000.
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByText(`Connected as Alice (#${ALICE}).`);
    server.handle("POST", new URL("http://mock/api/logout"), {});
    expect((await screen.findByRole("alert")).textContent).toBe("You are logged out.");
    expect(screen.getByRole("button", { name: "Log in" })).toBeDefined();
    expect(screen.queryByRole("heading", { name: LEFT })).toBeNull();
  });

  it("keeps unsaved changes in their tab as another verb opens, asking nothing", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<App />);
    const view = await openVerb("fumble");
    setCode(view, "def fumble():\n    pass\n");
    expect(await screen.findByText("(unsaved changes)")).toBeDefined();

    await userEvent.click(within(screen.getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed("look") }));
    expect(await screen.findByRole("heading", { name: `#${ROOM}.look` })).toBeDefined();
    expect(confirm).not.toHaveBeenCalled();
    expect(sent(server, "GET", `/api/objects/${ROOM}/verbs/look`)).toHaveLength(1);
    const open = screen.getByRole("tablist", { name: "Open in the editor" });
    await userEvent.click(within(open).getByRole("tab", { name: `#${FIRST_ROOM}.fumble ●` }));
    expect(view.state.doc.toString()).toBe("def fumble():\n    pass\n");
    expect(screen.getByRole("heading", { name: /fumble/ })).toBeDefined();
  });

  it("does not ask when the changes are saved", async () => {
    startIn("build");
    mockServer({ loggedIn: "merlin" });
    const confirm = vi.spyOn(window, "confirm");
    render(<App />);
    const view = await openVerb("fumble");
    setCode(view, "def fumble():\n    pass\n");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    await screen.findByText("Saved. No problems.");
    await userEvent.click(within(screen.getByRole("region", { name: "Verbs" })).getByRole("button", { name: verbNamed("look") }));
    expect(await screen.findByRole("heading", { name: `#${ROOM}.look` })).toBeDefined();
    expect(confirm).not.toHaveBeenCalled();
  });

  it("returns to the console with Esc", async () => {
    startIn("build");
    mockServer({ loggedIn: "merlin" });
    render(<App />);
    const view = await openVerb("fumble");
    await waitFor(() => expect(view.hasFocus).toBe(true));
    await userEvent.keyboard("{Escape}");
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Command" }));
    expect(screen.getByRole("tab", { name: "Console" }).getAttribute("aria-selected")).toBe("true");
  });

  it("shows the object again after a verb on it is saved", async () => {
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    render(<App />);
    await openVerb("fumble");
    const commands = screen.getByLabelText(/^Commands of #\d+\.fumble \(one pattern/);
    await userEvent.type(commands, "{Enter}trip");
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    await screen.findByText("Saved. No problems.");
    const verbs = screen.getByRole("region", { name: "Verbs" });
    expect(await within(verbs).findByText("trip")).toBeDefined();
    expect(sent(server, "GET", `/api/objects/${FIRST_ROOM}`).length).toBeGreaterThanOrEqual(2);
  });
});

// Tests initial `/api/me` retry behavior using fake timers and stubbed `api.me` responses.
describe("App, as the page opens", () => {
  afterEach(() => {
    vi.useRealTimers();
    // Restore jsdom default visible page state.
    Reflect.deleteProperty(document, "hidden");
    Reflect.deleteProperty(document, "visibilityState");
  });

  /** Advances fake timers by `ms` and flushes pending microtasks. */
  const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
  const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const unreachableShown = () => screen.queryByRole("heading", { level: 1, name: UNREACHABLE }) !== null;
  const busy = () => new ApiError(503, "The world is busy. Try again in a moment.", null);

  /**
   * Returns whether a retry is currently shown as in flight, asserting that the
   * spinner, `aria-disabled`, and status text stay in sync while keeping `disabled`
   * false so focus is preserved.
   */
  function inFlight(): boolean {
    const tryNow = screen.getByRole("button", { name: "Try now" }) as HTMLButtonElement;
    const signs = [
      tryNow.getAttribute("aria-disabled") === "true",
      tryNow.querySelector(".spinner") !== null,
      screen.getByRole("status").textContent === TRYING_NOW,
    ];
    expect(signs.every((sign) => sign === signs[0]), `the signs of a check in flight: ${signs}`).toBe(true);
    expect(tryNow.disabled).toBe(false);
    if (!signs[0]) expect(screen.getByRole("status").textContent).toBe(TRYING_AGAIN);
    return signs[0];
  }

  /**
   * Stubs `api.me` to reject with each error in `failures` sequentially, then
   * hold until `answer()` is called (allowing real timers to be restored first).
   */
  function failing(...failures: Error[]) {
    const asked = api.me;
    let answer = () => {};
    const held = new Promise<void>((done) => (answer = done));
    const me = vi.spyOn(api, "me").mockImplementation(() => held.then(() => asked()));
    for (const failure of failures) me.mockRejectedValueOnce(failure);
    return { me, answer };
  }

  /** Observes DOM mutations and returns whether the login view ever mounted. */
  function watchForLogin(): () => boolean {
    const login = 'main[aria-busy="true"], form[aria-label="Log in"]';
    let shown = false;
    const observer = new MutationObserver((records) => {
      for (const record of records)
        for (const node of record.addedNodes)
          if (node instanceof Element && (node.matches(login) || node.querySelector(login) !== null)) shown = true;
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      return shown;
    };
  }

  /** Simulates a `visibilitychange` transition between hidden and visible states. */
  function setHidden(hidden: boolean) {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => (hidden ? "hidden" : "visible"),
    });
    document.dispatchEvent(new Event("visibilitychange"));
  }

  it("tries again when the server can't be reached, then goes into the world with no login page", async () => {
    mockServer({ loggedIn: "alice" });
    const { me, answer } = failing(new NetworkError());
    const loginShown = watchForLogin();
    fakeClock();
    render(<App />);
    await tick();
    expect(unreachableShown()).toBe(true);
    expect(screen.getByText(TRYING_AGAIN)).toBeDefined();
    expect(inFlight()).toBe(false); // Initial check failed immediately before showing the retry UI.
    expect(me).toHaveBeenCalledTimes(1);
    await tick(FIRST_CHECK_RETRY - 1);
    expect(me).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(2);
    expect(inFlight()).toBe(true);
    vi.useRealTimers();
    answer();
    expect(await screen.findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
    expect(unreachableShown()).toBe(false);
    expect(loginShown()).toBe(false);
  });

  it("tries again the same way when a proxy or a busy world answers 503, waiting longer each time", async () => {
    mockServer({ loggedIn: "alice" });
    const { me, answer } = failing(busy(), busy());
    const loginShown = watchForLogin();
    fakeClock();
    render(<App />);
    await tick();
    expect(unreachableShown()).toBe(true);
    await tick(FIRST_CHECK_RETRY);
    expect(me).toHaveBeenCalledTimes(2);
    await tick(2 * FIRST_CHECK_RETRY - 1); // Exponential backoff doubles delay after second failure.
    expect(me).toHaveBeenCalledTimes(2);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(3);
    vi.useRealTimers();
    answer();
    expect(await screen.findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
    expect(loginShown()).toBe(false);
  });

  it("waits at most half a minute between checks", async () => {
    mockServer();
    const me = vi.spyOn(api, "me").mockRejectedValue(new NetworkError());
    fakeClock();
    render(<App />);
    await tick();
    let waited = 0;
    for (let wait = FIRST_CHECK_RETRY; wait < LAST_CHECK_RETRY; wait *= 2) {
      await tick(wait);
      waited++;
    }
    expect(me).toHaveBeenCalledTimes(waited + 1);
    for (let i = 1; i <= 3; i++) {
      await tick(LAST_CHECK_RETRY - 1);
      expect(me).toHaveBeenCalledTimes(waited + i);
      await tick(1);
      expect(me).toHaveBeenCalledTimes(waited + i + 1);
    }
  });

  it("shows the login page for a 401, or any answer that is not about reaching the server, and asks no more", async () => {
    for (const answer of [
      new ApiError(401, "Not logged in.", { error: "Not logged in." }),
      new ApiError(500, "That did not work. The server answered 500.", undefined),
    ]) {
      mockServer();
      const me = vi.spyOn(api, "me").mockRejectedValue(answer);
      fakeClock();
      const { unmount } = render(<App />);
      await tick();
      expect(screen.getByRole("button", { name: "Log in" }), String(answer.status)).toBeDefined();
      expect(screen.getByRole("alert").textContent).toBe("");
      expect(unreachableShown()).toBe(false);
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      expect(me).toHaveBeenCalledTimes(1);
      unmount();
      vi.useRealTimers();
      me.mockRestore();
    }
  });

  it("shows the login page when a check after one that failed answers 401", async () => {
    mockServer(); // Logged out: /api/me returns 401.
    vi.spyOn(api, "me").mockRejectedValueOnce(new NetworkError());
    const loginShown = watchForLogin();
    fakeClock();
    render(<App />);
    await tick();
    expect(unreachableShown()).toBe(true);
    expect(loginShown()).toBe(false);
    const frame = screen.getByRole("main").className;
    const watching = watchForLogin();
    await tick(FIRST_CHECK_RETRY);
    // 401 settles only after `SHORTEST_TRY` so the in-flight state remains visible briefly.
    expect(inFlight()).toBe(true);
    await tick(SHORTEST_TRY);
    expect(screen.getByRole("button", { name: "Log in" })).toBeDefined();
    expect(watching()).toBe(true);
    expect(unreachableShown()).toBe(false);
    expect(screen.getByRole("main").className).toBe(frame); // Reuses the same single-column frame as Login.
  });

  it("asks again at once when the browser is online, the page is shown again, or the player presses Try now", async () => {
    mockServer();
    const me = vi.spyOn(api, "me").mockRejectedValue(new NetworkError());
    fakeClock();
    render(<App />);
    await tick();
    await tick(FIRST_CHECK_RETRY);
    expect(me).toHaveBeenCalledTimes(2);
    // Events arriving while a check is still in flight do not start a duplicate request.
    window.dispatchEvent(new Event("online"));
    expect(me).toHaveBeenCalledTimes(2);
    await tick(SHORTEST_TRY);

    window.dispatchEvent(new Event("online"));
    expect(me).toHaveBeenCalledTimes(3);
    await tick(SHORTEST_TRY);
    setHidden(true); // Becoming hidden does not trigger a retry.
    expect(me).toHaveBeenCalledTimes(3);
    setHidden(false);
    expect(me).toHaveBeenCalledTimes(4);
    await tick(SHORTEST_TRY);
    const tryNow = screen.getByRole("button", { name: "Try now" });
    expect(document.activeElement).toBe(tryNow);
    fireEvent.click(tryNow);
    expect(me).toHaveBeenCalledTimes(5);
    await tick(SHORTEST_TRY);
    // Manual or event-triggered retries reset backoff back to `FIRST_CHECK_RETRY`.
    await tick(FIRST_CHECK_RETRY - SHORTEST_TRY - 1);
    expect(me).toHaveBeenCalledTimes(5);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(6);
  });

  it("shows nothing while the first check is only slow, and never asks twice at once", async () => {
    mockServer();
    const failures: (() => void)[] = [];
    const me = vi
      .spyOn(api, "me")
      .mockImplementation(() => new Promise((_, reject) => failures.push(() => reject(new NetworkError()))));
    fakeClock();
    const { container } = render(<App />);
    await tick(TRY_TIMEOUT - 1);
    expect(container.innerHTML).toBe("");
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    expect(me).toHaveBeenCalledTimes(1); // StrictMode double-effect still issues only one request.

    failures.shift()!();
    await tick();
    expect(unreachableShown()).toBe(true);
    expect(inFlight()).toBe(false);
    await tick(FIRST_CHECK_RETRY);
    expect(me).toHaveBeenCalledTimes(2);
    // While in flight, online/visible/click events are ignored and "Try now" retains focus.
    expect(inFlight()).toBe(true);
    const tryNow = screen.getByRole("button", { name: "Try now" }) as HTMLButtonElement;
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    fireEvent.click(tryNow);
    await tick(TRY_TIMEOUT - 1);
    expect(me).toHaveBeenCalledTimes(2);
    expect(inFlight()).toBe(true);
    expect(document.activeElement).toBe(tryNow);

    failures.shift()!();
    await tick(); // Past `SHORTEST_TRY`, so failure surfaces immediately.
    expect(inFlight()).toBe(false);
    expect(vi.getTimerCount()).toBe(1); // Single scheduled retry timer.
    fireEvent.click(tryNow);
    expect(me).toHaveBeenCalledTimes(3);
    expect(vi.getTimerCount()).toBe(2); // Active timeout + `SHORTEST_TRY` timers (no queued backoff timer).
  });

  it("gives up a check that has no answer after the time limit, and says Moot can't be reached", async () => {
    // Simulates a blackholed network or stalled proxy holding the connection open.
    mockServer();
    const signals: AbortSignal[] = [];
    const me = vi.spyOn(api, "me").mockImplementation((signal) => {
      signals.push(signal!);
      return new Promise(() => {});
    });
    fakeClock();
    const { container } = render(<App />);
    await tick(TRY_TIMEOUT - 1);
    expect(container.innerHTML).toBe("");
    expect(signals[0].aborted).toBe(false);
    await tick(1);
    expect(signals[0].aborted).toBe(true);
    expect(unreachableShown()).toBe(true);
    expect(inFlight()).toBe(false);
    // Subsequent retries follow exponential backoff and also abort after `TRY_TIMEOUT`.
    await tick(FIRST_CHECK_RETRY - 1);
    expect(me).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(2);
    expect(inFlight()).toBe(true);
    await tick(TRY_TIMEOUT);
    expect(signals[1].aborted).toBe(true);
    expect(inFlight()).toBe(false);
    await tick(2 * FIRST_CHECK_RETRY - 1);
    expect(me).toHaveBeenCalledTimes(2);
    await tick(1);
    expect(me).toHaveBeenCalledTimes(3);
  });

  it("stops asking once it is gone", async () => {
    mockServer();
    const me = vi.spyOn(api, "me").mockRejectedValue(new NetworkError());
    fakeClock();
    const { unmount } = render(<App />);
    await tick();
    expect(unreachableShown()).toBe(true);
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    unmount();
    await tick(); // Flush jsdom's internal focus timer from "Try now".
    expect(vi.getTimerCount()).toBe(0);
    window.dispatchEvent(new Event("online"));
    setHidden(false);
    await tick(4 * LAST_CHECK_RETRY);
    expect(me).toHaveBeenCalledTimes(1);
  });
});

/** `findBy*` timeout accounting for `SHORTEST_TRY` under real timers. */
const SHOWN = { timeout: SHORTEST_TRY + 1000 };

describe("App, after @quit", () => {
  /** Connects as Alice, runs `@quit`, and waits for the disconnected screen. */
  async function quit(): Promise<MockServer> {
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByText(`Connected as Alice (#${ALICE}).`);
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@quit{Enter}");
    await screen.findByRole("heading", { level: 1, name: LEFT });
    return server;
  }

  it("says the player left, still logged in, with Connect again focused, and no password asked", async () => {
    const server = await quit();
    expect(screen.getByText(STILL_LOGGED_IN)).toBeDefined();
    const again = screen.getByRole("button", { name: "Connect again" });
    expect(document.activeElement).toBe(again);
    expect(screen.getByRole("button", { name: "Log out" })).toBeDefined();
    expect(screen.queryByLabelText("Password")).toBeNull();
    expect(screen.queryByRole("log", { name: "The world" })).toBeNull();
    expect(server.session).not.toBeNull(); // `@quit` preserves the HTTP session.
  });

  it("goes back into the world with Connect again, with no password", async () => {
    const server = await quit();
    const sockets = server.sockets.length;
    await userEvent.click(screen.getByRole("button", { name: "Connect again" }));
    const log = await screen.findByRole("log", { name: "The world" });
    expect(await within(log).findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
    expect(server.sockets.length).toBeGreaterThan(sockets);
    expect(server.socket.url).toMatch(/[?&]fresh=1(&|$)/); // Treated as a fresh session greeting.
    expect(sent(server, "POST", "/api/login")).toHaveLength(0);
    expect(screen.queryByRole("heading", { name: LEFT })).toBeNull();
  });

  it("logs out from there, to the login page", async () => {
    const server = await quit();
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("button", { name: "Log in" })).toBeDefined();
    expect(sent(server, "POST", "/api/logout")).toHaveLength(1);
    expect(server.session).toBeNull();
    expect(screen.queryByRole("alert")?.textContent ?? "").toBe(""); // Voluntary logout shows no error alert.
  });

  it("goes to the login page with Connect again once the session has ended meanwhile", async () => {
    const server = await quit();
    server.session = null; // Simulates logging out in another tab.
    await userEvent.click(screen.getByRole("button", { name: "Connect again" }));
    expect((await screen.findByRole("alert", {}, SHOWN)).textContent).toBe(LOGGED_OUT);
    expect(screen.getByRole("button", { name: "Log in" })).toBeDefined();
  });

  it("says why it could not connect again when the server answers 500, and lets the player try again", async () => {
    const server = await quit();
    const handle = server.handle.bind(server);
    const broken = vi
      .spyOn(server, "handle")
      .mockImplementation((method, url, body) => (url.pathname === "/api/me" ? [500] : handle(method, url, body)));
    const again = screen.getByRole("button", { name: "Connect again" }) as HTMLButtonElement;
    await userEvent.click(again);
    expect((await screen.findByRole("alert", {}, SHOWN)).textContent).toBe(
      "Could not connect again: That did not work. The server answered 500.",
    );
    expect(again.disabled).toBe(false);
    expect(screen.queryByText(CONNECTING_AGAIN)).toBeNull(); // Server responded, so auto-retry stops.
    broken.mockRestore();
    await userEvent.click(again);
    expect(await screen.findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
  });

  it("tries again while Connect again can't reach the server, and then goes into the world", async () => {
    await quit();
    const me = vi.spyOn(api, "me").mockRejectedValueOnce(new NetworkError());
    await userEvent.click(screen.getByRole("button", { name: "Connect again" }));
    expect(await screen.findByText(CONNECTING_AGAIN, {}, SHOWN)).toBe(screen.getByRole("status"));
    expect(screen.getByRole("heading", { level: 1, name: LEFT })).toBeDefined();
    expect(screen.getByText(STILL_LOGGED_IN)).toBeDefined();
    expect(screen.queryByLabelText("Password")).toBeNull();
    window.dispatchEvent(new Event("online")); // Triggers immediate retry.
    const log = await screen.findByRole("log", { name: "The world" });
    expect(await within(log).findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
    expect(me.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(CONNECTING_AGAIN)).toBeNull();
  });

  it("is laid out as the login page is, one column at every width", async () => {
    await quit();
    const left = screen.getByRole("main");
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByRole("button", { name: "Log in" });
    expect(screen.getByRole("main").className).toBe(left.className);
  });
});

describe("App, as a logout waits for the server", () => {
  afterEach(() => {
    vi.useRealTimers();
    // Restore jsdom default visible page state.
    Reflect.deleteProperty(document, "hidden");
    Reflect.deleteProperty(document, "visibilityState");
  });

  /** Advances fake timers by `ms` and flushes pending microtasks. */
  const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
  const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const stillShown = () => screen.queryByRole("heading", { level: 1, name: STILL_LOGGED_IN }) !== null;
  const loginShown = () => screen.queryByRole("button", { name: "Log in" }) !== null;
  const broken = () => new ApiError(500, "That did not work. The server answered 500.", undefined);

  /** Renders `App` connected as Alice. */
  async function playing(): Promise<MockServer> {
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    await screen.findByText(`Connected as Alice (#${ALICE}).`);
    return server;
  }

  /** Renders `App` connected as Alice and runs `@quit`. */
  async function quit(): Promise<MockServer> {
    const server = await playing();
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@quit{Enter}");
    await screen.findByRole("heading", { level: 1, name: LEFT });
    return server;
  }

  /** Clicks Log out via the account menu using `fireEvent` so it works under fake timers. */
  function logOutFromMenu() {
    const header = screen.getAllByRole("banner")[0];
    fireEvent.click(within(header).getByRole("button", { expanded: false, name: /\(#\d+\)$/ }));
    fireEvent.click(within(screen.getByRole("group", { name: "Account" })).getByRole("button", { name: "Log out" }));
  }

  const logOutFromLeft = () => fireEvent.click(screen.getByRole("button", { name: "Log out" }));

  /** Stubs `api.logout` to reject with each error in `failures` before succeeding against the mock server. */
  function failing(...failures: Error[]) {
    const logout = vi.spyOn(api, "logout");
    for (const failure of failures) logout.mockRejectedValueOnce(failure);
    return logout;
  }

  /** Observes DOM mutations and returns whether the "still logged in" screen ever mounted. */
  function watchForStillLoggedIn(): () => boolean {
    let shown = false;
    const observer = new MutationObserver(() => (shown ||= stillShown()));
    observer.observe(document.body, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      return shown;
    };
  }

  for (const [from, start, logOut] of [
    ["the workspace's account menu", playing, logOutFromMenu],
    ["the page after @quit", quit, logOutFromLeft],
  ] as const) {
    it(`says the player is still logged in while a logout from ${from} can't reach the server, then logs out`, async () => {
      const server = await start();
      const logout = failing(new NetworkError(), new NetworkError());
      fakeClock();
      logOut();
      await tick();
      expect(logout).toHaveBeenCalledTimes(1);
      expect(stillShown()).toBe(true);
      expect(screen.getByRole("status").textContent).toBe(LOGGING_OUT_AGAIN);
      expect(loginShown()).toBe(false);
      expect(server.session).not.toBeNull(); // Session remains active until server confirms logout.
      expect(screen.queryByRole("log", { name: "The world" })).toBeNull();
      await tick(FIRST_CHECK_RETRY - 1);
      expect(logout).toHaveBeenCalledTimes(1);
      await tick(1);
      expect(logout).toHaveBeenCalledTimes(2);
      expect(stillShown()).toBe(true);
      await tick(2 * FIRST_CHECK_RETRY);
      expect(logout).toHaveBeenCalledTimes(3);
      expect(server.session).toBeNull();
      expect(loginShown()).toBe(true);
      expect(stillShown()).toBe(false);
      expect(screen.getByRole("alert").textContent).toBe("");
      await tick(4 * LAST_CHECK_RETRY);
      window.dispatchEvent(new Event("online"));
      expect(logout).toHaveBeenCalledTimes(3);
    });

    it(`goes straight to the login page when the server confirms a logout from ${from}`, async () => {
      const server = await start();
      const logout = failing();
      const stillLoggedIn = watchForStillLoggedIn();
      logOut();
      expect(await screen.findByRole("button", { name: "Log in" })).toBeDefined();
      expect(logout).toHaveBeenCalledTimes(1);
      expect(server.session).toBeNull();
      expect(stillLoggedIn()).toBe(false);
    });

    it(`says the player is still logged in when a logout from ${from} has no answer after the time limit`, async () => {
      const server = await start();
      const signals: AbortSignal[] = [];
      const logout = vi
        .spyOn(api, "logout")
        .mockImplementationOnce((signal) => {
          signals.push(signal!);
          return new Promise(() => {}); // Stalled request.
        })
        .mockRejectedValue(new NetworkError());
      fakeClock();
      logOut();
      await tick(TRY_TIMEOUT - 1);
      expect(stillShown()).toBe(false);
      expect(signals[0].aborted).toBe(false);
      await tick(1);
      // Aborted before any Set-Cookie response arrives, so the session stays active.
      expect(signals[0].aborted).toBe(true);
      expect(stillShown()).toBe(true);
      expect(screen.getByRole("status").textContent).toBe(LOGGING_OUT_AGAIN);
      expect(server.session).not.toBeNull();
      expect(loginShown()).toBe(false);
      await tick(FIRST_CHECK_RETRY);
      expect(logout).toHaveBeenCalledTimes(2);
      await tick(SHORTEST_TRY);
      // "Stay logged in" returns to the `@quit` screen with enabled actions.
      fireEvent.click(screen.getByRole("button", { name: "Stay logged in" }));
      expect(screen.getByRole("heading", { level: 1, name: LEFT })).toBeDefined();
      const buttons = ["Connect again", "Log out"].map(
        (name) => screen.getByRole("button", { name }) as HTMLButtonElement,
      );
      expect(buttons.map((button) => button.disabled)).toEqual([false, false]);
    });

    it(`says what went wrong for a 500 or a 403 to a logout from ${from}, and Try now asks again`, async () => {
      for (const [status, reply] of [
        [500, undefined],
        [403, { error: "Forbidden." }],
      ] as const) {
        const server = await start();
        const handle = server.handle.bind(server);
        const refusing = vi
          .spyOn(server, "handle")
          .mockImplementation((method, url, body) =>
            url.pathname === "/api/logout" ? [status, reply] : handle(method, url, body),
          );
        logOut();
        const alert = await screen.findByRole("alert", {}, SHOWN);
        const said = status === 500 ? "That did not work. The server answered 500." : "Forbidden.";
        expect(alert.textContent, String(status)).toBe(`Could not log out: ${said}`);
        expect(stillShown()).toBe(true);
        expect(screen.queryByRole("status")).toBeNull(); // Server responded, so auto-retry stops.
        expect(loginShown()).toBe(false);
        expect(server.session).not.toBeNull();
        fireEvent.click(screen.getByRole("button", { name: "Try now" }));
        await waitFor(() => expect(sent(server, "POST", "/api/logout")).toHaveLength(2));
        expect((await screen.findByRole("alert", {}, SHOWN)).textContent).toBe(`Could not log out: ${said}`);
        refusing.mockRestore();
        fireEvent.click(screen.getByRole("button", { name: "Try now" }));
        expect(await screen.findByRole("button", { name: "Log in" })).toBeDefined();
        expect(server.session).toBeNull();
        cleanup();
      }
    });
  }

  it("stops the socket before it asks the server, so that only the logout's answer moves the page", async () => {
    const server = await playing();
    const socket = server.socket;
    let closedFirst: number | null | undefined;
    vi.spyOn(api, "logout").mockImplementation(() => {
      closedFirst = socket.closedWith?.code;
      return Promise.reject(broken());
    });
    logOutFromMenu();
    await screen.findByRole("heading", { level: 1, name: STILL_LOGGED_IN });
    expect(closedFirst).toBe(CLOSE_LEAVING);
  });

  it("asks once for two presses of Log out while the first waits", async () => {
    const server = await playing();
    let answer = () => {};
    const logout = vi.spyOn(api, "logout").mockImplementation(() => new Promise((done) => (answer = () => done({}))));
    logOutFromMenu();
    fireEvent.click(within(screen.getByRole("group", { name: "Account" })).getByRole("button", { name: "Log out" }));
    expect(logout).toHaveBeenCalledTimes(1);
    answer();
    expect(await screen.findByRole("button", { name: "Log in" })).toBeDefined();
    expect(server.session).not.toBeNull(); // Stub resolved without hitting the mock server.
  });

  it("stays logged in with Stay logged in, on the page after @quit, and tries no more", async () => {
    const server = await playing();
    const logout = failing(new NetworkError());
    fakeClock();
    logOutFromMenu();
    await tick();
    expect(stillShown()).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Stay logged in" }));
    expect(screen.getByRole("heading", { level: 1, name: LEFT })).toBeDefined();
    expect(screen.getByText(STILL_LOGGED_IN)).toBeDefined();
    await tick(4 * LAST_CHECK_RETRY);
    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(1);
    expect(server.session).not.toBeNull();
    // Reconnecting works since the session was kept.
    vi.useRealTimers();
    await userEvent.click(screen.getByRole("button", { name: "Connect again" }));
    const log = await screen.findByRole("log", { name: "The world" });
    expect(await within(log).findByText(`Connected as Alice (#${ALICE}).`)).toBeDefined();
  });

  it("asks again at once when the browser is online or the page is shown again", async () => {
    await quit();
    const logout = vi.spyOn(api, "logout").mockRejectedValue(new NetworkError());
    fakeClock();
    logOutFromLeft();
    await tick();
    expect(logout).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event("online"));
    expect(logout).toHaveBeenCalledTimes(2);
    await tick(SHORTEST_TRY); // Wait for the in-flight indicator to clear before next retry.
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(logout).toHaveBeenCalledTimes(3);
    await tick();
    expect(stillShown()).toBe(true);
  });

  it("stops trying once the page is gone", async () => {
    await quit();
    const logout = vi.spyOn(api, "logout").mockRejectedValue(new NetworkError());
    fakeClock();
    logOutFromLeft();
    await tick();
    expect(stillShown()).toBe(true);
    cleanup();
    await tick(); // Flush jsdom's internal focus timer from "Try now".
    expect(vi.getTimerCount()).toBe(0);
    window.dispatchEvent(new Event("online"));
    await tick(4 * LAST_CHECK_RETRY);
    expect(logout).toHaveBeenCalledTimes(1);
  });
});
