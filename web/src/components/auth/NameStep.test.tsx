// Tests for the OIDC sign-up name-selection step (`/?signup=oidc`).

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App";
import { acceptFirst, FLOW_MS, MOCK_INVITE, MOCK_WORLD, signInFirst, SIGNUP_CLOSED } from "../../mock/server";
import { mockServer, openAt, sent } from "../../test/helpers";
import { NOTHING_WAITS } from "./NameStep";

const PROVIDER = "Keycloak";
const ROBIN = { subject: "robin-1", username: "Robin" };

const nameForm = () => screen.findByRole("form", { name: "Choose your name" });

afterEach(() => openAt("/"));

describe("NameStep", () => {
  it("says who the provider says they are, starts with the login made from that, and Join makes the player", async () => {
    const server = mockServer({ provider: PROVIDER });
    const landing = server.signInWithProvider(ROBIN);
    expect(landing).toBe("/?signup=oidc");
    openAt(landing);
    render(<App />);
    const form = await nameForm();
    expect(screen.getByRole("heading", { level: 1, name: "Choose your name" })).toBeDefined();
    expect(screen.getByText(`You logged in with ${PROVIDER} as Robin. Choose your name here.`)).toBeDefined();
    expect(within(form).getByLabelText("Login")).toHaveProperty("value", "Robin");
    expect(screen.queryByRole("region", { name: "Invite" })).toBeNull();
    expect(location.search).toBe(""); // query params cleared so reload does not replay arrival

    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect(await screen.findByText(/^Robin \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup/oidc").map((r) => r.body)).toEqual([{ login: "Robin" }]);
    const robin = server.accounts.find((a) => a.login === "robin")!;
    expect([robin.password, robin.identity]).toEqual([null, { provider: PROVIDER, ...ROBIN }]);
    expect(server.pending).toBeNull();
  });

  it("says whose world they are invited to, and the invitation's note, which Join takes a use of", async () => {
    const server = mockServer({ provider: PROVIDER });
    server.signupOpen = false;
    openAt(server.signInWithProvider(ROBIN, { invite: MOCK_INVITE }));
    render(<App />);
    await nameForm();
    const invitation = await screen.findByRole("region", { name: "Invite" });
    expect(within(invitation).getByText(`You're invited to ${MOCK_WORLD}.`)).toBeDefined();
    expect(within(invitation).getByText("For the Tuesday group.")).toBeDefined();
    await userEvent.clear(screen.getByLabelText("Login"));
    await userEvent.type(screen.getByLabelText("Login"), "Robin_Hood{Enter}");
    expect(await screen.findByText(/^Robin_Hood \(#\d+\)$/)).toBeDefined();
    expect(server.invites[0]).toMatchObject({ uses_left: 2, used_by: ["robin_hood"] });
  });

  it("starts with an empty login when none could be made from what the provider says", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider({ subject: "x-1", username: "42" }));
    render(<App />);
    expect(within(await nameForm()).getByLabelText("Login")).toHaveProperty("value", "");
    expect(screen.getByText(`You logged in with ${PROVIDER} as 42. Choose your name here.`)).toBeDefined();
  });

  it("says nothing of a username the provider did not give", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider({ subject: "x-1", username: null }));
    render(<App />);
    await nameForm();
    expect(screen.getByText(`You logged in with ${PROVIDER}. Choose your name here.`)).toBeDefined();
  });

  it("shows why Join was refused, and stays", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider({ subject: "a-2", username: "alice" }));
    render(<App />);
    const form = await nameForm();
    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect((await within(form).findByRole("alert")).textContent).toBe("That login is taken.");
    await userEvent.clear(within(form).getByLabelText("Login"));
    await userEvent.type(within(form).getByLabelText("Login"), "9lives{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toMatch(/^A login is 2 to 24 letters/);

    // Sign-up closed concurrently; keep the form open so the error stays visible.
    server.signupOpen = false;
    await userEvent.clear(within(form).getByLabelText("Login"));
    await userEvent.type(within(form).getByLabelText("Login"), "Alicia{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(SIGNUP_CLOSED);
    expect(screen.getByRole("form", { name: "Choose your name" })).toBeDefined();
  });

  it("goes back to the login page, saying so, when the sign-up has waited too long", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider(ROBIN));
    render(<App />);
    const form = await nameForm();
    server.pending!.at -= FLOW_MS + 1000;
    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect((await screen.findByRole("alert")).textContent).toBe(signInFirst(PROVIDER));
    expect(screen.queryByRole("form", { name: "Choose your name" })).toBeNull();
    expect(await screen.findByRole("link", { name: `Log in with ${PROVIDER}` })).toBeDefined();
    expect(screen.getByLabelText("Password")).toBeDefined();
  });

  it("goes back to the login page when nothing waits for a name", async () => {
    mockServer({ provider: PROVIDER });
    openAt("/?signup=oidc");
    render(<App />);
    expect((await screen.findByRole("alert")).textContent).toBe(NOTHING_WAITS);
    expect(screen.queryByRole("form", { name: "Choose your name" })).toBeNull();
    expect(location.search).toBe("");
  });

  it("goes back to the login page with Back", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider(ROBIN));
    render(<App />);
    await userEvent.click(within(await nameForm()).getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("link", { name: `Log in with ${PROVIDER}` })).toBeDefined();
    expect(screen.getByRole("alert").textContent).toBe("");
  });

  it("has the box where the world asks whoever signs up to agree, and Join waits for it", async () => {
    const server = mockServer({ provider: PROVIDER });
    server.minAge = 13;
    server.terms = "Be kind.";
    openAt(server.signInWithProvider(ROBIN));
    render(<App />);
    const form = await nameForm();
    const box = within(form).getByRole("checkbox", { name: "I am at least 13 and accept the terms" });
    expect(within(form).getByRole("link", { name: "terms" }).getAttribute("href")).toBe("/terms");
    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect(within(form).getByRole("alert").textContent).toBe(
      "Tick the box to sign up. You must be at least 13 and accept the terms.",
    );
    expect(document.activeElement).toBe(box);
    expect(sent(server, "POST", "/api/signup/oidc")).toHaveLength(0);

    await userEvent.click(box);
    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect(await screen.findByText(/^Robin \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup/oidc").map((r) => r.body)).toEqual([{ login: "Robin", accept: true }]);
    expect(server.accounts.find((a) => a.login === "robin")?.accepted).toBeDefined();
  });

  it("shows the server's refusal of a Join without accept", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider(ROBIN));
    render(<App />);
    const form = await nameForm();
    expect(within(form).queryByRole("checkbox")).toBeNull();
    server.minAge = 13; // enabled after initial /api/auth load
    await userEvent.click(within(form).getByRole("button", { name: "Join" }));
    expect((await within(form).findByRole("alert")).textContent).toBe("You must be at least 13 to sign up.");
    expect(acceptFirst({ min_age: 13, terms: false })).toBe("You must be at least 13 to sign up.");
    expect(server.accounts.some((a) => a.login === "robin")).toBe(false);
  });

  it("logs in someone whose account is linked already, with no name to choose", async () => {
    const server = mockServer({ provider: PROVIDER });
    openAt(server.signInWithProvider(ROBIN));
    server.handle("POST", new URL("http://mock/api/signup/oidc"), { login: "Robin" });
    server.session = null;
    expect(server.signInWithProvider(ROBIN)).toBe("/");
    openAt("/");
    render(<App />);
    expect(await screen.findByText(/^Robin \(#\d+\)$/)).toBeDefined();
  });
});
