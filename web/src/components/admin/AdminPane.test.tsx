import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  ACCOUNT_DISABLED,
  ALICE,
  FIRST_ROOM,
  MERLIN,
  MOCK_PASSWORD,
  MOCK_WORLD,
  NOT_YOURSELF,
  ONLY_ADMINS,
  ONLY_WIZARDS_NEW_PLAYERS,
  PLAYER,
  ROCK,
  THING,
  type MockServer,
} from "../../mock/server";
import { GUIDE_TAB, TERMS_PATH, whenLabel, type ObjId } from "../../moot";
import { App } from "../../App";
import {
  atWidth,
  cssRule,
  cssRules,
  make,
  mockServer,
  sent,
  startIn,
  stylesheet,
  withoutRoutes,
} from "../../test/helpers";
import { OpenObject } from "../objects/ObjChip";
import {
  AdminPane,
  FEATURE_MEANWHILE,
  FEATURES_HINT,
  NEW_PLAYERS_HINT,
  NEW_PLAYERS_WIZARDS,
  PROTOTYPE_HINT,
  PROTOTYPE_MEANWHILE,
} from "./AdminPane";
import styles from "./AdminPane.module.css";
import partStyles from "../objects/Parts.module.css";

/** Render AdminPane as Merlin (wizard) by default, or as a non-wizard admin. */
function renderPane({
  open = vi.fn(),
  viewer = MERLIN,
  wizard = true,
  onChanged,
}: { open?: (id: ObjId) => void; viewer?: ObjId; wizard?: boolean; onChanged?: () => void } = {}) {
  render(
    <OpenObject.Provider value={open}>
      <AdminPane active viewer={viewer} wizard={wizard} onChanged={onChanged} />
    </OpenObject.Provider>,
  );
}

/** Return the Account controls cell for a player row. */
const account = async (login: string) => within(await row(login)).getByRole("cell", { name: `Account of ${login}` });

/** Simulate an older server that omits `grants` from /api/admin/players (optionally returning `wizard` booleans). */
function withoutGrants(server: MockServer, wizards: string[] = []): void {
  const handle = server.handle.bind(server);
  vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
    const [status, reply] = handle(method, url, body);
    if (url.pathname !== "/api/admin/players") return [status, reply];
    return [
      status,
      (reply as { login: string; grants?: string[] }[]).map(({ grants: _grants, ...p }) =>
        wizards.length ? { ...p, wizard: wizards.includes(p.login) } : p,
      ),
    ];
  });
}

/** Return `[label, checked, enabled]` tuples for a row's grant checkboxes. */
const grantBoxes = (r: HTMLElement) =>
  within(within(r).getByRole("cell", { name: /^Grants of / }))
    .getAllByRole("checkbox")
    .map((c) => [c.parentElement?.textContent, (c as HTMLInputElement).checked, !(c as HTMLInputElement).disabled]);

/** Find the table row for a player login. */
async function row(login: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table", { name: "Players" });
  const found = within(table)
    .getAllByRole("row")
    .find((r) => r.querySelector("code")?.textContent === login);
  if (!found) throw new Error(`no row for ${login}`);
  return found;
}

const cells = (r: HTMLElement) => Array.from(r.children).map((c) => c.textContent);

describe("AdminPane", () => {
  it("is called Admin, and has titled sections: Players, Invitations, Reports and Settings, in that order", async () => {
    mockServer({ loggedIn: "merlin" });
    renderPane();
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Admin");
    await screen.findByRole("table", { name: "Players" });
    await screen.findByRole("list", { name: "Invites" });
    await screen.findByText("No report waits.");
    const sections = screen.getAllByRole("region");
    expect(sections.map((s) => s.getAttribute("aria-labelledby") && s.querySelector("h3")?.textContent)).toEqual([
      "Players",
      "Invites",
      "Reports",
      "Settings",
    ]);
    expect(sections.map((s) => within(s).getByRole("heading", { level: 3 }).textContent)).toEqual([
      "Players",
      "Invites",
      "Reports",
      "Settings",
    ]);
    expect(within(sections[0]).getByRole("table", { name: "Players" })).toBeDefined();
    expect(within(sections[3]).getByRole("form", { name: "Settings" })).toBeDefined();
  });

  it("lists every player, with the objects they own and may own, their grants, and when they were last seen", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.quotas.set(ALICE, 50);
    renderPane();
    expect(cells(await row("merlin"))).toEqual([
      `#${MERLIN} Merlin`,
      "merlin",
      "11a wizard, no limitchange", // core objects owned by Merlin
      "1a wizard, no limitchange", // Merlin's scheduled verb, exempt from limit
      "programmeradminwizard",
      "a password",
      "offline", // no open WebSocket
      whenLabel(server.accounts[0].last_seen!),
      "DisabledBootExportDelete",
    ]);
    expect(cells(await row("alice"))).toEqual([
      `#${ALICE} Alice`,
      "alice",
      "0 of 50change",
      "1 of 10defaultchange", // Alice's scheduled verb against default limit
      "programmeradminwizard",
      "a password",
      "offline",
      "never",
      "DisabledBootExportDelete",
    ]);
    expect((await row("alice")).children[7].getAttribute("title")).toBe(
      `Joined ${whenLabel(server.accounts[1].created_at)}`,
    );
    expect(grantBoxes(await row("merlin"))).toEqual([
      ["programmer", false, true],
      ["admin", false, true],
      ["wizard", true, true],
    ]);
    expect(grantBoxes(await row("alice"))).toEqual([
      ["programmer", true, true],
      ["admin", false, true],
      ["wizard", false, true],
    ]);
  });

  it("binds no wizard to a quota: the one looking, or one the server says is a wizard", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutGrants(server, ["alice"]);
    renderPane();
    expect(cells(await row("merlin"))[2]).toBe("11a wizard, no limitchange");
    expect(cells(await row("alice"))[2]).toBe("0a wizard, no limitchange");
  });

  it("binds an admin who looks, who is no wizard, to a quota", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "admin");
    withoutGrants(server);
    renderPane({ viewer: ALICE, wizard: false });
    expect(cells(await row("alice"))[2]).toBe("0 of 5defaultchange");
  });

  it("gives and takes away grants with their checkboxes, with PUT", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    await userEvent.click(within(await row("alice")).getByRole("checkbox", { name: "admin" }));
    await waitFor(async () => expect(grantBoxes(await row("alice"))[1]).toEqual(["admin", true, true]));
    await userEvent.click(within(await row("alice")).getByRole("checkbox", { name: "programmer" }));
    await waitFor(async () => expect(grantBoxes(await row("alice"))[0]).toEqual(["programmer", false, true]));
    expect(sent(server, "PUT", `/api/admin/players/${ALICE}`).map((r) => r.body)).toEqual([
      { grants: ["programmer", "admin"] },
      { grants: ["admin"] },
    ]);
    expect(server.grantsOf(ALICE)).toEqual(["admin"]);
  });

  it("lets an admin who is no wizard give programmer only, and says why the others are disabled", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "programmer", "admin");
    renderPane({ viewer: ALICE, wizard: false });
    expect(grantBoxes(await row("merlin"))).toEqual([
      ["programmer", false, true],
      ["admin", false, false],
      ["wizard", true, false],
    ]);
    const wizard = within(await row("merlin")).getByRole("checkbox", { name: "wizard" });
    expect(wizard.parentElement?.title).toBe("Only a wizard can give or take the wizard and admin grants.");
    await userEvent.click(within(await row("merlin")).getByRole("checkbox", { name: "programmer" }));
    await waitFor(() => expect(server.grantsOf(MERLIN)).toEqual(["wizard", "programmer"]));
    expect(sent(server, "PUT", `/api/admin/players/${MERLIN}`).map((r) => r.body)).toEqual([
      { grants: ["programmer", "wizard"] },
    ]);
  });

  it("says why grants were not changed, and shows them as they are", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const r = await row("alice");
    server.accounts.splice(1, 1); // simulate Alice's account being deleted concurrently
    await userEvent.click(within(r).getByRole("checkbox", { name: "admin" }));
    expect((await within(r).findByRole("alert")).textContent).toBe(`Not changed: #${ALICE} is not a player with an account`);
    expect(grantBoxes(r)[1]).toEqual(["admin", false, true]);
  });

  it("has no grants where the server has none", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutGrants(server);
    renderPane();
    expect(cells(await row("alice"))).toEqual([
      `#${ALICE} Alice`,
      "alice",
      "0 of 5defaultchange",
      "1 of 10defaultchange",
      "a password",
      "offline",
      "never",
      "DisabledBootExportDelete",
    ]);
    const table = screen.getByRole("table", { name: "Players" });
    expect(within(table).queryByRole("cell", { name: /^Grants of / })).toBeNull();
    expect(within(table).queryByRole("checkbox", { name: "programmer" })).toBeNull();
  });

  it("says how each player is, with a dot by their name: green online, yellow idle or away, grey offline", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.statuses.set(MERLIN, "online");
    server.statuses.set(ALICE, "idle");
    renderPane();
    const dot = (r: HTMLElement) => within(r).getByRole("img");
    const merlin = await row("merlin");
    expect([dot(merlin).getAttribute("data-status"), dot(merlin).getAttribute("title")]).toEqual(["online", "online"]);
    expect(within(merlin).getByRole("cell", { name: "How merlin is" }).textContent).toBe("online");
    const alice = await row("alice");
    expect([dot(alice).getAttribute("data-status"), dot(alice).getAttribute("title")]).toEqual(["idle", "idle"]);
    expect(within(alice).getByRole("cell", { name: "How alice is" }).textContent).toBe("idle");
  });

  it("shows no status where the server says none", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/admin/players") return [status, reply];
      return [status, (reply as { status?: string }[]).map(({ status: _status, ...p }) => p)];
    });
    renderPane();
    const alice = await row("alice");
    expect(within(alice).queryByRole("img")).toBeNull();
    expect(within(screen.getByRole("table", { name: "Players" })).queryByRole("columnheader", { name: "Status" })).toBeNull();
  });

  it("changes a player's quota in place, and gives them the default again", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    await userEvent.click(within(await row("alice")).getByRole("button", { name: "Change the quota of alice" }));
    const field = screen.getByRole("spinbutton", { name: "Objects alice can own" });
    expect(field).toHaveProperty("value", "");
    expect(field.getAttribute("placeholder")).toBe("default, 5");
    await userEvent.type(field, "2.5{Enter}");
    expect(screen.getByRole("alert").textContent).toMatch(/^A quota is a whole number of objects/);
    await userEvent.clear(field);
    await userEvent.type(field, "7{Enter}");
    await waitFor(async () => expect(cells(await row("alice"))[2]).toBe("0 of 7change"));
    expect(sent(server, "PUT", `/api/admin/players/${ALICE}`).map((r) => r.body)).toEqual([{ quota: { objects: 7 } }]);
    expect(server.quotas.get(ALICE)).toBe(7);

    await userEvent.click(within(await row("alice")).getByRole("button", { name: "Change the quota of alice" }));
    expect(screen.getByRole("spinbutton", { name: "Objects alice can own" })).toHaveProperty("value", "7");
    await userEvent.clear(screen.getByRole("spinbutton", { name: "Objects alice can own" }));
    await userEvent.click(within(await row("alice")).getByRole("button", { name: "Save" }));
    await waitFor(async () => expect(cells(await row("alice"))[2]).toBe("0 of 5defaultchange"));
    expect(sent(server, "PUT", `/api/admin/players/${ALICE}`).at(-1)?.body).toEqual({ quota: { objects: null } });
  });

  it("saves the settings: the default quota, and whether anyone may sign up", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    const quota = within(form).getByLabelText("Objects a player can own by default");
    const signup = within(form).getByRole("checkbox", { name: "Anyone can sign up" });
    const save = within(form).getByRole("button", { name: "Save world settings" });
    expect([(quota as HTMLInputElement).value, (signup as HTMLInputElement).checked]).toEqual(["5", true]);
    expect(save).toHaveProperty("disabled", true);

    await userEvent.clear(quota);
    await userEvent.type(quota, "10");
    await userEvent.click(signup);
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { default_quota: 10, signup: false },
    ]);
    expect([server.objectLimit, server.signupOpen]).toEqual([10, false]);
    expect(cells(await row("alice"))[2]).toBe("0 of 10defaultchange");
    expect(save).toHaveProperty("disabled", true);
  });

  it("saves the grants a new player starts with, and the public address, sending only what changed", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    const starts = within(form).getByRole("group", { name: "A new player starts with" });
    const boxes = () =>
      within(starts)
        .getAllByRole("checkbox")
        .map((c) => [c.parentElement?.textContent, (c as HTMLInputElement).checked, !(c as HTMLInputElement).disabled]);
    // New players can never start with the wizard grant.
    expect(boxes()).toEqual([
      ["programmer", true, true],
      ["admin", false, true],
    ]);
    const address = within(form).getByLabelText(/^The world's public address/);
    expect(address).toHaveProperty("value", "");
    const save = within(form).getByRole("button", { name: "Save world settings" });

    await userEvent.click(within(starts).getByRole("checkbox", { name: "programmer" }));
    await userEvent.type(address, "moot.example.org");
    await userEvent.click(save);
    expect((await within(form).findByRole("alert")).textContent).toMatch(/^The public address is a whole URL/);
    expect(sent(server, "PUT", "/api/admin/settings")).toHaveLength(0);

    await userEvent.clear(address);
    await userEvent.type(address, "https://moot.example.org");
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { default_grants: [], public_url: "https://moot.example.org" },
    ]);
    expect([server.defaultGrants, server.publicUrl]).toEqual([[], "https://moot.example.org"]);

    // Clearing the field sets public_url to null.
    await userEvent.clear(address);
    await userEvent.click(save);
    await waitFor(() => expect(server.publicUrl).toBeNull());
    expect(sent(server, "PUT", "/api/admin/settings").at(-1)?.body).toEqual({ public_url: null });
  });

  it("lets an admin who is no wizard start new players as programmers only", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "admin");
    renderPane({ viewer: ALICE, wizard: false });
    const starts = await screen.findByRole("group", { name: "A new player starts with" });
    expect(
      within(starts)
        .getAllByRole("checkbox")
        .map((c) => (c as HTMLInputElement).disabled),
    ).toEqual([false, true]);
  });

  it("has only the settings the server has", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      if (url.pathname === "/api/admin/settings" && method === "GET") {
        return [200, { default_quota: server.objectLimit, signup: server.signupOpen }];
      }
      return handle(method, url, body);
    });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    expect(within(form).queryByRole("group")).toBeNull();
    expect(within(form).queryByLabelText(/^The world's public address/)).toBeNull();
    expect(within(form).queryByLabelText(/^World name/)).toBeNull();
    expect(within(form).queryByLabelText(/^Minimum age/)).toBeNull();
    expect(within(form).queryByLabelText(/^Terms/)).toBeNull();
    await userEvent.click(within(form).getByRole("checkbox", { name: "Anyone can sign up" }));
    await userEvent.click(within(form).getByRole("button", { name: "Save world settings" }));
    await waitFor(() => expect(server.signupOpen).toBe(false));
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([{ signup: false }]);
  });

  it("says who each player is at the provider they sign in through", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.accounts[1].identity = { provider: "GitHub", subject: "583231", username: "alice" };
    renderPane();
    const table = await screen.findByRole("table", { name: "Players" });
    expect(within(table).getByRole("columnheader", { name: "Logs in with" })).toBeDefined();
    expect(within(await row("alice")).getByRole("cell", { name: "How alice logs in" }).textContent).toBe(
      "GitHub: alice",
    );
    expect(within(await row("merlin")).getByRole("cell", { name: "How merlin logs in" }).textContent).toBe(
      "a password",
    );
    server.accounts[1].identity = { provider: "GitHub", subject: "583231", username: null };
    await userEvent.click(screen.getByRole("button", { name: "Refresh the Admin pane" }));
    await waitFor(async () =>
      expect(within(await row("alice")).getByRole("cell", { name: "How alice logs in" }).textContent).toBe("GitHub"),
    );
  });

  it("has no column of identities where the server says nothing of them", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/admin/players") return [status, reply];
      return [status, (reply as { identity?: unknown }[]).map(({ identity: _identity, ...p }) => p)];
    });
    renderPane();
    await row("alice");
    expect(screen.queryByRole("columnheader", { name: "Logs in with" })).toBeNull();
  });

  it("renames the world, sending only its name", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    const name = within(form).getByLabelText(/^World name/);
    expect(name).toHaveProperty("value", MOCK_WORLD);
    const save = within(form).getByRole("button", { name: "Save world settings" });
    await userEvent.clear(name);
    await userEvent.type(name, "   ");
    await userEvent.click(save);
    expect((await within(form).findByRole("alert")).textContent).toBe("The world's name is 1 to 60 characters.");
    expect(sent(server, "PUT", "/api/admin/settings")).toHaveLength(0);

    await userEvent.clear(name);
    await userEvent.type(name, "  Moot   for Friends ");
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([{ world_name: "Moot for Friends" }]);
    expect(server.worldName).toBe("Moot for Friends");
    expect(name).toHaveProperty("value", "Moot for Friends");
    expect(save).toHaveProperty("disabled", true); // form is clean again
  });

  it("shows a player's object from their chip", async () => {
    mockServer({ loggedIn: "merlin" });
    const open = vi.fn();
    renderPane({ open });
    await userEvent.click(within(await row("alice")).getByRole("button", { name: `#${ALICE} Alice` }));
    expect(open).toHaveBeenCalledWith(ALICE);
  });

  it("disables a player, who may then not log in, for the reason given beside it, which Enter changes", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const box = () => within(screen.getByRole("cell", { name: "Account of alice" })).getByRole("checkbox");
    const why = () => screen.getByRole("textbox", { name: "Why alice is disabled" });
    await account("alice");
    expect([box()].map((b) => (b as HTMLInputElement).checked)).toEqual([false]);
    expect(why()).toHaveProperty("value", "");
    await userEvent.type(why(), "  Spam   in the garden. ");
    await userEvent.click(box());
    await waitFor(() => expect(box()).toHaveProperty("checked", true));
    const bodies = () => sent(server, "PUT", `/api/admin/players/${ALICE}`).map((r) => r.body);
    expect(bodies()).toEqual([{ disabled: true, disabled_reason: "Spam   in the garden." }]);
    await waitFor(() => expect(why()).toHaveProperty("value", "Spam in the garden.")); // normalized by server
    const [status, refused] = server.handle("POST", new URL("http://mock/api/login"), {
      login: "alice",
      password: MOCK_PASSWORD,
    });
    expect([status, refused]).toEqual([403, { error: ACCOUNT_DISABLED }]);

    // Pressing Enter while already disabled updates the reason.
    await userEvent.clear(why());
    await userEvent.type(why(), "Spam, twice.{Enter}");
    expect(await within(await account("alice")).findByText("Saved why.")).toBeDefined();
    expect(bodies().at(-1)).toEqual({ disabled: true, disabled_reason: "Spam, twice." });
    expect(server.accounts[1].disabled_reason).toBe("Spam, twice.");

    // Re-enabling clears the stored reason.
    await userEvent.click(box());
    await waitFor(() => expect(server.accounts[1].disabled).toBe(false));
    expect(bodies().at(-1)).toEqual({ disabled: false });
    await waitFor(() => expect(why()).toHaveProperty("value", ""));

    // Pressing Enter with an empty reason disables the account without sending disabled_reason.
    await userEvent.type(why(), "{Enter}");
    await waitFor(() => expect(server.accounts[1].disabled).toBe(true));
    expect(bodies().at(-1)).toEqual({ disabled: true });
    expect(server.handle("GET", new URL("http://mock/api/admin/players"), undefined)[1]).toContainEqual(
      expect.objectContaining({ login: "alice", disabled: true, disabled_reason: "" }),
    );
  });

  it("keeps Disabled ticked once it is saved, while the players are asked for again, and as they say it", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const box = () => within(screen.getByRole("cell", { name: "Account of alice" })).getByRole("checkbox");
    await account("alice");
    const rows = () => sent(server, "GET", "/api/admin/players").length;
    const before = rows();
    // Hold the post-PUT player list refresh until released.
    let letGo = () => {};
    const held = new Promise<void>((done) => (letGo = done));
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      const reply = server.fetch(input, init);
      const again = (init?.method ?? "GET") === "GET" && String(input).endsWith("/api/admin/players");
      if (again && sent(server, "PUT", `/api/admin/players/${ALICE}`).length > 0) await held;
      return reply;
    });
    await userEvent.click(box());
    await waitFor(() => expect(rows()).toBe(before + 1));
    await waitFor(() => expect(box()).toHaveProperty("disabled", false)); // PUT finished
    expect(server.accounts[1].disabled).toBe(true);
    expect(box()).toHaveProperty("checked", true); // retains saved value while refresh is pending
    await act(async () => {
      letGo();
      await new Promise((done) => setTimeout(done, 20)); // allow refreshed rows to render
    });
    expect(box()).toHaveProperty("checked", true); // reflects refreshed row
    // Verify unchecking behaves the same way.
    await userEvent.click(box());
    await waitFor(() => expect(server.accounts[1].disabled).toBe(false));
    await waitFor(() => expect(rows()).toBe(before + 2));
    expect(box()).toHaveProperty("checked", false);
  });

  it("says why a player was not disabled", async () => {
    mockServer({ loggedIn: "merlin" });
    renderPane();
    await userEvent.click(within(await account("merlin")).getByRole("checkbox", { name: "Disabled" }));
    expect((await within(await account("merlin")).findByRole("alert")).textContent).toBe(
      "Not changed: You can't disable yourself.",
    );
    expect(within(await account("merlin")).getByRole("checkbox", { name: "Disabled" })).toHaveProperty(
      "checked",
      false,
    );
  });

  it("boots a player, and links to the export of their data", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const cell = await account("alice");
    await userEvent.click(within(cell).getByRole("button", { name: "Boot alice" }));
    expect((await within(cell).findByRole("status")).textContent).toBe(
      "Booted. They are disconnected everywhere until they reconnect.",
    );
    expect(sent(server, "POST", `/api/admin/players/${ALICE}/boot`)).toHaveLength(1);
    const link = within(cell).getByRole("link", { name: "Export alice" });
    expect([link.getAttribute("href"), link.hasAttribute("download")]).toEqual([
      `/api/admin/players/${ALICE}/export`,
      true,
    ]);
  });

  it("deletes a player from the dialog, with no password, deleting what they made", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.session = server.accounts[0]; // switch to Merlin
    renderPane();
    await userEvent.click(within(await account("alice")).getByRole("button", { name: "Delete alice" }));
    const dialog = screen.getByRole("dialog", { name: "Delete Alice's account" });
    expect(within(dialog).getByText(/^Alice is logged out everywhere and their login is deleted for good/)).toBeDefined();
    expect(within(dialog).queryByLabelText("Your password")).toBeNull();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Choose what happens to what they made.");
    await userEvent.click(within(dialog).getByRole("radio", { name: "Delete everything they made" }));
    expect(within(dialog).getByText(/^Their player and everything they made are recycled\./)).toBeDefined();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Type alice to confirm.");
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "alice{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(
        within(screen.getByRole("table", { name: "Players" }))
          .getAllByRole("row")
          .map((r) => r.querySelector("code")?.textContent),
      ).toEqual([undefined, "merlin"]),
    );
    expect(sent(server, "DELETE", `/api/admin/players/${ALICE}`).map((r) => r.body)).toEqual([{ objects: "delete" }]);
    expect(server.objects.has(lamp.id)).toBe(false);
    expect(screen.getByRole("status").textContent).toBe("Deleted alice. 2 objects recycled.");
  });

  it("deletes a player, leaving their things to the toad their player becomes, which it names", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    server.session = server.accounts[0]; // switch to Merlin
    renderPane();
    await userEvent.click(within(await account("alice")).getByRole("button", { name: "Delete alice" }));
    const dialog = screen.getByRole("dialog", { name: "Delete Alice's account" });
    await userEvent.click(within(dialog).getByRole("radio", { name: "Leave their things to the world" }));
    expect(
      within(dialog).getByText(/^Their player becomes a thing called “Alice \(former player\)”. It keeps everything/),
    ).toBeDefined();
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "alice{Enter}");
    const notice = await screen.findByText(/^Deleted alice\./);
    expect(notice.textContent).toBe(
      `Deleted alice. What they owned (1 object) stays with #${ALICE} Alice (former player).`,
    );
    expect(within(notice).getByRole("button", { name: `#${ALICE} Alice (former player)` })).toBeDefined();
    expect([server.obj(ALICE).name, server.obj(lamp.id).owner]).toEqual(["Alice (former player)", ALICE]);
  });

  it("shows the server's refusal to delete a player, a 409, in the dialog", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    await userEvent.click(within(await account("merlin")).getByRole("button", { name: "Delete merlin" }));
    const dialog = screen.getByRole("dialog", { name: "Delete Merlin's account" });
    await userEvent.click(within(dialog).getByRole("radio", { name: "Leave their things to the world" }));
    await userEvent.type(within(dialog).getByLabelText(/^Type .* to confirm$/), "merlin{Enter}");
    expect((await within(dialog).findByRole("alert")).textContent).toBe(NOT_YOURSELF);
    expect(server.accounts.some((a) => a.login === "merlin")).toBe(true);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("has no account controls where the server says nothing of them", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/admin/players") return [status, reply];
      return [status, (reply as { disabled?: boolean }[]).map(({ disabled: _d, ...p }) => p)];
    });
    renderPane();
    await row("alice");
    expect(screen.queryByRole("columnheader", { name: "Account" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Boot alice" })).toBeNull();
  });

  it("lists the reports that wait, which it resolves and deletes, and those resolved under Show resolved", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const spam = server.report(ALICE, "Someone is shouting in the garden.", FIRST_ROOM);
    server.report(MERLIN, "The rock is too heavy.", null);
    server.report(ALICE, "The gate squeaks.", FIRST_ROOM, true);
    const onChanged = vi.fn();
    renderPane({ onChanged });
    const waiting = await screen.findByRole("list", { name: "Reports waiting" });
    const items = within(waiting).getAllByRole("listitem");
    expect(items.map((i) => i.getAttribute("aria-label"))).toEqual([
      `Report 2 from Merlin`,
      `Report ${spam.id} from Alice`,
    ]);
    const alice = items[1];
    expect(within(alice).getByText(`Report ${spam.id}`)).toBeDefined();
    expect(within(alice).getByText("Someone is shouting in the garden.")).toBeDefined();
    const who = within(alice).getByText("Alice"); // styled as an interactive player name
    expect([who.className, who.dataset.part]).toEqual([partStyles.mark, "player"]);
    expect(within(alice).getByText("in The First Room")).toBeDefined();
    expect(within(alice).getByText(whenLabel(server.reportView(spam).created_at))).toBeDefined();
    expect(within(items[0]).queryByText(/^in /)).toBeNull(); // no location reported
    expect(screen.queryByRole("list", { name: "Reports resolved" })).toBeNull();
    expect(onChanged).toHaveBeenCalled();

    // Resolving with a note moves the report into Show resolved with resolver metadata.
    onChanged.mockClear();
    await userEvent.click(within(alice).getByRole("button", { name: "Resolve" }));
    const form = within(alice).getByRole("form", { name: `Resolve report ${spam.id}` });
    const note = within(form).getByLabelText("Note");
    expect(document.activeElement).toBe(note);
    expect(within(form).getByText("What you did about it, if you like.").id).toBe(
      note.getAttribute("aria-describedby"),
    );
    expect(within(alice).getAllByRole("button", { name: "Resolve" })).toHaveLength(1); // only the form submit button
    await userEvent.type(note, "Asked them to stop.");
    await userEvent.click(within(form).getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(within(waiting).getAllByRole("listitem")).toHaveLength(1));
    expect(sent(server, "POST", `/api/admin/reports/${spam.id}/resolve`).map((r) => r.body)).toEqual([
      { note: "Asked them to stop." },
    ]);
    expect(onChanged).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("checkbox", { name: "Show resolved (2)" }));
    const resolved = screen.getByRole("list", { name: "Reports resolved" });
    expect(within(resolved).getAllByRole("listitem")).toHaveLength(2);
    expect(within(resolved).queryByRole("button", { name: "Resolve" })).toBeNull();
    const shouting = within(resolved).getByRole("listitem", { name: `Report ${spam.id} from Alice` });
    const resolvedAt = server.reportView(server.reports[0]).resolved_at!;
    const said = await within(shouting).findByText(/^resolved/);
    expect(said.textContent).toBe(`resolved by Merlin ${whenLabel(resolvedAt)}`);
    expect(within(shouting).getByRole("figure", { name: "Note" }).textContent).toBe("NoteAsked them to stop.");
    // Legacy resolved report with no resolver or note renders only the timestamp.
    const squeak = within(resolved).getByText("The gate squeaks.").closest("li")!;
    const squeakAt = server.reportView(server.reports[2]).resolved_at!;
    expect(within(squeak).getByText(/^resolved/).textContent).toBe(`resolved ${whenLabel(squeakAt)}`);
    expect(within(squeak).queryByRole("figure", { name: "Note" })).toBeNull();

    // Deleting uses the in-page confirmation dialog, never window.confirm().
    const native = vi.spyOn(window, "confirm");
    const gate = within(resolved).getByText("The gate squeaks.").closest("li")!;
    const remove = within(gate).getByRole("button", { name: "Delete" });
    await userEvent.click(remove);
    const asked = screen.getByRole("alertdialog", { name: "Delete the report from Alice?" });
    expect(within(asked).getByText("It is gone for good. You can't undo this.")).toBeDefined();
    await userEvent.click(within(asked).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(sent(server, "DELETE", "/api/admin/reports/3")).toHaveLength(0);
    await userEvent.click(remove);
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(within(resolved).getAllByRole("listitem")).toHaveLength(1));
    expect(native).not.toHaveBeenCalled();
    expect(server.reports.map((r) => r.text)).toEqual(["Someone is shouting in the garden.", "The rock is too heavy."]);
  });

  it("shows the copy a report of a message holds: its sender marked, when it was sent, and its words", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const bob = server.makePlayer("bob", "Bob", null).player;
    const sentAt = Date.UTC(2026, 10, 3, 14, 3);
    server.sendMessage(bob, ALICE, "Give me your password,\nor else.", sentAt);
    server.sendMessage(bob, ALICE, "Never mind.", sentAt + 60_000); // unreported message must not appear
    server.session = server.accounts.find((a) => a.player === ALICE)!;
    expect(server.reportMessage(ALICE, bob, 1, { text: "" })[0]).toBe(201);
    server.report(ALICE, "The gate squeaks.", FIRST_ROOM); // non-message report
    server.session = server.accounts.find((a) => a.player === MERLIN)!;
    renderPane();
    const waiting = await screen.findByRole("list", { name: "Reports waiting" });
    const [gate, reported] = within(waiting).getAllByRole("listitem");
    const copy = within(reported).getByRole("figure", { name: "Message from Bob" });
    const mark = within(copy).getByText("Bob");
    expect(mark.className).toBe(partStyles.mark);
    expect(mark.dataset.part).toBe("player");
    const facts = `Message from Bob #${bob}, sent ${whenLabel(sentAt / 1000)}`;
    expect(copy.querySelector("figcaption")?.textContent).toBe(facts);
    expect(copy.querySelector("time")?.getAttribute("dateTime")).toBe(new Date(sentAt).toISOString());
    expect(copy.querySelector("blockquote")?.textContent).toBe("Give me your password,\nor else.");
    expect(within(reported).getByText("No reason given.")).toBeDefined();
    expect(within(waiting).queryByText("Never mind.")).toBeNull();
    expect(within(gate).queryByRole("figure")).toBeNull();
    expect(within(gate).queryByText("No reason given.")).toBeNull();
  });

  it("asks for the reports again as the server says they changed, with no reconnect", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { rerender } = render(<AdminPane active viewer={MERLIN} wizard reports={0} />);
    expect(await screen.findByText("No report waits.")).toBeDefined();
    server.report(ALICE, "Someone is shouting in the garden.", FIRST_ROOM);
    rerender(<AdminPane active viewer={MERLIN} wizard reports={1} />);
    const waiting = await screen.findByRole("list", { name: "Reports waiting" });
    expect(within(waiting).getByText("Someone is shouting in the garden.")).toBeDefined();
  });

  it("says a report's reporter is a deleted account, once theirs is gone", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.report(ALICE, "Shouting.");
    server.accounts.splice(1, 1); // delete Alice's account
    renderPane();
    const item = await screen.findByRole("listitem", { name: "Report 1 from a deleted account" });
    expect(within(item).getByText("from a deleted account")).toBeDefined();
    expect(within(item).queryByRole("button", { name: /Alice/ })).toBeNull();
  });

  it("resolves a report with no note, and counts a note as it nears the most, refusing one past it", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const report = server.report(ALICE, "The gate squeaks.");
    renderPane();
    const item = await screen.findByRole("listitem", { name: `Report ${report.id} from Alice` });
    await userEvent.click(within(item).getByRole("button", { name: "Resolve" }));
    const form = within(item).getByRole("form", { name: `Resolve report ${report.id}` });
    // Cancel closes the resolve form without sending a request.
    await userEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(within(item).queryByRole("form")).toBeNull();
    expect(sent(server, "POST", `/api/admin/reports/${report.id}/resolve`)).toHaveLength(0);
    await userEvent.click(within(item).getByRole("button", { name: "Resolve" }));
    const note = within(item).getByLabelText("Note");
    // Show character count near the limit and disable submit when over the limit.
    fireEvent.change(note, { target: { value: "x".repeat(450) } });
    expect(within(item).getByText("450 of 500 characters.")).toBeDefined();
    fireEvent.change(note, { target: { value: "x".repeat(501) } });
    expect(within(item).getByText("501 of 500 characters. Make it shorter to send it.")).toBeDefined();
    expect(within(item).getByRole("button", { name: "Resolve" })).toHaveProperty("disabled", true);
    fireEvent.change(note, { target: { value: "  " } });
    await userEvent.click(within(item).getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(server.reports[0].resolved).toBe(true));
    expect(sent(server, "POST", `/api/admin/reports/${report.id}/resolve`).map((r) => r.body)).toEqual([undefined]);
    expect(server.reportView(server.reports[0])).toMatchObject({ resolved_by: { id: MERLIN }, note: "" });
  });

  it("shows the names a player had before, under their name, with when each ended", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const until = Date.UTC(2026, 10, 3, 14, 3);
    server.formerNames.set(ALICE, [
      { name: "Iark", until },
      { name: "Allie", until: until - 86_400_000 },
    ]);
    renderPane();
    const header = within(await row("alice")).getByRole("rowheader");
    const former = within(header).getByText(/^Earlier names/);
    expect(former.textContent).toBe("Earlier names: Iark and Allie");
    expect(within(former).getByText("Iark").title).toBe(`Until ${whenLabel(until / 1000)}`);
    expect(within(await row("merlin")).getByRole("rowheader").textContent).not.toMatch(/Earlier/);
  });

  it("says who last locked or unlocked the core and when, beside its lock, and the rest on request", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    const at = Date.UTC(2026, 10, 3, 14, 3);
    server.coreChanges.push({ locked: false, by: MERLIN, at }, { locked: true, by: MERLIN, at: at + 3_600_000 });
    renderPane();
    const core = await screen.findByRole("switch", { name: "Core locked" });
    const section = core.closest("section")!;
    expect(within(section).getByText(`Locked by Merlin, ${whenLabel((at + 3_600_000) / 1000)}`)).toBeDefined();
    const earlier = within(section).getByText("Earlier changes", { selector: "summary" });
    const list = within(section).getByRole("list", { name: "Earlier changes", hidden: true });
    expect(list.textContent).toBe(`Unlocked by Merlin, ${whenLabel(at / 1000)}`);
    expect(earlier.closest("details")?.open).toBe(false); // collapsed by default
    // Toggling the switch displays the latest change returned by the server.
    await userEvent.click(core);
    await within(section).findByText(/^Unlocked by Merlin, /, { selector: "p" });
    expect(server.coreChanges).toHaveLength(3);
  });

  it("says so when no report waits, and has no reports where the server has none", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { unmount } = render(<AdminPane active viewer={MERLIN} wizard />);
    expect(await screen.findByText("No report waits.")).toBeDefined();
    expect(screen.queryByRole("checkbox", { name: /^Show resolved/ })).toBeNull();
    unmount();

    // Baseline existing GET count from the first mount before checking the second mount.
    withoutRoutes(server, /^\/api\/admin\/reports/);
    const asked = sent(server, "GET", "/api/admin/reports").length;
    render(<AdminPane active viewer={MERLIN} wizard />);
    await row("alice");
    await waitFor(() => expect(sent(server, "GET", "/api/admin/reports").length).toBeGreaterThan(asked));
    // Section unmounts once the 404 response arrives.
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Reports" })).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("saves the minimum age and the terms, and links to the terms once there are some", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    const age = within(form).getByLabelText("Minimum age to sign up, 0 for none");
    const terms = within(form).getByLabelText(/^Terms in markdown/);
    expect([(age as HTMLInputElement).value, (terms as HTMLTextAreaElement).value]).toEqual(["0", ""]);
    expect(within(form).queryByRole("link", { name: "View the terms" })).toBeNull();
    const save = within(form).getByRole("button", { name: "Save world settings" });

    await userEvent.clear(age);
    await userEvent.type(age, "30");
    await userEvent.click(save);
    expect((await within(form).findByRole("alert")).textContent).toBe(
      "The minimum age is a whole number of years from 0 to 21. Use 0 for none.",
    );
    expect(sent(server, "PUT", "/api/admin/settings")).toHaveLength(0);

    await userEvent.clear(age);
    await userEvent.type(age, "13");
    await userEvent.type(terms, "# The terms\n\nBe kind.\n");
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { min_age: 13, terms: "# The terms\n\nBe kind." },
    ]);
    expect([server.minAge, server.terms]).toEqual([13, "# The terms\n\nBe kind."]);
    // Open in the shared guide tab with opener preserved so the page omits "Open Moot".
    const view = within(form).getByRole("link", { name: "View the terms" });
    const attributes = ["href", "target", "rel"].map((a) => view.getAttribute(a));
    expect([view.textContent, ...attributes]).toEqual(["View", TERMS_PATH, GUIDE_TAB, "opener"]);
    expect(save).toHaveProperty("disabled", true);

    // Clearing both fields resets min_age to 0 and terms to empty.
    await userEvent.clear(age);
    await userEvent.clear(terms);
    await userEvent.click(save);
    await waitFor(() => expect([server.minAge, server.terms]).toEqual([0, ""]));
    expect(sent(server, "PUT", "/api/admin/settings").at(-1)?.body).toEqual({ min_age: 0, terms: "" });
  });

  it("names its Refresh apart from the other panes', and asks for all of it again with it", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    await row("alice");
    const refresh = screen.getByRole("button", { name: "Refresh the Admin pane" });
    expect([refresh.querySelector("svg")?.dataset.icon, refresh.title]).toEqual([
      "refresh",
      "Ask again for the players, invites, reports and settings",
    ]);
    const asked = ["players", "settings", "invites", "reports"].map((p) => sent(server, "GET", `/api/admin/${p}`).length);
    await userEvent.click(refresh);
    await waitFor(() =>
      ["players", "settings", "invites", "reports"].forEach((p, i) =>
        expect(sent(server, "GET", `/api/admin/${p}`).length).toBeGreaterThan(asked[i]),
      ),
    );
  });

  it("asks for the players again every few seconds while shown, so what is done elsewhere shows", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { rerender } = render(<AdminPane active viewer={MERLIN} wizard interval={40} />);
    const status = async () => within(await row("alice")).getByRole("cell", { name: "How alice is" }).textContent;
    expect(await status()).toBe("offline");
    const settings = sent(server, "GET", "/api/admin/settings").length;
    // Simulate concurrent changes on the server (connect, disable, quota update).
    server.statuses.set(ALICE, "online");
    server.accounts[1].disabled = true;
    server.quotas.set(ALICE, 1);
    await waitFor(async () => expect(await status()).toBe("online"));
    const box = within(await account("alice")).getByRole("checkbox", { name: "Disabled" });
    await waitFor(() => expect(box).toHaveProperty("checked", true));
    expect(cells(await row("alice"))[2]).toBe("0 of 1change");
    // Background polling must not refetch settings, preserving unsaved form edits.
    expect(sent(server, "GET", "/api/admin/settings")).toHaveLength(settings);

    // Polling stops when inactive.
    rerender(<AdminPane active={false} viewer={MERLIN} wizard interval={40} />);
    const asked = sent(server, "GET", "/api/admin/players").length;
    await new Promise((done) => setTimeout(done, 120));
    expect(sent(server, "GET", "/api/admin/players")).toHaveLength(asked);
  });

  it("says why it could not list the players", async () => {
    mockServer({ loggedIn: "alice" });
    renderPane();
    expect((await screen.findByRole("alert")).textContent).toBe(`Could not list the players: ${ONLY_ADMINS}`);
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("AdminPane, the quota of schedules", () => {
  const headers = async () =>
    within(await screen.findByRole("table", { name: "Players" }))
      .getAllByRole("columnheader")
      .map((h) => h.textContent);

  it("has each player's beside their objects, changed in place, and given the default again", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    expect((await headers()).slice(0, 4)).toEqual(["Player", "Login", "Objects", "Schedules"]);
    await userEvent.click(within(await row("alice")).getByRole("button", { name: "Change the schedule quota of alice" }));
    const field = screen.getByRole("spinbutton", { name: "Schedules alice can keep" });
    expect(field.getAttribute("placeholder")).toBe("default, 10");
    await userEvent.type(field, "1.5{Enter}");
    expect(screen.getByRole("alert").textContent).toMatch(/^A quota is a whole number of schedules/);
    await userEvent.clear(field);
    await userEvent.type(field, "4{Enter}");
    await waitFor(async () => expect(cells(await row("alice"))[3]).toBe("1 of 4change")); // custom override hides "default"
    expect(sent(server, "PUT", `/api/admin/players/${ALICE}`).map((r) => r.body)).toEqual([{ quota: { schedules: 4 } }]);
    expect([server.scheduleQuotas.get(ALICE), server.quotas.get(ALICE)]).toEqual([4, undefined]); // object quota untouched

    await userEvent.click(within(await row("alice")).getByRole("button", { name: "Change the schedule quota of alice" }));
    const again = screen.getByRole("spinbutton", { name: "Schedules alice can keep" });
    expect(again).toHaveProperty("value", "4");
    await userEvent.clear(again);
    await userEvent.type(again, "{Enter}");
    await waitFor(async () => expect(cells(await row("alice"))[3]).toBe("1 of 10defaultchange"));
    expect(sent(server, "PUT", `/api/admin/players/${ALICE}`).at(-1)?.body).toEqual({ quota: { schedules: null } });
  });

  it("says how many each player has, of how many they may, as the server counts them", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.scheduleQuotas.set(ALICE, 1);
    renderPane();
    expect(cells(await row("alice"))[3]).toBe("1 of 1change"); // Alice's existing scheduled verb
    expect(within(await row("alice")).getByText("1 of 1").dataset.full).toBe("true");
    expect(cells(await row("merlin"))[3]).toBe("1a wizard, no limitchange");
    expect(within(await row("merlin")).getByText("1", { exact: true }).dataset.full).toBe("false");

    // Remove Alice's schedule and refresh to verify count drops to 0.
    server.tasks = server.tasks.filter((t) => !(t.kind === "schedule" && t.owner === ALICE));
    await userEvent.click(screen.getByRole("button", { name: "Refresh the Admin pane" }));
    await waitFor(async () => expect(cells(await row("alice"))[3]).toBe("0 of 1change"));
    expect(within(await row("alice")).getByText("0 of 1").dataset.full).toBe("false");
  });

  it("shows the limit alone, as before, from a server that says not how many each player has", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, reply] = handle(method, url, body);
      if (url.pathname !== "/api/admin/players") return [status, reply];
      return [status, (reply as { schedules?: number }[]).map(({ schedules: _schedules, ...p }) => p)];
    });
    renderPane();
    expect(cells(await row("alice"))[3]).toBe("10defaultchange");
    expect(within(await row("alice")).getByText("10", { exact: true }).dataset.full).toBe("false");
    expect(cells(await row("merlin"))[3]).toBe("a wizard, no limitchange");
    expect(cells(await row("alice"))[2]).toBe("0 of 5defaultchange"); // object count remains unaffected
  });

  it("saves the default, and what a new password must be, in the settings, saying the server's refusal", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const form = await screen.findByRole("form", { name: "Settings" });
    const schedules = within(form).getByLabelText(
      "Verbs a player can keep scheduled by default",
    ) as HTMLInputElement;
    const length = within(form).getByLabelText("Minimum password length, in characters") as HTMLInputElement;
    const kinds = within(form).getByLabelText(/^How many of lowercase, uppercase, digits and symbols/) as HTMLInputElement;
    expect([schedules.value, length.value, kinds.value]).toEqual(["10", "10", "0"]);
    const save = within(form).getByRole("button", { name: "Save world settings" });

    await userEvent.clear(kinds);
    await userEvent.type(kinds, "7");
    await userEvent.click(save);
    expect(within(form).getByRole("alert").textContent).toBe("A password's classes are a whole number from 0 to 4.");
    expect(sent(server, "PUT", "/api/admin/settings")).toEqual([]);

    await userEvent.clear(kinds);
    await userEvent.type(kinds, "2");
    await userEvent.clear(schedules);
    await userEvent.type(schedules, "3");
    await userEvent.click(save);
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { default_schedules: 3, password_classes: 2 }, // only modified fields
    ]);
    expect([server.scheduleLimit, server.passwordRules]).toEqual([3, { min_length: 10, classes: 2 }]);

    // Server-side bounds error surfaces verbatim.
    await userEvent.clear(length);
    await userEvent.type(length, "4");
    await userEvent.click(save);
    expect((await within(form).findByRole("alert")).textContent).toBe(
      "Not saved: A password's minimum length is a whole number from 8 to 128.",
    );
  });

  it("has neither where the server has no quota of schedules, nor rules for passwords", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.scheduleLimit = null;
    server.passwordRules = null;
    renderPane();
    expect(await headers()).not.toContain("Schedules");
    expect(cells(await row("alice"))[3]).not.toMatch(/change$/); // column 3 is now Grants
    const form = await screen.findByRole("form", { name: "Settings" });
    expect(within(form).queryByLabelText(/^Verbs a player can keep scheduled/)).toBeNull();
    expect(within(form).queryByLabelText(/^Minimum password length/)).toBeNull();
    expect(within(form).queryByLabelText(/^How many of lowercase/)).toBeNull();
  });
});

describe("AdminPane, the players on a narrow screen", () => {
  it("scrolls the table sideways, not squeezing it, each cell on one line, the player's column in view", async () => {
    const css = await stylesheet("AdminPane.module.css");
    expect(cssRule(css, ".tableBox")).toMatchObject({ "overflow-x": "auto" });
    // Size table to content (at least 100%) so cells scroll rather than wrapping.
    expect(cssRule(css, ".table")).toMatchObject({ width: "max-content", "min-width": "100%" });
    expect(cssRule(css, ".table th,\n.table td")).toMatchObject({ "white-space": "nowrap" });
    // Keep the Player column pinned at the left edge while scrolling.
    expect(cssRule(css, ".table th:first-child")).toMatchObject({
      position: "sticky",
      left: "0",
      "z-index": "1",
      background: "var(--bg)",
    });
    // Prevent wrapping inside inline control groups.
    expect(cssRule(css, ".table .grants,\n.table .quota")).toEqual({ "flex-wrap": "nowrap" });
    expect(cssRule(css, ".accountLine")).toMatchObject({ display: "flex" });
    expect(cssRule(css, ".disable")).toMatchObject({ display: "flex" });
    expect(cssRule(css, ".account .buttons")).toMatchObject({ "flex-wrap": "nowrap" });
    // Status and error paragraphs below a cell's controls may wrap normally.
    expect(cssRule(css, ".table td p")).toMatchObject({ "white-space": "normal" });
  });

  // jsdom does not compute layout, so assert the CSS alignment rules directly.
  it("lines up all of a row on one line: the player's chip, each cell's text, and the controls", async () => {
    const css = await stylesheet("AdminPane.module.css");
    // Align text cells to the standard control height.
    expect(cssRule(css, ".table tbody th,\n.table tbody td")).toEqual({ "line-height": "var(--control)" });
    // Match ObjChip height to --control and top-align it in the first column.
    expect(cssRule(await stylesheet("ObjChip.module.css"), ".chip")["min-height"]).toBe("var(--control)");
    expect(cssRule(css, ".table th:first-child > :last-child")).toMatchObject({ "vertical-align": "top" });
    // Vertically center inline flex controls within the row line.
    expect(cssRule(css, ".check")).toMatchObject({ display: "flex", "align-items": "center" });
    expect(cssRule(css, ".accountLine")).toMatchObject({ display: "flex", "align-items": "center" });
    expect(cssRule(css, ".disable")).toMatchObject({ display: "flex", "align-items": "center" });
    // Top-align cells so multi-line messages underneath do not shift the first line; reset line-height inside them.
    expect(cssRule(css, ".table th,\n.table td")).toMatchObject({ "vertical-align": "top" });
    expect(cssRule(css, ".table td p,\n.table td form,\n.table td input")).toEqual({ "line-height": "1.5" });
    // Guard against stray line-height or vertical-align overrides on table selectors.
    const rules = cssRules(css).filter((r) => r.selector.includes(".table"));
    const lined = rules.filter((r) => "line-height" in r.declarations || "vertical-align" in r.declarations);
    expect(lined.map((r) => r.selector)).toEqual([
      ".table th,\n.table td",
      ".table tbody th,\n.table tbody td",
      ".table td p,\n.table td form,\n.table td input",
      ".table th:first-child > :last-child",
    ]);
  });

  // Keep scroll-padding-left equal to the sticky first column width so focused controls never scroll underneath it.
  it("scrolls a control into view clear of the player's column, which is as wide as the box keeps clear", async () => {
    const css = await stylesheet("AdminPane.module.css");
    const box = cssRule(css, ".tableBox");
    expect(box["--player"]).toMatch(/^\d+(\.\d+)?rem$/);
    expect(box["scroll-padding-left"]).toBe("var(--player)");
    const player = cssRule(css, ".table th:first-child");
    expect(player.left).toBe("0");
    expect(player).toMatchObject({
      width: "var(--player)",
      "min-width": "var(--player)",
      "max-width": "var(--player)",
      overflow: "hidden",
    });
    // Ellipsize long player names inside their chip rather than expanding the sticky column.
    expect(cssRule(css, ".table th:first-child > :last-child")).toMatchObject({ "max-width": "calc(100% - 1em)" });
    // Ensure no other rules compete for sticky positioning, z-index, or scroll-padding.
    const rules = cssRules(css);
    const padded = rules.filter((r) => Object.keys(r.declarations).some((k) => k.startsWith("scroll-padding")));
    expect(padded.map((r) => r.selector)).toEqual([".tableBox"]);
    const stacked = rules.filter((r) => "z-index" in r.declarations || r.declarations.position === "sticky");
    expect(stacked.map((r) => r.selector)).toEqual([".table th:first-child"]);
  });

  it("shows each player's row at a phone's width, in the box that scrolls, their account on one line", async () => {
    atWidth(390);
    startIn("build");
    const server = mockServer({ loggedIn: "merlin" });
    render(<App />);
    await within((await screen.findAllByRole("banner"))[0]).findByText("Connected");
    await userEvent.click(within(screen.getByRole("tablist", { name: "Panes" })).getByRole("tab", { name: "Editor" }));
    const side = document.getElementById("pane-editor")!;
    await userEvent.click(within(side).getByRole("tab", { name: "Admin" }));
    const table = await screen.findByRole("table", { name: "Players" });
    expect(table.parentElement?.className).toBe(styles.tableBox);
    expect(table.className).toBe(styles.table);
    const rows = await waitFor(() => {
      const found = within(table).getAllByRole("row").slice(1); // skip header row
      expect(found).toHaveLength(server.accounts.length);
      return found;
    });
    expect(rows.map((r) => r.querySelector("code")?.textContent)).toEqual(server.accounts.map((a) => a.login));
    expect(cells(rows[1])[0]).toBe(`#${ALICE} Alice`);
    // Player chip must be the last child in <th> to match the truncation selector.
    expect(rows[1].querySelector("th")?.lastElementChild?.getAttribute("title")).toBe(`Alice (#${ALICE})`);
    const controls = within(rows[1]).getByRole("cell", { name: "Account of alice" }).firstElementChild as HTMLElement;
    expect(controls.className).toBe(styles.accountLine);
    expect(within(controls).getByRole("checkbox", { name: "Disabled" })).toBeDefined();
    expect(within(controls).getAllByRole("button").map((b) => b.textContent)).toEqual(["Boot", "Delete"]);
  });
});

describe("AdminPane, new players", () => {
  /** Create a fertile wizard-owned player prototype and return it alongside the mock poses feature ID. */
  function fish(server: MockServer): { fish: number; poses: number } {
    const made = make(server, { parent: PLAYER, name: "generic fish", where: "nowhere" });
    Object.assign(server.obj(made.id), { fertile: true, owner: MERLIN });
    return { fish: made.id, poses: server.posesId };
  }

  const group = async () =>
    within(await screen.findByRole("form", { name: "Settings" })).getByRole("group", { name: "New players" });
  const puts = (server: MockServer) => sent(server, "PUT", "/api/admin/settings").map((r) => r.body);

  /** Select an object by numeric ID in the ObjectPicker labeled `label`. */
  async function pick(scope: HTMLElement, label: string, id: number) {
    await userEvent.type(within(scope).getByLabelText(label), `#${id}{Enter}`);
  }

  it("shows what new players are made from and start with, and says it is for new players only", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { fish: made, poses } = fish(server);
    renderPane();
    let section = await group();
    // Fresh world defaults: generic player prototype and no starter features.
    expect(within(section).getByText("The generic player")).toBeDefined();
    expect(within(section).getByText("None.")).toBeDefined();
    expect(section.getAttribute("aria-describedby")).toBeTruthy();
    expect(document.getElementById(section.getAttribute("aria-describedby")!)?.textContent).toBe(NEW_PLAYERS_HINT);
    expect(within(section).getByText(PROTOTYPE_HINT)).toBeDefined();
    expect(within(section).getByText(FEATURES_HINT)).toBeDefined();

    server.newPlayerPrototype = made;
    server.newPlayerFeatures = [poses];
    await userEvent.click(screen.getByRole("button", { name: "Refresh the Admin pane" }));
    section = await group();
    await within(section).findByRole("button", { name: `#${made} generic fish` });
    const list = within(section).getByRole("list", { name: "Features new players start with" });
    expect(within(list).getByRole("button", { name: `Remove #${poses} social poses from the features new players start with` })).toBeDefined();
    expect(within(section).queryByRole("alert")).toBeNull();
  });

  it("saves what new players are made from and start with, sending only what changed, for players made then", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { fish: made, poses } = fish(server);
    renderPane();
    const section = await group();
    const save = screen.getByRole("button", { name: "Save world settings" });
    await pick(section, "Made from", made);
    await within(section).findByRole("button", { name: `#${made} generic fish` });
    await userEvent.click(within(section).getByRole("button", { name: "Add a feature…" }));
    await pick(section, "Add a feature", poses);
    await within(section).findByRole("list", { name: "Features new players start with" });
    // Duplicate additions show an error without duplicating the feature.
    await pick(section, "Add a feature", poses);
    expect((await within(section).findByRole("alert")).textContent).toBe(`#${poses} is one of them already.`);
    await userEvent.click(within(section).getByRole("button", { name: "Done" }));
    await userEvent.click(save);
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(puts(server)).toEqual([{ new_player_prototype: made, new_player_features: [poses] }]);
    expect([server.newPlayerPrototype, server.newPlayerFeatures]).toEqual([made, [poses]]);
    // New players inherit the updated settings; existing players are unchanged.
    const carol = server.makePlayer("carol", "Carol", MOCK_PASSWORD).player;
    expect(server.obj(carol).parent).toBe(made);
    expect(server.obj(carol).props.features.value).toEqual([{ __obj__: poses }]);
    expect(server.obj(ALICE).parent).toBe(PLAYER);

    // Clearing the prototype and removing the feature restores defaults.
    await userEvent.click(within(section).getByRole("button", { name: "Clear what new players are made from" }));
    expect(within(section).getByText("The generic player")).toBeDefined();
    await userEvent.click(
      within(section).getByRole("button", {
        name: `Remove #${poses} social poses from the features new players start with`,
      }),
    );
    await userEvent.click(save);
    await waitFor(() => expect(puts(server)).toHaveLength(2));
    expect(puts(server).at(-1)).toEqual({ new_player_prototype: null, new_player_features: [] });
    expect([server.newPlayerPrototype, server.newPlayerFeatures]).toEqual([null, []]);
    expect(server.obj(server.makePlayer("dave", "Dave", MOCK_PASSWORD).player).parent).toBe(PLAYER);
  });

  it("says why the server refuses what will not do, and keeps what it had", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderPane();
    const section = await group();
    const save = screen.getByRole("button", { name: "Save world settings" });
    await pick(section, "Made from", ROCK);
    await within(section).findByRole("button", { name: `#${ROCK} a grey rock` });
    await userEvent.click(save);
    expect((await screen.findByRole("alert")).textContent).toBe(
      `Not saved: A grey rock #${ROCK} isn't made from the generic player. Choose a prototype that is.`,
    );
    await userEvent.click(within(section).getByRole("button", { name: "Clear what new players are made from" }));
    await userEvent.click(within(section).getByRole("button", { name: "Add a feature…" }));
    await pick(section, "Add a feature", ROCK);
    await within(section).findByRole("list", { name: "Features new players start with" });
    await userEvent.click(save);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        `Not saved: New players can't use a grey rock #${ROCK}. It isn't fertile, and its owner hasn't made it a feature.`,
      ),
    );
    expect([server.newPlayerPrototype, server.newPlayerFeatures]).toEqual([null, []]);
  });

  it("says why one it has will not do now, and what new players get meanwhile", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const { fish: made } = fish(server);
    server.newPlayerPrototype = made;
    server.newPlayerFeatures = [ROCK]; // simulate a feature whose permissions were later revoked
    server.obj(made).fertile = false;
    renderPane();
    const section = await group();
    expect(await within(section).findByText(`Generic fish #${made} isn't fertile. Make it fertile first. ${PROTOTYPE_MEANWHILE}`)).toBeDefined();
    expect(
      within(section).getByText(
        `New players can't use a grey rock #${ROCK}. It isn't fertile, and its owner hasn't made it a feature. ${FEATURE_MEANWHILE}`,
      ),
    ).toBeDefined();
    expect(server.obj(server.makePlayer("carol", "Carol", MOCK_PASSWORD).player).parent).toBe(PLAYER);
  });

  it("shows an admin who is no wizard what they are, with nothing to change them, which the server refuses", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "admin");
    const { fish: made, poses } = fish(server);
    server.newPlayerPrototype = made;
    server.newPlayerFeatures = [poses];
    renderPane({ viewer: ALICE, wizard: false });
    const section = await group();
    expect(document.getElementById(section.getAttribute("aria-describedby")!)?.textContent).toBe(
      `${NEW_PLAYERS_HINT} ${NEW_PLAYERS_WIZARDS}`,
    );
    await within(section).findByRole("button", { name: `#${made} generic fish` });
    expect(within(section).getByLabelText("Made from")).toHaveProperty("disabled", true);
    expect(within(section).queryByRole("button", { name: /^Clear / })).toBeNull();
    expect(within(section).queryByRole("button", { name: "Add a feature…" })).toBeNull();
    expect(within(section).queryByRole("button", { name: /^Remove / })).toBeNull();
    expect(within(section).getByText("social poses")).toBeDefined();
    // Server also rejects direct PUT attempts from non-wizards.
    const reply = await fetch("/api/admin/settings", { method: "PUT", body: JSON.stringify({ new_player_features: [] }) });
    expect([reply.status, await reply.json()]).toEqual([403, { error: ONLY_WIZARDS_NEW_PLAYERS }]);
    expect(server.newPlayerFeatures).toEqual([poses]);
  });

  it("lays its parts out one under another, as wide as the form, whatever its width", async () => {
    const css = await stylesheet("AdminPane.module.css");
    expect(cssRule(css, ".newPlayers")).toMatchObject({ display: "grid", "min-width": "0" });
    expect(css).not.toMatch(/pointer|hover:\s*hover/); // responsive rules rely on viewport size, not pointer media queries
  });
});
