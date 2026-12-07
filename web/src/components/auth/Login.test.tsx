// Tests for the Login and sign-up page: login/signup toggle, invites, closed
// signup, age/terms consent, passkey options, and footer links.

import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import {
  acceptFirst,
  ALICE,
  INVITE_UNKNOWN,
  lookAlikeRefusal,
  MOCK_INVITE,
  MOCK_PASSWORD,
  MOCK_VERSION,
  MOCK_WORLD,
  NAME_TAKEN,
  SIGNUP_CLOSED,
  TOO_MANY_ACCOUNTS,
} from "../../mock/server";
import { logOut, mockServer, openAt, sent, signupForm, signUp, withoutRoutes } from "../../test/helpers";
import { PASSWORDS_DIFFER } from "./AccountMenu";
import { consentRefusal } from "./Consent";
import {
  INVITE_NO_GOOD,
  LOGIN_RULE,
  PASSKEYS_LATER,
  SIGNUP_CLOSED_HERE,
  TYPE_LOGIN,
  TYPE_LOGIN_AND_PASSWORD,
} from "./Login";
import styles from "./Login.module.css";

const PASSWORD = "a long password";

/** Find either the "Log in" or "New here?" section region. */
const part = (name: "Log in" | "New here?") => screen.getByRole("region", { name });
const parts = () =>
  screen
    .getAllByRole("region")
    .filter((r) => r.tagName === "SECTION" && r.getAttribute("aria-labelledby"))
    .map((r) => r.querySelector("h2")?.textContent);

/** Return the alert text inside the "New here?" section. */
const signupSays = () => within(part("New here?")).getByRole("alert").textContent;

/** Clear and submit the Log in form with the given credentials. */
async function logIn(login: string, password: string) {
  const form = within(await screen.findByRole("region", { name: "Log in" })).getByRole("form", { name: "Log in" });
  for (const [label, text] of [
    ["Login", login],
    ["Password", password],
  ]) {
    await userEvent.clear(within(form).getByLabelText(label));
    await userEvent.type(within(form).getByLabelText(label), text);
  }
  await userEvent.click(within(form).getByRole("button", { name: "Log in" }));
}

/** Stub minimal WebAuthn globals so the page treats the browser as passkey-capable. */
function withPasskeys() {
  Object.defineProperty(navigator, "credentials", {
    configurable: true,
    value: { get: vi.fn(() => new Promise(() => {})), create: vi.fn() },
  });
  vi.stubGlobal("PublicKeyCredential", Object.assign(function PublicKeyCredential() {}, {}));
}

afterEach(() => {
  openAt("/");
  delete (navigator as { credentials?: unknown }).credentials;
});

describe("Login, in two parts", () => {
  it("has Log in, a login and a password, and New here?, whose Sign up opens the sign-up form in place", async () => {
    const server = mockServer();
    render(<App />);
    const logInPart = await screen.findByRole("region", { name: "Log in" });
    expect(parts()).toEqual(["Log in", "New here?"]);
    const form = within(logInPart).getByRole("form", { name: "Log in" });
    expect(within(form).getAllByRole("textbox").map((f) => f.getAttribute("autocomplete"))).toEqual(["username"]);
    expect(within(form).getByLabelText("Password").getAttribute("autocomplete")).toBe("current-password");
    expect(within(form).getByRole("button", { name: "Log in" }).className).toMatch(/primary/);
    expect(within(form).queryByLabelText("Password again")).toBeNull();
    expect(document.activeElement).toBe(within(form).getByLabelText("Login"));
    // "New here?" initially renders only a button until expanded.
    expect(within(part("New here?")).queryByRole("form")).toBeNull();
    expect(within(part("New here?")).getByRole("button", { name: "Sign up" }).className).not.toMatch(/primary/);
    expect(screen.queryByText(SIGNUP_CLOSED_HERE)).toBeNull();

    // Switching to sign-up preserves the typed login.
    await userEvent.type(within(form).getByLabelText("Login"), "Bob");
    await userEvent.click(within(part("New here?")).getByRole("button", { name: "Sign up" }));
    const signup = within(part("New here?")).getByRole("form", { name: "Sign up" });
    expect(parts()).toEqual(["New here?"]); // replaces the Log in section
    expect(screen.getAllByRole("form")).toEqual([signup]);
    const login = within(signup).getByLabelText("Login");
    expect([(login as HTMLInputElement).value, document.activeElement]).toEqual(["Bob", login]);
    expect(within(signup).getByText(LOGIN_RULE).id).toBe(login.getAttribute("aria-describedby"));
    for (const label of ["Password", "Password again"]) {
      expect(within(signup).getByLabelText(label).getAttribute("autocomplete")).toBe("new-password");
    }
    expect(within(signup).getByText("At least 10 characters.").id).toBe("password-rule");
    // Sign up is the default submit button, paired with Back to log in.
    expect(
      within(signup)
        .getAllByRole("button")
        .map((b) => [b.textContent, b.getAttribute("type")]),
    ).toEqual([
      ["Sign up", "submit"],
      ["Back to log in", "button"],
    ]);
    await userEvent.click(within(signup).getByRole("button", { name: "Back to log in" }));
    expect(parts()).toEqual(["Log in", "New here?"]);
    expect(within(part("Log in")).getByLabelText("Login")).toHaveProperty("value", "Bob");
    expect(sent(server, "POST", "/api/signup")).toHaveLength(0);
  });

  it("refuses before sending what is not filled in, and passwords that differ, in plain words", async () => {
    const server = mockServer();
    render(<App />);
    const form = await signupForm();
    const field = (label: string) => within(form).getByLabelText(label);
    await userEvent.click(within(form).getByRole("button", { name: "Sign up" }));
    expect(signupSays()).toBe(TYPE_LOGIN_AND_PASSWORD);
    expect(TYPE_LOGIN_AND_PASSWORD).toBe("Enter a login and a password.");
    expect(document.activeElement).toBe(field("Login"));
    await userEvent.type(field("Login"), "Bob{Enter}");
    expect(signupSays()).toBe(TYPE_LOGIN_AND_PASSWORD);
    expect(document.activeElement).toBe(field("Password"));
    await userEvent.type(field("Password"), PASSWORD);
    await userEvent.type(field("Password again"), "another password{Enter}");
    expect(signupSays()).toBe(PASSWORDS_DIFFER);
    expect(PASSWORDS_DIFFER).toBe("The passwords differ");
    expect(document.activeElement).toBe(field("Password again"));
    expect(sent(server, "POST", "/api/signup")).toHaveLength(0);

    await userEvent.clear(field("Password again"));
    await userEvent.type(field("Password again"), `${PASSWORD}{Enter}`);
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([{ login: "Bob", password: PASSWORD }]);
  });

  it("says what the server refuses as it says it, the form kept as it was filled in", async () => {
    const server = mockServer();
    render(<App />);
    const form = await signUp("Alice", PASSWORD);
    expect((await within(form).findByRole("alert")).textContent).toBe("That login is taken.");
    expect(within(form).getByLabelText("Login")).toHaveProperty("value", "Alice");
    expect(sent(server, "POST", "/api/signup")).toHaveLength(1);
    // Confusable look-alike login returns 409 with the server's message.
    await userEvent.clear(within(form).getByLabelText("Login"));
    await userEvent.type(within(form).getByLabelText("Login"), "AIice");
    await userEvent.type(within(form).getByLabelText("Password"), PASSWORD);
    await userEvent.type(within(form).getByLabelText("Password again"), `${PASSWORD}{Enter}`);
    await waitFor(() => expect(sent(server, "POST", "/api/signup")).toHaveLength(2));
    expect((await within(form).findByRole("alert")).textContent).toBe(lookAlikeRefusal("Alice"));
    expect(within(form).getByLabelText("Login")).toHaveProperty("value", "AIice");
  });

  it("says in the server's words that a login is another player's name, or one too many from here", async () => {
    const server = mockServer();
    server.obj(ALICE).name = "Lark"; // Alice renamed her character to Lark
    server.accountsPerDay = 0;
    render(<App />);
    const form = await signUp("lark", PASSWORD);
    expect((await within(form).findByRole("alert")).textContent).toBe(NAME_TAKEN);
    await userEvent.clear(within(form).getByLabelText("Login"));
    await userEvent.type(within(form).getByLabelText("Login"), "Robin");
    await userEvent.type(within(form).getByLabelText("Password"), PASSWORD);
    await userEvent.type(within(form).getByLabelText("Password again"), `${PASSWORD}{Enter}`);
    await waitFor(() => expect(sent(server, "POST", "/api/signup")).toHaveLength(2));
    expect((await within(form).findByRole("alert")).textContent).toBe(TOO_MANY_ACCOUNTS);
  });

  it("says the login is the player's first name in the world, which @name changes", async () => {
    mockServer();
    render(<App />);
    const form = await signupForm();
    const rule = within(form).getByText(LOGIN_RULE);
    expect(rule.textContent).toBe(
      "Use letters, digits or underscores. It is your first name in the world too. Type @name there to change it.",
    );
  });

  it("logs in, and says why not in the log-in form", async () => {
    mockServer();
    render(<App />);
    await logIn("alice", "wrong password");
    const form = within(part("Log in")).getByRole("form", { name: "Log in" });
    expect((await within(form).findByRole("alert")).textContent).toBe("Wrong login or password.");
    await userEvent.clear(within(form).getByLabelText("Password"));
    await userEvent.type(within(form).getByLabelText("Password"), `${MOCK_PASSWORD}{Enter}`);
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });
});

describe("Login, its footer", () => {
  it("says which Moot this is, muted, at the page's foot, after the terms where there are some", async () => {
    const server = mockServer();
    render(<App />);
    const said = await screen.findByText(`Moot v${MOCK_VERSION}`);
    const footer = said.closest("footer")!;
    expect(footer.className).toBe(styles.footer);
    expect(said.className).toBe(styles.version);
    expect(footer.textContent).toBe(`GuidesMoot v${MOCK_VERSION}`); // no terms link when terms are unset
    expect(screen.getAllByText(/^Moot v/)).toEqual([said]);

    cleanup();
    server.terms = "Be kind.";
    server.mootVersion = "v0.2.0";
    render(<App />);
    const tagged = await screen.findByText("Moot v0.2.0");
    expect(Array.from(tagged.closest("footer")!.children).map((c) => [c.tagName, c.textContent])).toEqual([
      ["A", "Guides"],
      ["A", "Terms"],
      ["SPAN", "Moot v0.2.0"],
    ]);
  });

  // Guides at /guide/ are public so visitors can read documentation before creating an account.
  it("links to the guides, in a page of their own, as the terms are", async () => {
    mockServer();
    render(<App />);
    const guides = await screen.findByRole("link", { name: "Guides" });
    expect(guides.closest("footer")).not.toBeNull();
    expect([guides.getAttribute("href"), guides.getAttribute("target"), guides.getAttribute("rel")]).toEqual([
      "/guide/",
      "_blank",
      "noopener",
    ]);
    expect(guides.className).toBe("link");
  });

  it("has only the guides at its foot from a server that says neither terms nor which Moot it is", async () => {
    const server = mockServer();
    server.mootVersion = null;
    render(<App />);
    await screen.findByLabelText("Login");
    expect(document.querySelector("footer")!.textContent).toBe("Guides");
    expect(screen.queryByText(/^Moot v/)).toBeNull();
  });
});

describe("Login, with an invitation", () => {
  it("opens on the sign-up form, says whose world it is and the note, and signs up with the code", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    server.signupOpen = false;
    render(<App />);
    const invitation = await screen.findByRole("region", { name: "Invite" });
    expect(within(invitation).getByText(`You're invited to ${MOCK_WORLD}.`)).toBeDefined();
    expect(within(invitation).getByText("For the Tuesday group.")).toBeDefined();
    expect(sent(server, "GET", `/api/invite/${MOCK_INVITE}`).length).toBeGreaterThan(0);
    expect(parts()).toEqual(["New here?"]);
    expect(screen.queryByText(SIGNUP_CLOSED_HERE)).toBeNull(); // valid invite overrides closed signup

    await signUp("Bob", PASSWORD);
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "Bob", password: PASSWORD, invite: MOCK_INVITE },
    ]);
    expect(server.invites[0]).toMatchObject({ uses_left: 2, used_by: ["bob"] });
    expect(location.search).toBe(""); // query params cleared so reload does not replay invite

    // After logout, the invite is cleared and closed sign-up applies again.
    await logOut();
    expect(await screen.findByRole("region", { name: "Log in" })).toBeDefined();
    expect(screen.queryByRole("region", { name: "Invite" })).toBeNull();
    expect(within(part("New here?")).queryByRole("button", { name: "Sign up" })).toBeNull();
    expect(within(part("New here?")).getByText(SIGNUP_CLOSED_HERE)).toBeDefined();
  });

  it("has Log in a click away, for whoever has an account already", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    mockServer();
    render(<App />);
    const form = await signupForm();
    await userEvent.click(within(form).getByRole("button", { name: "Back to log in" }));
    await logIn("alice", MOCK_PASSWORD);
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });

  it("says so when the invitation is no good now, and offers the page as it is", async () => {
    openAt("/?invite=spent");
    const server = mockServer();
    render(<App />);
    expect(await screen.findByText(INVITE_NO_GOOD)).toBeDefined();
    expect(INVITE_NO_GOOD).toBe("This invite no longer works. It is used up, expired or revoked.");
    expect(screen.queryByRole("region", { name: "Invite" })).toBeNull();
    expect(parts()).toEqual(["Log in", "New here?"]);
    await signUp("Bob", PASSWORD);
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup")[0].body).toEqual({ login: "Bob", password: PASSWORD });
  });

  it("says why when the server refuses the invitation, and that sign-up is closed without it", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    server.signupOpen = false;
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    server.invites = []; // revoke invite concurrently
    await signUp("Bob", PASSWORD);
    expect((await within(part("New here?")).findByRole("alert")).textContent).toBe(INVITE_UNKNOWN);
    expect(screen.getByText(INVITE_NO_GOOD)).toBeDefined();
    // Without a valid invite and with public sign-up closed, collapse the sign-up form.
    expect(within(part("New here?")).queryByRole("form")).toBeNull();
    expect(within(part("New here?")).getByText(SIGNUP_CLOSED_HERE)).toBeDefined();
    expect(within(part("Log in")).getByRole("form", { name: "Log in" })).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "Bob", password: PASSWORD, invite: MOCK_INVITE },
    ]);
  });

  it("where sign-up is open, keeps the form when the invitation is refused, and signs up without it", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    server.invites = [];
    const form = await signUp("Bob", PASSWORD);
    expect((await within(form).findByRole("alert")).textContent).toBe(INVITE_UNKNOWN);
    await userEvent.click(within(form).getByRole("button", { name: "Sign up" }));
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "Bob", password: PASSWORD, invite: MOCK_INVITE },
      { login: "Bob", password: PASSWORD },
    ]);
  });

  it("shows the page as it was where the server has no invitations, and sends no code", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    withoutRoutes(server, /^\/api\/invite\//);
    render(<App />);
    await screen.findByRole("region", { name: "Log in" });
    expect(screen.queryByRole("region", { name: "Invite" })).toBeNull();
    expect(screen.queryByText(INVITE_NO_GOOD)).toBeNull();
    await signUp("Bob", PASSWORD);
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup")[0].body).toEqual({ login: "Bob", password: PASSWORD });
  });
});

describe("Login, where the world asks whoever signs up to agree", () => {
  const BOX = "I am at least 13 and accept the terms";

  it("has the box on the sign-up form, signs up only once it is ticked, and sends accept", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    server.signupOpen = false;
    server.minAge = 13;
    server.terms = "# The terms\n\nBe kind.";
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    const box = screen.getByRole("checkbox", { name: BOX });
    expect([(box as HTMLInputElement).checked, box.getAttribute("aria-required")]).toEqual([false, "true"]);
    const terms = within(box.closest("label")!).getByRole("link", { name: "terms" });
    expect([terms.getAttribute("href"), terms.getAttribute("target")]).toEqual(["/terms", "_blank"]);
    // Also linked in the footer.
    expect(screen.getByRole("link", { name: "Terms" }).getAttribute("href")).toBe("/terms");

    await signUp("Bob", PASSWORD);
    expect(signupSays()).toBe(consentRefusal({ min_age: 13, terms: true }));
    expect(signupSays()).toBe("Tick the box to sign up. You must be at least 13 and accept the terms.");
    expect(document.activeElement).toBe(box);
    expect(sent(server, "POST", "/api/signup")).toHaveLength(0);

    await userEvent.click(box);
    await userEvent.click(screen.getByRole("button", { name: "Sign up" }));
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "Bob", password: PASSWORD, invite: MOCK_INVITE, accept: true },
    ]);
    expect(server.accounts.find((a) => a.login === "bob")?.accepted?.hash).toBe(server.termsHash());
  });

  it("logs in without the box, which is the sign-up form's alone", async () => {
    const server = mockServer();
    server.minAge = 13;
    render(<App />);
    await screen.findByRole("region", { name: "Log in" });
    expect(screen.queryByRole("checkbox")).toBeNull();
    const form = await signupForm();
    expect(within(form).getByRole("checkbox", { name: "I am at least 13" })).toBeDefined();
    await userEvent.click(within(form).getByRole("button", { name: "Back to log in" }));
    await logIn("alice", MOCK_PASSWORD);
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/login")[0].body).toEqual({ login: "alice", password: MOCK_PASSWORD });
  });

  it("says only what the world asks: an age alone, or the terms alone", async () => {
    const server = mockServer();
    server.minAge = 16;
    const { unmount } = render(<App />);
    const form = await signupForm();
    const age = within(form).getByRole("checkbox", { name: "I am at least 16" });
    expect(within(age.closest("label")!).queryByRole("link")).toBeNull();
    expect(screen.queryByRole("link", { name: "Terms" })).toBeNull(); // footer omits Terms when unset
    await signUp("Bob", PASSWORD);
    expect(signupSays()).toBe("Tick the box to sign up. You must be at least 16.");
    unmount();

    server.minAge = 0;
    server.terms = "Be kind.";
    render(<App />);
    expect(within(await signupForm()).getByRole("checkbox", { name: "I accept the terms" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Terms" })).toBeDefined();
  });

  it("has no box, and sends no accept, where the world asks nothing", async () => {
    const server = mockServer();
    render(<App />);
    const form = await signupForm();
    expect(within(form).queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("link", { name: "Terms" })).toBeNull();
    await signUp("Bob", PASSWORD);
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup")[0].body).toEqual({ login: "Bob", password: PASSWORD });
  });

  it("shows the server's refusal, and then the box, when the world began to ask after the page opened", async () => {
    const server = mockServer();
    render(<App />);
    await signupForm();
    server.terms = "Be kind.";
    await signUp("Bob", PASSWORD);
    expect(acceptFirst({ min_age: 0, terms: true })).toBe("You must accept the terms to sign up.");
    expect(await screen.findByText(acceptFirst({ min_age: 0, terms: true }))).toBeDefined();
    const box = await screen.findByRole("checkbox", { name: "I accept the terms" });
    await userEvent.click(box);
    await userEvent.click(screen.getByRole("button", { name: "Sign up" }));
    expect(await screen.findByText(/^Bob \(#\d+\)$/)).toBeDefined();
    expect(sent(server, "POST", "/api/signup").map((r) => r.body)).toEqual([
      { login: "Bob", password: PASSWORD },
      { login: "Bob", password: PASSWORD, accept: true },
    ]);
  });
});

describe("Login, while sign-up is closed", () => {
  it("says so in New here?, where the server says it is, and offers to log in only", async () => {
    const server = mockServer();
    server.signupOpen = false;
    render(<App />);
    const newHere = await screen.findByRole("region", { name: "New here?" });
    expect(within(newHere).getByText(SIGNUP_CLOSED_HERE).textContent).toBe(
      "Sign-up is closed. Ask a wizard for an invite.",
    );
    expect(within(newHere).queryByRole("button")).toBeNull();
    expect(sent(server, "GET", "/api/invite/")).toHaveLength(0);
    await logIn("alice", MOCK_PASSWORD);
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });

  it("says so plainly when a sign-up is refused as closed, and offers to log in only", async () => {
    const server = mockServer();
    render(<App />);
    await signupForm();
    server.signupOpen = false; // closed after initial page load
    await signUp("Bob", PASSWORD);
    expect((await within(part("New here?")).findByRole("alert")).textContent).toBe(SIGNUP_CLOSED);
    expect(within(part("New here?")).queryByRole("form")).toBeNull();
    expect(within(part("New here?")).getByText(SIGNUP_CLOSED_HERE)).toBeDefined();
    await logIn("alice", MOCK_PASSWORD);
    expect(await screen.findByText(/^Alice \(#\d+\)$/)).toBeDefined();
  });

  it("asks about no invitation when the page was opened without one", async () => {
    const server = mockServer();
    render(<App />);
    await screen.findByLabelText("Login");
    expect(server.log.filter((r) => r.includes("/api/invite"))).toEqual([]);
  });
});

describe("Login, with passkeys", () => {
  it("says under Sign in with a passkey that passkeys are added from the account menu", async () => {
    withPasskeys();
    mockServer();
    render(<App />);
    const logInPart = await screen.findByRole("region", { name: "Log in" });
    const button = within(logInPart).getByRole("button", { name: "Log in with a passkey" });
    expect(button.nextElementSibling?.textContent).toBe(PASSKEYS_LATER);
    expect(PASSKEYS_LATER).toBe("Add a passkey from the account menu once you have an account.");
    // Separated from the password login form by an "or" divider.
    const form = within(logInPart).getByRole("form", { name: "Log in" });
    expect(form.nextElementSibling?.textContent).toBe("or");
    expect(within(part("New here?")).queryByText(PASSKEYS_LATER)).toBeNull();
  });

  it("offers Sign up with a passkey where anyone, or this invitation, may sign up with a password", async () => {
    withPasskeys();
    const server = mockServer();
    const offered = async () => {
      const form = await signupForm();
      return within(form).queryByRole("button", { name: "Sign up with a passkey" }) !== null;
    };
    const { unmount } = render(<App />);
    expect(await offered()).toBe(true);
    unmount();

    // Closed sign-up hides the form without an invite, but allows passkey sign-up with one.
    server.signupOpen = false;
    render(<App />);
    await screen.findByRole("region", { name: "New here?" });
    expect(screen.queryByRole("form", { name: "Sign up" })).toBeNull();
    cleanup();
    openAt(`/?invite=${MOCK_INVITE}`);
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    expect(await offered()).toBe(true);
    cleanup();
    openAt("/");

    // Hidden when passkeys are disabled on the server or unsupported in the browser.
    server.signupOpen = true;
    server.passkeysOn = false;
    render(<App />);
    expect(await offered()).toBe(false);
    cleanup();
    server.passkeysOn = true;
    delete (navigator as { credentials?: unknown }).credentials;
    render(<App />);
    expect(await offered()).toBe(false);
  });

  it("refuses a passkey sign-up with no login before asking for one, in plain words", async () => {
    withPasskeys();
    const server = mockServer();
    render(<App />);
    const form = await signupForm();
    await userEvent.click(within(form).getByRole("button", { name: "Sign up with a passkey" }));
    expect(signupSays()).toBe(TYPE_LOGIN);
    expect(TYPE_LOGIN).toBe("Enter a login.");
    expect(document.activeElement).toBe(within(form).getByLabelText("Login"));
    expect(sent(server, "POST", "/api/passkeys/signup/options")).toHaveLength(0);
  });
});
