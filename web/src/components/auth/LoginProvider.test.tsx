// Tests for Login auth-mode variations from `GET /api/auth` (password-only,
// password + OIDC, OIDC-only) and OIDC redirect error/linked arrivals.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App";
import { MOCK_INVITE, MOCK_PASSWORD, MOCK_WORLD } from "../../mock/server";
import { logOut, mockServer, openAt, sent, signupForm, withoutRoutes } from "../../test/helpers";
import { INVITE_NO_GOOD, SIGNUP_CLOSED_HERE } from "./Login";

const PASSWORD = "a long password";
const PROVIDER = "Keycloak";
const ROBIN = { subject: "robin-1", username: "Robin" };

async function fillIn(login: string, password = PASSWORD) {
  await userEvent.type(await screen.findByLabelText("Login"), login);
  await userEvent.type(screen.getByLabelText("Password"), password);
}

/** Return labels of all buttons in the password form in DOM order. */
const buttons = () =>
  within(screen.getByRole("form"))
    .getAllByRole("button")
    .map((b) => b.textContent);

/** Find the OIDC login link. */
const providerLink = () => screen.findByRole("link", { name: `Log in with ${PROVIDER}` });
/** Find the OIDC sign-up link in the "New here?" section. */
const providerSignup = () => screen.findByRole("link", { name: `Sign up with ${PROVIDER}` });

/** Return the text content of headings, labels, buttons, links, and paragraphs in a named region in DOM order. */
const inOrder = (name: string) =>
  Array.from(screen.getByRole("region", { name }).querySelectorAll("h2, label, button, a, p")).map(
    (e) => e.textContent,
  );

afterEach(() => openAt("/"));

describe("Login, as the server says one signs in", () => {
  it("names the world, and is the password form alone without a provider", async () => {
    const server = mockServer();
    server.worldName = "Moot for Friends";
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1, name: "Log in to Moot for Friends" })).toBeDefined();
    expect(sent(server, "GET", "/api/auth").length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: /^Sign (in|up) with/ })).toBeNull();
    expect(screen.queryByText("or")).toBeNull(); // no divider when only one auth method exists
    expect(buttons()).toEqual(["Log in"]);
    expect(screen.getByRole("button", { name: "Log in" }).className).toMatch(/primary/);
    expect(inOrder("New here?")).toEqual(["New here?", "Sign up"]);
    expect(document.activeElement).toBe(screen.getByLabelText("Login"));
  });

  it("is as it was where the server does not say how one signs in", async () => {
    const server = mockServer();
    withoutRoutes(server, /^\/api\/auth$/);
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1, name: "Log in to Moot" })).toBeDefined();
    expect(screen.queryByRole("link", { name: /^Log in with/ })).toBeNull();
    await fillIn("alice", MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });

  it("offers the form first, or the provider's; and to sign up, either, the name chosen after", async () => {
    mockServer({ provider: PROVIDER });
    render(<App />);
    const link = await providerLink();
    expect(link.getAttribute("href")).toBe("/auth/oidc/login");
    expect(inOrder("Log in")).toEqual(["Log in", "Login", "Password", "", "Log in", "or", `Log in with ${PROVIDER}`]);
    expect(buttons()).toEqual(["Log in"]);
    // Password form submit is primary; OIDC link stays secondary.
    expect(screen.getByRole("button", { name: "Log in" }).className).toMatch(/primary/);
    expect(link.className).not.toMatch(/primary/);
    expect(inOrder("New here?")).toEqual([
      "New here?",
      "Sign up",
      "or",
      `Sign up with ${PROVIDER}`,
      "You choose your name after.",
    ]);
    expect((await providerSignup()).getAttribute("href")).toBe("/auth/oidc/login");
    await fillIn("alice", MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });

  it("offers no sign-up with it where sign-up is closed, but signs in with it", async () => {
    const server = mockServer({ provider: PROVIDER });
    server.signupOpen = false;
    render(<App />);
    await providerLink();
    expect(inOrder("New here?")).toEqual(["New here?", SIGNUP_CLOSED_HERE]);
    expect(screen.queryByRole("link", { name: `Sign up with ${PROVIDER}` })).toBeNull();
  });

  it("carries the invitation to the provider, and says whose world it is", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    mockServer({ provider: PROVIDER });
    render(<App />);
    const invitation = await screen.findByRole("region", { name: "Invite" });
    expect(within(invitation).getByText(`You're invited to ${MOCK_WORLD}.`)).toBeDefined();
    // Invite landing defaults to the sign-up view and preserves the invite code on OIDC links.
    expect((await providerSignup()).getAttribute("href")).toBe(`/auth/oidc/login?invite=${MOCK_INVITE}`);
    const form = await signupForm();
    expect(form.nextElementSibling?.textContent).toBe("or");
    expect(screen.queryByRole("region", { name: "Log in" })).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Back to log in" }));
    expect((await providerLink()).getAttribute("href")).toBe(`/auth/oidc/login?invite=${MOCK_INVITE}`);
  });

  it("carries no invitation that is no good now", async () => {
    openAt("/?invite=spent");
    mockServer({ provider: PROVIDER });
    render(<App />);
    expect(await screen.findByText(INVITE_NO_GOOD)).toBeDefined();
    expect((await providerLink()).getAttribute("href")).toBe("/auth/oidc/login");
  });

  it("keeps the password behind Use a password where the world makes no accounts with one, to log in only", async () => {
    const server = mockServer({ provider: PROVIDER, oidcOnly: true });
    render(<App />);
    const link = await providerLink();
    expect(link.className).toMatch(/primary/);
    expect(inOrder("Log in")).toEqual(["Log in", `Log in with ${PROVIDER}`, "Use a password"]);
    expect(screen.queryByRole("form")).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    // In OIDC-only worlds, sign-up goes exclusively through the provider.
    expect(inOrder("New here?")).toEqual(["New here?", `Sign up with ${PROVIDER}`, "You choose your name after."]);
    await userEvent.click(screen.getByRole("button", { name: "Use a password" }));
    expect(buttons()).toEqual(["Log in"]);
    expect(document.activeElement).toBe(screen.getByLabelText("Login"));
    await fillIn("merlin", MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(/^Merlin \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup")).toHaveLength(0);
  });

  it("with an invitation where the world makes no accounts with passwords, signs up only through the provider", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    mockServer({ provider: PROVIDER, oidcOnly: true });
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    expect((await providerLink()).getAttribute("href")).toBe(`/auth/oidc/login?invite=${MOCK_INVITE}`);
    expect((await providerSignup()).getAttribute("href")).toBe(`/auth/oidc/login?invite=${MOCK_INVITE}`);
    await userEvent.click(screen.getByRole("button", { name: "Use a password" }));
    expect(buttons()).toEqual(["Log in"]);
    expect(screen.queryByRole("form", { name: "Sign up" })).toBeNull();
  });

  it("says to sign in with the provider for an account with no password", async () => {
    const server = mockServer({ provider: PROVIDER });
    server.signInWithProvider(ROBIN);
    server.handle("POST", new URL("http://mock/api/signup/oidc"), { login: "Robin" });
    server.session = null;
    render(<App />);
    await fillIn("robin");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(`That account has no password. Log in with ${PROVIDER}.`)).toBeDefined();
  });

  it("shows the message it came with where the password form is hidden", async () => {
    const server = mockServer({ provider: PROVIDER, oidcOnly: true });
    openAt(server.signInWithProvider(ROBIN));
    server.pending = null; // simulate expired pending OIDC sign-up
    render(<App />);
    expect(await screen.findByText(/^No sign-up is waiting for a name\./)).toBeDefined();
    expect(await providerLink()).toBeDefined();
  });
});

describe("Login, back from the provider", () => {
  const said: [string, string][] = [
    [
      "signup-closed",
      `No player here logs in with that account at ${PROVIDER}. Sign-up is closed, so ask a wizard for an invite.`,
    ],
    ["identity-taken", `That account at ${PROVIDER} already logs in to another player here.`],
    ["already-linked", `This account is already linked to another account at ${PROVIDER}. Unlink that one first.`],
    ["rate-limited", "Too many attempts to log in. Wait a minute, then try again."],
    ["disabled", "This account is disabled."],
    ["oidc", `Logging in with ${PROVIDER} did not work. Try again.`],
    ["something-new", `Logging in with ${PROVIDER} did not work. Try again.`],
  ];

  it.each(said)("says what went wrong, for error=%s, and takes it out of the address", async (error, text) => {
    openAt(`/?error=${error}`);
    mockServer({ provider: PROVIDER });
    render(<App />);
    const notice = await screen.findByText(text);
    expect(notice.getAttribute("role")).toBe("alert");
    expect(location.search).toBe("");
    expect(await providerLink()).toBeDefined();
  });

  it("says the account is disabled, back from the provider as a disabled player", async () => {
    const server = mockServer({ provider: PROVIDER });
    server.signInWithProvider(ROBIN);
    server.handle("POST", new URL("http://mock/api/signup/oidc"), { login: "Robin" });
    server.session = null;
    server.accounts.find((a) => a.login === "robin")!.disabled = true;
    const landing = server.signInWithProvider(ROBIN);
    expect([landing, server.session]).toEqual(["/?error=disabled", null]);
    openAt(landing);
    render(<App />);
    expect((await screen.findByText("This account is disabled.")).getAttribute("role")).toBe("alert");
    expect(location.search).toBe("");
  });

  it("says why an invitation was refused, as its probe says, and not twice", async () => {
    openAt("/?error=invite&invite=spent");
    const server = mockServer({ provider: PROVIDER });
    render(<App />);
    expect(
      await screen.findByText(
        "That invite no longer works. It is used up, expired or revoked. Ask for another.",
      ),
    ).toBeDefined();
    expect(sent(server, "GET", "/api/invite/spent")).not.toHaveLength(0);
    expect(screen.queryByText(INVITE_NO_GOOD)).toBeNull();
    expect(location.search).toBe("");
    expect((await providerLink()).getAttribute("href")).toBe("/auth/oidc/login");
  });

  it("offers an invitation the probe says is good again", async () => {
    openAt(`/?error=invite&invite=${MOCK_INVITE}`);
    mockServer({ provider: PROVIDER });
    render(<App />);
    expect(await screen.findByText("Signing up with that invite did not work. Try again.")).toBeDefined();
    expect(screen.getByRole("region", { name: "Invite" })).toBeDefined();
    expect((await providerSignup()).getAttribute("href")).toBe(`/auth/oidc/login?invite=${MOCK_INVITE}`);
  });

  it("says so of an invitation's link that came without its code", async () => {
    openAt("/?error=invite");
    mockServer({ provider: PROVIDER });
    render(<App />);
    expect(
      await screen.findByText("That invite link is incomplete. Ask for it again."),
    ).toBeDefined();
  });

  it("says the account is linked, when the session has ended meanwhile", async () => {
    openAt("/?linked=1");
    mockServer({ provider: PROVIDER });
    render(<App />);
    const notice = await screen.findByText(`Linked. You can log in with ${PROVIDER} now.`);
    expect(notice.getAttribute("role")).toBe("status");
    expect(location.search).toBe("");
  });

  it("says nothing more of it once in, nor once logged out again", async () => {
    openAt("/?error=oidc");
    mockServer({ provider: PROVIDER });
    render(<App />);
    await screen.findByText(`Logging in with ${PROVIDER} did not work. Try again.`);
    await fillIn("alice", MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
    expect(screen.queryByRole("group", { name: "Account" })).toBeNull(); // arrival error does not open AccountMenu after login
    await logOut();
    await providerLink();
    expect(screen.queryByText(`Logging in with ${PROVIDER} did not work. Try again.`)).toBeNull();
  });
});
