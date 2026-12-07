// Tests for the header account menu popover.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import {
  ALICE,
  GIVE_CURRENT,
  MOCK_PASSWORD,
  MOCK_VERSION,
  passwordTooShort,
  PLAYER,
  REMOVE_LAST,
  SET_PASSWORD_FIRST,
  THING,
  WRONG_CURRENT,
  type MockServer,
} from "../../mock/server";
import { cssRule, make, mockServer, openAt, sent, stylesheet, withoutRoutes } from "../../test/helpers";
import styles from "./AccountMenu.module.css";
import { PASSWORDS_DIFFER } from "./AccountMenu";
import { NO_DELETING } from "./DeleteAccount";
import { otherWaysIn } from "./RemovePassword";
import { ACCOUNT_DELETED } from "../workspace/Workspace";

const PROVIDER = "Keycloak";
const ROBIN = { subject: "robin-1", username: "Robin" };
const NEW_PASSWORD = "a newer longer password";

/** Render App and wait until the console reports a connection. */
async function connected() {
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(/^Connected as/);
}

/** Return the player-name toggle button in the header. */
const nameButton = () => within(screen.getAllByRole("banner")[0]).getByRole("button", { name: /\(#\d+\)$/ });

/** Open the account popover if closed and return its group container. */
async function openMenu(): Promise<HTMLElement> {
  if (nameButton().getAttribute("aria-expanded") !== "true") await userEvent.click(nameButton());
  return screen.getByRole("group", { name: "Account" });
}

/** Sign up and log in Robin via OIDC with no password. */
function robin(server: MockServer) {
  server.signInWithProvider(ROBIN);
  const [status] = server.handle("POST", new URL("http://mock/api/signup/oidc"), { login: "Robin" });
  expect(status).toBe(201);
}

afterEach(() => openAt("/"));

describe("AccountMenu, which Moot this is", () => {
  it("says it at the foot of the menu, muted, on Log out's row, and nowhere else in the window", async () => {
    mockServer({ loggedIn: "alice" });
    await connected();
    const said = `Moot v${MOCK_VERSION}`;
    expect(screen.queryByText(said)).toBeNull(); // hidden until the account menu opens
    const menu = await openMenu();
    const version = await within(menu).findByText(said);
    // Version sits on the left of the footer row opposite Log out, above the Delete account separator.
    const foot = within(menu).getByRole("button", { name: "Log out" }).parentElement!;
    expect(foot.className).toBe(styles.foot);
    expect(Array.from(foot.children)).toEqual([version, within(foot).getByRole("button", { name: "Log out" })]);
    expect(version.className).toBe(styles.version);
    expect(version.closest("[aria-hidden]")).toBeNull(); // exposed to assistive technology
    expect(screen.getAllByText(/^Moot v/)).toEqual([version]);
  });

  it("is on one row with Log out, which is at the right whether or not the version is beside it", async () => {
    const css = await stylesheet("AccountMenu.module.css");
    const foot = cssRule(css, ".foot");
    expect(foot).toMatchObject({ display: "flex", "align-items": "baseline", "justify-content": "flex-end" });
    expect(Object.keys(foot)).not.toContain("flex-wrap"); // single non-wrapping row
    expect(cssRule(css, ".version")).toEqual({
      margin: "0 auto 0 0", // pushes Log out to the right edge
      "font-size": "0.6875rem",
      color: "var(--muted)",
    });
  });

  it("says the image's tag as it is", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.mootVersion = "dev";
    await connected();
    expect(await within(await openMenu()).findByText("Moot dev")).toBeDefined();
  });

  it("says nothing of it from a server that does not say", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.mootVersion = null;
    await connected();
    const menu = await openMenu();
    await waitFor(() => expect(sent(server, "GET", "/api/auth").length).toBeGreaterThan(0));
    await within(menu).findByRole("button", { name: /^Pronouns/ });
    expect(within(menu).queryByText(/^Moot /)).toBeNull();
    const foot = within(menu).getByRole("button", { name: "Log out" }).parentElement!;
    expect(foot.className).toBe(styles.foot);
    expect(Array.from(foot.children).map((el) => el.textContent)).toEqual(["Log out"]);
  });
});

describe("AccountMenu", () => {
  it("is on the player's name, says how they sign in, and links the provider", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    await connected();
    expect(nameButton().textContent).toBe(`Alice (#${ALICE})`);
    expect(screen.queryByRole("button", { name: "Log out" })).toBeNull(); // Log out lives in the menu, not the header
    const menu = await openMenu();
    expect(within(menu).getByText("You log in with a password only.")).toBeDefined();
    const link = await within(menu).findByRole("link", { name: `Link ${PROVIDER}` });
    expect(link.getAttribute("href")).toBe("/auth/oidc/login?link=1");
    expect(within(menu).queryByRole("button", { name: /^Unlink/ })).toBeNull();
    expect(within(menu).getByRole("button", { name: "Change password" })).toBeDefined();
    expect(sent(server, "GET", "/api/auth").length).toBeGreaterThan(0);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group", { name: "Account" })).toBeNull();
    expect(document.activeElement).toBe(nameButton());
  });

  it("offers nothing to link where the world has no provider", async () => {
    mockServer({ loggedIn: "alice" });
    await connected();
    const menu = await openMenu();
    expect(within(menu).getByText("You log in with a password only.")).toBeDefined();
    await waitFor(() => expect(within(menu).queryByRole("link", { name: /^Link/ })).toBeNull());
    expect(within(menu).getByRole("button", { name: "Change password" })).toBeDefined();
  });

  it("offers Log out alone where the server does not say how the account signs in", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/me") return [status, reply];
      const { identity: _identity, has_password: _password, ...older } = reply as Record<string, unknown>;
      return [status, older];
    });
    delete server.obj(PLAYER).props.pronouns; // simulate an older server without pronouns
    await connected();
    const menu = await openMenu();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Log out"]);
    expect(within(menu).queryByText("You log in with a password only.")).toBeNull();
  });

  it("opens saying the account is linked, back from the provider, and then unlinks it", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    const landing = server.signInWithProvider({ subject: "alice-1", username: "alice" }, { link: true });
    expect(landing).toBe("/?linked=1");
    openAt(landing);
    await connected();
    const menu = screen.getByRole("group", { name: "Account" }); // opens automatically on OIDC arrival
    expect(within(menu).getByRole("status").textContent).toBe(`Linked. You can log in with ${PROVIDER} now.`);
    expect(await within(menu).findByText(`You log in with ${PROVIDER} as alice.`)).toBeDefined();
    expect(location.search).toBe("");
    expect(within(menu).queryByRole("link", { name: `Link ${PROVIDER}` })).toBeNull();

    await userEvent.click(within(menu).getByRole("button", { name: `Unlink ${PROVIDER}` }));
    expect(
      await within(menu).findByText(`Unlinked from ${PROVIDER}. You log in with your password now.`),
    ).toBeDefined();
    expect(await within(menu).findByText("You log in with a password only.")).toBeDefined();
    expect(within(menu).getByRole("link", { name: `Link ${PROVIDER}` })).toBeDefined();
    expect(sent(server, "DELETE", "/api/account/identity")).toHaveLength(1);
    expect(server.accounts.find((a) => a.login === "alice")!.identity).toBeNull();
  });

  it.each([
    ["already-linked", `This account is already linked to another account at ${PROVIDER}. Unlink that one first.`],
    ["identity-taken", `That account at ${PROVIDER} already logs in to another player here.`],
  ])("opens saying why it was not linked, for error=%s", async (error, text) => {
    mockServer({ loggedIn: "alice", provider: PROVIDER });
    openAt(`/?error=${error}`);
    await connected();
    const menu = screen.getByRole("group", { name: "Account" });
    expect(within(menu).getByRole("alert").textContent).toBe(text);
    expect(location.search).toBe("");
  });

  it("is refused Unlink without a password, sets one, and then unlinks", async () => {
    const server = mockServer({ provider: PROVIDER });
    robin(server);
    await connected();
    let menu = await openMenu();
    expect(within(menu).getByText(`You log in with ${PROVIDER} as Robin.`)).toBeDefined();
    await userEvent.click(within(menu).getByRole("button", { name: `Unlink ${PROVIDER}` }));
    expect((await within(menu).findByRole("alert")).textContent).toBe(SET_PASSWORD_FIRST);
    expect(server.accounts.find((a) => a.login === "robin")!.identity).not.toBeNull();

    // Setting an initial password omits the Current password field.
    await userEvent.click(within(menu).getByRole("button", { name: "Set a password" }));
    const form = within(menu).getByRole("form", { name: "Set a password" });
    expect(within(form).queryByLabelText("Current password")).toBeNull();
    expect(document.activeElement).toBe(within(form).getByLabelText("New password"));
    await userEvent.type(within(form).getByLabelText("New password"), "short");
    await userEvent.type(within(form).getByLabelText("New password again"), "short{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(passwordTooShort(10));
    await userEvent.clear(within(form).getByLabelText("New password"));
    await userEvent.clear(within(form).getByLabelText("New password again"));
    await userEvent.type(within(form).getByLabelText("New password"), NEW_PASSWORD);
    await userEvent.type(within(form).getByLabelText("New password again"), NEW_PASSWORD);
    await userEvent.click(within(form).getByRole("button", { name: "Save password" }));
    expect(await within(menu).findByText("Password set. You can log in with it too. You are logged out everywhere else.")).toBeDefined();
    expect(within(menu).queryByRole("form")).toBeNull();
    expect(sent(server, "PUT", "/api/account/password").map((r) => r.body)).toEqual([
      { password: "short" },
      { password: NEW_PASSWORD },
    ]);
    expect(server.accounts.find((a) => a.login === "robin")!.password).toBe(NEW_PASSWORD);
    // Refetched /api/me reflects the new password, switching the button label to Change password.
    expect(await within(menu).findByRole("button", { name: "Change password" })).toBeDefined();

    menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: `Unlink ${PROVIDER}` }));
    expect(await within(menu).findByText("You log in with a password only.")).toBeDefined();
    expect(server.accounts.find((a) => a.login === "robin")!.identity).toBeNull();
  });

  it("changes the password, with the current one, and the new one twice the same", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Change password" }));
    const form = within(menu).getByRole("form", { name: "Change password" });
    expect(document.activeElement).toBe(within(form).getByLabelText("Current password"));

    await userEvent.type(within(form).getByLabelText("Current password"), MOCK_PASSWORD);
    await userEvent.type(within(form).getByLabelText("New password"), NEW_PASSWORD);
    await userEvent.type(within(form).getByLabelText("New password again"), `${NEW_PASSWORD}!{Enter}`);
    expect((await within(form).findByRole("alert")).textContent).toBe(PASSWORDS_DIFFER);
    expect(sent(server, "PUT", "/api/account/password")).toHaveLength(0);

    await userEvent.clear(within(form).getByLabelText("New password again"));
    await userEvent.clear(within(form).getByLabelText("Current password"));
    await userEvent.type(within(form).getByLabelText("New password again"), NEW_PASSWORD);
    await userEvent.type(within(form).getByLabelText("Current password"), "not it{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(WRONG_CURRENT);

    await userEvent.clear(within(form).getByLabelText("Current password"));
    await userEvent.type(within(form).getByLabelText("Current password"), `${MOCK_PASSWORD}{Enter}`);
    expect(await within(menu).findByText(/^Password changed\./)).toBeDefined();
    expect(sent(server, "PUT", "/api/account/password").map((r) => r.body)).toEqual([
      { password: NEW_PASSWORD, current: "not it" },
      { password: NEW_PASSWORD, current: MOCK_PASSWORD },
    ]);
    expect(server.accounts.find((a) => a.login === "alice")!.password).toBe(NEW_PASSWORD);
  });

  it("closes the password form with Cancel", async () => {
    mockServer({ loggedIn: "alice" });
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Change password" }));
    await userEvent.click(within(menu).getByRole("button", { name: "Cancel" }));
    expect(within(menu).queryByRole("form")).toBeNull();
  });

  it("has Export my data, a download of what the account holds", async () => {
    mockServer({ loggedIn: "alice" });
    await connected();
    const menu = await openMenu();
    const link = within(menu).getByRole("link", { name: "Export my data" });
    expect(link.getAttribute("href")).toBe("/api/account/export");
    expect(link.hasAttribute("download")).toBe(true);
  });

  it("has neither Export nor Delete where the server says nothing of consent", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/me") return [status, reply];
      const { consent: _consent, ...older } = reply as Record<string, unknown>;
      return [status, older];
    });
    await connected();
    const menu = await openMenu();
    expect(within(menu).getByRole("button", { name: "Change password" })).toBeDefined();
    expect(within(menu).queryByRole("link", { name: "Export my data" })).toBeNull();
    expect(within(menu).queryByRole("button", { name: "Delete account" })).toBeNull();
  });

  it("keeps Delete account apart from the everyday actions, after Log out, a gap and a rule, at the other side", async () => {
    mockServer({ loggedIn: "alice" });
    await connected();
    const menu = await openMenu();
    expect(within(menu).getByRole("separator")).toBeDefined();
    const order = Array.from(menu.querySelectorAll("button, a, hr")).map((el) =>
      el.tagName === "HR" ? "separator" : el.textContent,
    );
    // Everyday actions (including Log out) sit above the divider; Delete account sits alone below it.
    expect(order.slice(-3)).toEqual(["Log out", "separator", "Delete account"]);
    expect(order.indexOf("Export my data")).toBeLessThan(order.indexOf("Log out"));
    const del = within(menu).getByRole("button", { name: "Delete account" });
    const logOut = within(menu).getByRole("button", { name: "Log out" });
    expect(logOut.parentElement!.contains(del)).toBe(false); // separate row from Log out
    const css = await stylesheet("AccountMenu.module.css");
    expect(cssRule(css, ".danger")).toMatchObject({ "justify-content": "flex-start" }); // left-aligned opposite Log out
    expect(cssRule(css, ".apart")).toMatchObject({ margin: "0.9rem 0 0" }); // extra spacing above the divider
    await userEvent.click(del);
    expect(screen.getByRole("dialog", { name: "Delete your account" })).toBeDefined();
  });

  it("deletes the account from a dialog, once it has what to do with their things, the login and the password", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("dialog", { name: "Delete your account" });
    expect(within(dialog).getByText(/^You are logged out and your login is deleted for good/)).toBeDefined();
    const del = within(dialog).getByRole("button", { name: "Delete" });

    // Validate required fields in order: object fate, login confirmation, then password.
    await userEvent.click(del);
    expect(within(dialog).getByRole("alert").textContent).toBe("Choose what happens to what you made.");
    await userEvent.click(within(dialog).getByRole("radio", { name: "Leave my things to the world" }));
    expect(
      within(dialog).getByText(/^Your player becomes a thing called “Alice \(former player\)”. It keeps/),
    ).toBeDefined();
    await userEvent.click(del);
    expect(within(dialog).getByRole("alert").textContent).toBe("Type alice to confirm.");
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "alicia");
    await userEvent.click(del);
    expect(within(dialog).getByRole("alert").textContent).toBe("Type alice to confirm.");
    await userEvent.clear(within(dialog).getByLabelText(/^Type .* to confirm$/));
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "Alice");
    await userEvent.click(del);
    expect(within(dialog).getByRole("alert").textContent).toBe("Enter your password to confirm.");
    expect(sent(server, "DELETE", "/api/account")).toHaveLength(0);

    // Wrong password error returned by the server surfaces in the dialog.
    await userEvent.type(within(dialog).getByLabelText("Your password"), "not it");
    await userEvent.click(del);
    expect((await within(dialog).findByRole("alert")).textContent).toBe("That password is wrong.");
    expect(server.accounts.some((a) => a.login === "alice")).toBe(true);

    await userEvent.clear(within(dialog).getByLabelText("Your password"));
    await userEvent.type(within(dialog).getByLabelText("Your password"), MOCK_PASSWORD);
    await userEvent.click(del);
    expect((await screen.findByRole("alert")).textContent).toBe(ACCOUNT_DELETED);
    expect(screen.getByRole("button", { name: "Log in" })).toBeDefined();
    expect(sent(server, "DELETE", "/api/account").map((r) => r.body)).toEqual([
      { confirm: "alice", password: "not it", objects: "keep" },
      { confirm: "alice", password: MOCK_PASSWORD, objects: "keep" },
    ]);
    expect([server.accounts.some((a) => a.login === "alice"), server.session]).toEqual([false, null]);
    // Kept objects remain owned by the converted former-player object.
    expect([server.obj(ALICE).name, server.obj(lamp.id).owner]).toEqual(["Alice (former player)", ALICE]);
  });

  it("asks no password of an account with none, and deletes what it made with it", async () => {
    const server = mockServer({ provider: PROVIDER });
    robin(server);
    const robinId = server.session!.player;
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("dialog", { name: "Delete your account" });
    expect(within(dialog).queryByLabelText("Your password")).toBeNull();
    await userEvent.click(within(dialog).getByRole("radio", { name: "Delete everything I made" }));
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "robin{Enter}");
    expect((await screen.findByRole("alert")).textContent).toBe(ACCOUNT_DELETED);
    expect(sent(server, "DELETE", "/api/account").map((r) => r.body)).toEqual([
      { confirm: "robin", objects: "delete" },
    ]);
    expect([server.objects.has(lamp.id), server.objects.has(robinId)]).toEqual([false, false]);
  });

  it("closes the dialog with Cancel or Escape, sending nothing, and the menu stays", async () => {
    const server = mockServer({ loggedIn: "alice" });
    await connected();
    const menu = await openMenu();
    const open = within(menu).getByRole("button", { name: "Delete account" });
    await userEvent.click(open);
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(open);
    await userEvent.click(open);
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: "Delete everything I made" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("group", { name: "Account" })).toBeDefined();
    expect(sent(server, "DELETE", "/api/account")).toHaveLength(0);
  });

  it("says so where the server deletes no accounts", async () => {
    const server = mockServer({ loggedIn: "alice" });
    withoutRoutes(server, /^\/api\/account$/);
    await connected();
    await userEvent.click(within(await openMenu()).getByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("radio", { name: "Delete everything I made" }));
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "alice");
    await userEvent.type(within(dialog).getByLabelText("Your password"), `${MOCK_PASSWORD}{Enter}`);
    expect((await within(dialog).findByRole("alert")).textContent).toBe(NO_DELETING);
    expect(screen.getByRole("log", { name: "The world" })).toBeDefined(); // remains connected
  });

  it("logs out", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("button", { name: "Log in" })).toBeDefined();
    expect(server.session).toBeNull();
  });
});

describe("AccountMenu, removing the password", () => {
  /** Register a mock passkey for Alice. */
  function alicesPasskey(server: MockServer, name = "Mac") {
    server.passkeys.push({
      id: server.passkeys.length + 1,
      login: "alice",
      credential: `key-${server.passkeys.length + 1}`,
      name,
      created: Date.UTC(2026, 9, 20, 9, 0),
      lastUsed: null,
      transports: ["internal"],
    });
  }

  /** Link Alice's account to the OIDC provider in the mock server. */
  const linkAlice = (server: MockServer) =>
    expect(server.signInWithProvider({ subject: "alice-1", username: "alice" }, { link: true })).toBe("/?linked=1");

  const alicesPassword = (server: MockServer) => server.accounts.find((a) => a.login === "alice")!.password;

  it.each([
    ["a password alone", "You log in with a password only.", () => {}, false],
    ["a password and a passkey", "You log in with a password or a passkey.", alicesPasskey, true],
    ["a password and the provider", `You log in with ${PROVIDER} as alice.`, linkAlice, true],
    ["the provider and no password", `You log in with ${PROVIDER} as Robin.`, robin, false],
    [
      "a password, from a server that says nothing of passkeys",
      "You log in with a password only.",
      (server: MockServer) => {
        alicesPasskey(server);
        server.passkeysOn = false;
      },
      false,
    ],
  ])("is offered only where the account signs in otherwise: %s", async (_, how, given, offered) => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    given(server);
    await connected();
    const menu = await openMenu();
    expect(within(menu).getByText(how)).toBeDefined();
    const password = within(menu).getByRole("button", { name: /^(Change password|Set a password)$/ });
    const remove = within(menu).queryByRole("button", { name: "Remove password" });
    expect(remove !== null).toBe(offered);
    if (remove) {
      expect(remove.previousElementSibling).toBe(password); // immediately after the password button
      expect(remove.className).toBe("link"); // styled as a link, not destructive danger styling
      expect(remove.getAttribute("aria-expanded")).toBe("false");
    }
  });

  it("removes it with the current one, where a passkey signs in, and offers Set a password after", async () => {
    const server = mockServer({ loggedIn: "alice" });
    alicesPasskey(server);
    await connected();
    const menu = await openMenu();
    const remove = within(menu).getByRole("button", { name: "Remove password" });
    await userEvent.click(remove);
    expect(remove.getAttribute("aria-expanded")).toBe("true");
    const form = await within(menu).findByRole("form", { name: "Remove password" }); // lazy-loaded on first open
    const means = within(form).getByText("After this, you log in with your passkey.");
    expect(form.getAttribute("aria-describedby")).toBe(means.id);
    const current = within(form).getByLabelText("Current password");
    expect(document.activeElement).toBe(current);
    expect(within(form).queryByLabelText("New password")).toBeNull();
    const asked = sent(server, "GET", "/api/me").length;

    await userEvent.type(current, `${MOCK_PASSWORD}{Enter}`);
    expect(
      await within(menu).findByText(
        "Password removed. You log in with your passkey now. You are logged out everywhere else.",
      ),
    ).toBeDefined();
    expect(within(menu).queryByRole("form")).toBeNull();
    expect(sent(server, "PUT", "/api/account/password").map((r) => r.body)).toEqual([
      { password: null, current: MOCK_PASSWORD },
    ]);
    expect(alicesPassword(server)).toBeNull();
    // Refetched /api/me shows no password, replacing Change/Remove with Set a password.
    expect(await within(menu).findByRole("button", { name: "Set a password" })).toBeDefined();
    expect(sent(server, "GET", "/api/me").length).toBeGreaterThan(asked);
    expect(within(menu).getByText("You log in with a passkey only.")).toBeDefined();
    expect(within(menu).queryByRole("button", { name: "Change password" })).toBeNull();
    expect(within(menu).queryByRole("button", { name: "Remove password" })).toBeNull();

    // Setting a new password again requires no current password and restores Change/Remove buttons.
    await userEvent.click(within(menu).getByRole("button", { name: "Set a password" }));
    const set = within(menu).getByRole("form", { name: "Set a password" });
    await userEvent.type(within(set).getByLabelText("New password"), NEW_PASSWORD);
    await userEvent.type(within(set).getByLabelText("New password again"), `${NEW_PASSWORD}{Enter}`);
    expect(await within(menu).findByText(/^Password set\. You can log in with it too\./)).toBeDefined();
    expect(await within(menu).findByRole("button", { name: "Remove password" })).toBeDefined();
    expect(within(menu).getByRole("button", { name: "Change password" })).toBeDefined();
    expect(alicesPassword(server)).toBe(NEW_PASSWORD);
  });

  it("says the account signs in through the provider from then on, and keeps it linked", async () => {
    const server = mockServer({ loggedIn: "alice", provider: PROVIDER });
    linkAlice(server);
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Remove password" }));
    const form = await within(menu).findByRole("form", { name: "Remove password" });
    expect(within(form).getByText(`After this, you log in with ${PROVIDER}.`)).toBeDefined();
    await userEvent.type(within(form).getByLabelText("Current password"), MOCK_PASSWORD);
    await userEvent.click(within(form).getByRole("button", { name: "Remove" }));
    const removed = new RegExp(`^Password removed\\. You log in with ${PROVIDER} now\\.`);
    expect(await within(menu).findByText(removed)).toBeDefined();
    expect(await within(menu).findByRole("button", { name: "Set a password" })).toBeDefined();
    expect(within(menu).getByText(`You log in with ${PROVIDER} as alice.`)).toBeDefined();
    expect(within(menu).getByRole("button", { name: `Unlink ${PROVIDER}` })).toBeDefined();
    expect(alicesPassword(server)).toBeNull();
  });

  it("says every way the account signs in otherwise", () => {
    const github = { provider: "GitHub", username: "alice" };
    expect(otherWaysIn({ identity: null, passkeys: 1 })).toBe("with your passkey");
    expect(otherWaysIn({ identity: null, passkeys: 3 })).toBe("with your passkeys");
    expect(otherWaysIn({ identity: github, passkeys: 0 })).toBe("with GitHub");
    expect(otherWaysIn({ identity: github })).toBe("with GitHub"); // older server omitting passkeys count
    expect(otherWaysIn({ identity: github, passkeys: 2 })).toBe("with your passkeys or GitHub");
    expect(otherWaysIn({ identity: null, passkeys: 0 })).toBeNull();
    expect(otherWaysIn({})).toBeNull();
  });

  it("shows each of the server's refusals as it says it, and keeps the password", async () => {
    const server = mockServer({ loggedIn: "alice" });
    alicesPasskey(server);
    await connected();
    const menu = await openMenu();
    await userEvent.click(within(menu).getByRole("button", { name: "Remove password" }));
    const form = await within(menu).findByRole("form", { name: "Remove password" });
    const current = within(form).getByLabelText("Current password");
    const remove = within(form).getByRole("button", { name: "Remove" });

    // Wrong current password (403).
    await userEvent.type(current, "not it{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(WRONG_CURRENT);

    // Last passkey removed concurrently so no other sign-in method remains (409).
    server.passkeys = [];
    await userEvent.clear(current);
    await userEvent.type(current, MOCK_PASSWORD);
    await userEvent.click(remove);
    await waitFor(() => expect(within(form).getByRole("alert").textContent).toBe(REMOVE_LAST));

    // Missing current password error from server (400).
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" && url.pathname === "/api/account/password"
        ? [400, { error: GIVE_CURRENT }]
        : handle(method, url, body),
    );
    await userEvent.click(remove);
    await waitFor(() => expect(within(form).getByRole("alert").textContent).toBe(GIVE_CURRENT));

    expect(sent(server, "PUT", "/api/account/password").map((r) => r.body)).toEqual([
      { password: null, current: "not it" },
      { password: null, current: MOCK_PASSWORD },
      { password: null, current: MOCK_PASSWORD },
    ]);
    expect(alicesPassword(server)).toBe(MOCK_PASSWORD);
    expect(within(menu).getByRole("form", { name: "Remove password" })).toBe(form); // remains open for retry
    expect((remove as HTMLButtonElement).disabled).toBe(false);
    expect(within(menu).queryByRole("status")).toBeNull();
  });

  it("closes with Cancel, sending nothing, and gives way to the password form, and it to it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    alicesPasskey(server);
    await connected();
    const menu = await openMenu();
    const remove = within(menu).getByRole("button", { name: "Remove password" });
    await userEvent.click(remove);
    await userEvent.click(await within(menu).findByRole("button", { name: "Cancel" }));
    expect(within(menu).queryByRole("form")).toBeNull();
    expect(remove.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(remove);
    await userEvent.click(within(menu).getByRole("button", { name: "Change password" }));
    expect(within(menu).getAllByRole("form").map((f) => f.getAttribute("aria-label"))).toEqual(["Change password"]);
    await userEvent.click(remove);
    expect(within(menu).getAllByRole("form").map((f) => f.getAttribute("aria-label"))).toEqual(["Remove password"]);
    expect(sent(server, "PUT", "/api/account/password")).toHaveLength(0);
  });
});
