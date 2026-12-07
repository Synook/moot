// Tests for the terms-acceptance gate (`accept_terms`) above the command line, which restricts commands to `@quit`,
// `@abort`, and `help` until accepted.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ACCEPT_TERMS, ALICE, MOCK_HELP } from "../../mock/server";
import { GUIDE_TAB, TERMS_PATH } from "../../moot";
import { aboveCommandLine, clickPrevented, mockServer, sent, startIn, withoutRoutes } from "../../test/helpers";
import { GATE_HINT, GATE_PLACEHOLDER, GATE_REFUSED } from "./Console";

/** Renders the app logged in as Alice with active terms (unaccepted by default) and waits for connection. */
async function connectedConsole({ accepted = false, roomEvents = false } = {}) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents });
  server.terms = "Be kind.";
  if (accepted) server.acceptTerms(server.accounts[1]);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, log, input };
}

const gate = () => screen.queryByRole("region", { name: "Accept the terms" });
/** Returns command lines sent over the console WebSocket. */
const lines = (server: ReturnType<typeof mockServer>) =>
  (server.socket.sent as { type: string; line?: string }[]).flatMap((m) => (m.type === "command" ? [m.line] : []));

describe("Console, the terms' gate", () => {
  it("shows above the command line as the server says the terms wait, with a link to them and Accept", async () => {
    const { log, input } = await connectedConsole();
    const block = await screen.findByRole("region", { name: "Accept the terms" });
    expect(within(block).getByText(ACCEPT_TERMS)).toBeDefined();
    // Native anchor targeting the shared guide tab with rel="opener" so the terms page hides its "Open Moot" link
    // (which would otherwise open a duplicate session and steal this window's connection).
    const link = within(block).getByRole("link", { name: "Read them" });
    const open = vi.spyOn(window, "open");
    const attributes = [link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel")];
    expect(attributes).toEqual([TERMS_PATH, GUIDE_TAB, "opener"]);
    expect(clickPrevented(link)).toBe(false);
    expect(open).not.toHaveBeenCalled();
    expect(gate()).toBe(block);
    expect(within(block).getByRole("button", { name: "Accept" })).toBeDefined();
    expect(aboveCommandLine(input.closest("form")!)).toBe(block);
    // Replaces the top terms banner and logs the notice once in the transcript.
    expect(screen.queryByRole("region", { name: "The terms" })).toBeNull();
    expect(within(log).getAllByText(ACCEPT_TERMS)).toHaveLength(1);
    expect(input.placeholder).toBe(GATE_PLACEHOLDER);
    expect(document.getElementById(input.getAttribute("aria-describedby")!)?.textContent).toBe(GATE_HINT);
  });

  it("sends only @quit, @abort and help, keeping any other line where it is, and says why", async () => {
    const { server, log, input } = await connectedConsole();
    await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.type(input, "look{Enter}");
    expect(input.value).toBe("look");
    expect(within(gate()!).getByRole("status").textContent).toBe(GATE_REFUSED);
    expect(lines(server)).toEqual([]);

    await userEvent.clear(input);
    await userEvent.type(input, "help{Enter}");
    expect(input.value).toBe("");
    await within(log).findByText(MOCK_HELP);
    expect(within(gate()!).getByRole("status").textContent).toBe(GATE_HINT);
    await userEvent.type(input, "@abort{Enter}");
    await userEvent.type(input, "@QUIT{Enter}");
    expect(lines(server)).toEqual(["help", "@abort", "@QUIT"]);
  });

  it("offers no command or thing the server would refuse", async () => {
    const { input } = await connectedConsole();
    await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.type(input, "@");
    expect(screen.queryByRole("listbox")).toBeNull(); // None of Alice's @ commands are allowed while gated.
    await userEvent.clear(input);
    await userEvent.type(input, "get ");
    await userEvent.keyboard("{Tab}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(input.value).toBe("get ");
  });

  it.each([
    ["taken away", (server: ReturnType<typeof mockServer>) => (server.terms = "")],
    ["accepted in another window", (server: ReturnType<typeof mockServer>) => server.acceptTerms(server.accounts[1])],
  ])("lifts, and sends the line it held, once the server no longer waits for the terms: %s", async (_, change) => {
    const { server, input } = await connectedConsole();
    await screen.findByRole("region", { name: "Accept the terms" });
    change(server); // Server-side change without a push notification.
    const asked = sent(server, "GET", "/api/me").length;
    await userEvent.type(input, "look{Enter}");
    await waitFor(() => expect(gate()).toBeNull());
    expect(sent(server, "GET", "/api/me").length).toBeGreaterThan(asked);
    await waitFor(() => expect(lines(server)).toEqual(["look"]));
    expect(input.value).toBe("");
    expect(input.placeholder).toBe("");
  });

  it("asks whether the terms still wait, holding a line, and keeps holding it while they do", async () => {
    const { server, input } = await connectedConsole();
    await screen.findByRole("region", { name: "Accept the terms" });
    const asked = sent(server, "GET", "/api/me").length;
    await userEvent.type(input, "look{Enter}");
    await waitFor(() => expect(sent(server, "GET", "/api/me").length).toBeGreaterThan(asked));
    await screen.findByRole("region", { name: "Accept the terms" });
    expect(input.value).toBe("look");
    expect(lines(server)).toEqual([]);
  });

  it("says once in the transcript what the server says again, refusing a line, while it shows", async () => {
    const { server, log } = await connectedConsole();
    await screen.findByRole("region", { name: "Accept the terms" });
    // Duplicate refusal from a concurrent command or another tab.
    server.socket.emit({ type: "system", kind: "accept_terms", text: ACCEPT_TERMS });
    server.socket.emit({ type: "system", text: "A line after it." });
    await within(log).findByText("A line after it.");
    expect(within(log).getAllByText(ACCEPT_TERMS)).toHaveLength(1);
    expect(gate()).not.toBeNull();
  });

  it("accepts the terms with Accept, asks again who is playing, and lifts the gate", async () => {
    const { server, input } = await connectedConsole();
    const block = await screen.findByRole("region", { name: "Accept the terms" });
    const asked = sent(server, "GET", "/api/me").length;
    await userEvent.click(within(block).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(gate()).toBeNull());
    expect(sent(server, "POST", "/api/account/accept").map((r) => r.body)).toEqual([{}]);
    expect(sent(server, "GET", "/api/me").length).toBeGreaterThan(asked);
    const accept = server.log.indexOf("POST /api/account/accept");
    expect(server.log.lastIndexOf("GET /api/me")).toBeGreaterThan(accept); // /api/me must refresh after accept.
    expect(server.accounts[1].accepted?.hash).toBe(server.termsHash());
    expect(screen.queryByRole("region", { name: "The terms" })).toBeNull(); // Top terms banner stays hidden.
    expect(input.placeholder).toBe("");
    await userEvent.type(input, "look{Enter}");
    expect(lines(server)).toEqual(["look"]);
  });

  it("starts again saying what the command line takes, when terms that change again bring it back", async () => {
    const { server, log, input } = await connectedConsole();
    let block = await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.type(input, "look{Enter}");
    expect(within(block).getByRole("status").textContent).toBe(GATE_REFUSED);
    await userEvent.click(within(block).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(gate()).toBeNull());

    server.terms = "Be kind, and tidy.";
    server.socket.emit({ type: "system", kind: "accept_terms", text: ACCEPT_TERMS });
    block = await screen.findByRole("region", { name: "Accept the terms" });
    expect(within(block).getByRole("status").textContent).toBe(GATE_HINT);
    expect(within(log).getAllByText(ACCEPT_TERMS)).toHaveLength(2); // Logged once per gate appearance.
  });

  it("says why the terms were not accepted, and stays", async () => {
    const { server } = await connectedConsole();
    withoutRoutes(server, /^\/api\/account\/accept$/);
    const block = await screen.findByRole("region", { name: "Accept the terms" });
    await userEvent.click(within(block).getByRole("button", { name: "Accept" }));
    expect((await within(block).findByRole("alert")).textContent).toBe("Not accepted: That did not work. The server answered 404.");
    expect(gate()).toBe(block);
  });

  it("goes up when a line is refused, the terms having changed meanwhile, and the ways out do not go", async () => {
    const { server, log, input } = await connectedConsole({ accepted: true, roomEvents: true });
    await userEvent.type(input, "look{Enter}");
    const card = await within(log).findByRole("region", { name: "The First Room" });
    const row = screen.getByRole("navigation", { name: "Exits" });
    expect(within(row).getByRole("button", { name: "north" })).toBeDefined();
    expect(gate()).toBeNull();

    server.terms = "Be kind, and tidy.";
    await userEvent.type(input, "look{Enter}");
    await screen.findByRole("region", { name: "Accept the terms" });
    expect(within(log).getAllByText(ACCEPT_TERMS)).toHaveLength(1);
    expect(screen.queryByRole("navigation", { name: "Exits" })).toBeNull();
    // Room cards contain only object name buttons; exits live solely in the Exits row.
    expect(within(card).getAllByRole("button").every((b) => b.dataset.part !== undefined)).toBe(true);
    expect(within(card).queryByRole("button", { name: "north" })).toBeNull();
  });

  it("is not there while the player has accepted the terms as they are", async () => {
    const { log, input } = await connectedConsole({ accepted: true });
    await userEvent.type(input, "help{Enter}");
    await within(log).findByText(MOCK_HELP);
    expect(gate()).toBeNull();
    expect(within(log).queryByText(ACCEPT_TERMS)).toBeNull();
    expect(input.placeholder).toBe("");
  });
});
