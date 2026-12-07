// Tests for core lock UI: wizard switch in AdminPane, read-only indicators in
// ObjectBrowser and editors, and mock server coreLock enforcement.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CORE_OBJECTS, coreLockedError, FIRST_ROOM, MERLIN, ROOM, ROOT, THING } from "../../mock/server";
import { api, CORE_LOCKED, type Me } from "../../moot";
import { codeView, mockServer, searchAndChoose, sent } from "../../test/helpers";
import { AdminPane, CORE_HINT } from "./AdminPane";
import { OpenObject } from "../objects/ObjChip";
import { ObjectBrowser } from "../objects/ObjectBrowser";
import { NOT_YOURS_PROP, TextEditor } from "../editor/TextEditor";
import { NOT_YOURS, VerbEditor } from "../editor/VerbEditor";

const merlin: Me = { login: "merlin", player: MERLIN, name: "Merlin" };

function renderPane(wizard = true) {
  render(
    <OpenObject.Provider value={vi.fn()}>
      <AdminPane active viewer={MERLIN} wizard={wizard} />
    </OpenObject.Provider>,
  );
}

const view = (name: string) => screen.findByRole("article", { name });

/** Return the value element for a named field in the object facts list. */
const fact = (article: HTMLElement, name: string) => within(article).getByText(name).nextElementSibling as HTMLElement;

describe("the Admin pane's core lock", () => {
  it("gives a wizard a switch that unlocks and locks the core as it is turned, leaving the settings' form as it is", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    renderPane();
    const lock = await screen.findByRole("switch", { name: "Core locked" });
    expect(lock).toHaveProperty("checked", true);
    expect(document.getElementById(lock.getAttribute("aria-describedby")!)?.textContent).toBe(CORE_HINT);
    // Core appears as the final section after Settings.
    const heads = screen.getAllByRole("region").map((s) => within(s).getByRole("heading", { level: 3 }).textContent);
    expect(heads.at(-1)).toBe("Core");
    // Unsaved edits in SettingsForm must survive toggling the core lock.
    const form = screen.getByRole("form", { name: "Settings" });
    const quota = within(form).getByLabelText("Objects a player can own by default");
    await userEvent.clear(quota);
    await userEvent.type(quota, "12");

    await userEvent.click(lock);
    expect(await screen.findByText("The core is unlocked. Lock it again once you are done.")).toBeDefined();
    expect(server.coreLock?.locked).toBe(false);
    expect(lock).toHaveProperty("checked", false);
    expect(quota).toHaveProperty("value", "12");
    await userEvent.click(lock);
    expect(await screen.findByText("The core is locked.")).toBeDefined();
    expect(server.coreLock?.locked).toBe(true);
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { core_locked: false },
      { core_locked: true },
    ]);
  });

  it("says why the core was not unlocked, and shows it as it is", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" && url.pathname === "/api/admin/settings"
        ? [403, { error: "Only a wizard can lock or unlock the core." }]
        : handle(method, url, body),
    );
    renderPane();
    const lock = await screen.findByRole("switch", { name: "Core locked" });
    await userEvent.click(lock);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Not changed: Only a wizard can lock or unlock the core.",
    );
    expect(lock).toHaveProperty("checked", true);
    expect(server.coreLock?.locked).toBe(true);
  });

  it("is not shown to an admin who is no wizard", async () => {
    mockServer({ loggedIn: "merlin", coreLock: true });
    renderPane(false);
    await screen.findByRole("form", { name: "Settings" });
    expect(screen.queryByRole("switch", { name: "Core locked" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Core" })).toBeNull();
  });

  it("is not there where the server has no core lock", async () => {
    mockServer({ loggedIn: "merlin" });
    renderPane();
    await screen.findByRole("form", { name: "Settings" });
    expect(screen.queryByRole("switch", { name: "Core locked" })).toBeNull();
  });
});

describe("an object of the locked core, in the objects pane", () => {
  it("says it is part of the locked core, and offers a wizard nothing that would change it", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    const onOpenVerb = vi.fn();
    render(<ObjectBrowser me={merlin} onOpenVerb={onOpenVerb} />);
    await searchAndChoose("Generic Thing", `Generic Thing #${THING}`);
    const thing = await view(`Generic Thing (#${THING})`);
    expect(within(thing).getByRole("note").textContent).toBe(CORE_LOCKED);
    // Creating a child does not modify the prototype, so it remains enabled.
    expect(within(thing).getByRole("button", { name: "Create from this" })).toBeDefined();
    // All mutating controls (parent, owner, move, flags, recycle, props, verbs) are hidden.
    expect(within(thing).queryByRole("button", { name: "Change the parent of Generic Thing" })).toBeNull();
    expect(within(thing).queryByRole("button", { name: "Give Generic Thing to…" })).toBeNull();
    expect(within(thing).queryByRole("button", { name: "Move Generic Thing" })).toBeNull();
    expect(within(fact(thing, "Flags")).queryByRole("checkbox", { name: "Fertile" })).toBeNull();
    expect(fact(thing, "Flags").textContent).toBe("fertile");
    expect(within(thing).queryByRole("button", { name: "More actions" })).toBeNull();
    expect(within(thing).queryByRole("button", { name: "Add property" })).toBeNull();
    expect(within(thing).queryByRole("button", { name: "Add verb" })).toBeNull();
    expect(within(thing).queryAllByRole("button", { name: /^Edit / })).toEqual([]);
    expect(within(thing).queryAllByRole("button", { name: /^Change the perms of / })).toEqual([]);
    expect(sent(server, "PUT", `/api/objects/${THING}/props/weight`)).toEqual([]);

    // Non-core world objects remain editable.
    await searchAndChoose("The First Room", `The First Room #${FIRST_ROOM}`);
    const room = await view(`The First Room (#${FIRST_ROOM})`);
    expect(within(room).queryByRole("note")).toBeNull();
    expect(within(room).getByRole("button", { name: "Add verb" })).toBeDefined();
    expect(within(fact(room, "Flags")).getByRole("checkbox", { name: "Fertile" })).toBeDefined();
  });

  it("offers anyone else what it did, which is nothing, with no word of the lock", async () => {
    mockServer({ loggedIn: "alice", coreLock: true });
    render(<ObjectBrowser me={{ login: "alice", player: ALICE, name: "Alice" }} onOpenVerb={vi.fn()} />);
    await searchAndChoose("Generic Thing", `Generic Thing #${THING}`);
    const thing = await view(`Generic Thing (#${THING})`);
    expect(within(thing).queryByRole("note")).toBeNull();
    expect(within(thing).getByRole("button", { name: "Create from this" })).toBeDefined();
    expect(within(thing).queryByRole("button", { name: "Add property" })).toBeNull();
  });

  it("is shown as any other once a wizard unlocks the core", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    render(<ObjectBrowser me={merlin} onOpenVerb={vi.fn()} />);
    await searchAndChoose("Generic Thing", `Generic Thing #${THING}`);
    let thing = await view(`Generic Thing (#${THING})`);
    expect(within(thing).getByRole("note")).toBeDefined();
    server.coreLock!.locked = false;
    await userEvent.click(within(thing).getByRole("button", { name: "Refresh Generic Thing" }));
    await waitFor(() => expect(within(thing).queryByRole("note")).toBeNull());
    thing = await view(`Generic Thing (#${THING})`);
    expect(within(fact(thing, "Flags")).getByRole("checkbox", { name: "Fertile" })).toBeDefined();
    expect(within(thing).getByRole("button", { name: "Add property" })).toBeDefined();
  });
});

describe("a verb or a property of the locked core, in the editor", () => {
  it("opens a verb read-only for a wizard, its badge and Save saying why, with no Delete", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    render(<VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} viewer={MERLIN} wizard onDeleted={vi.fn()} />);
    const code = await codeView();
    expect(code.state.readOnly).toBe(true);
    expect(screen.getByText("locked core").getAttribute("title")).toBe(CORE_LOCKED);
    expect(screen.queryByText("read-only")).toBeNull();
    const save = screen.getByRole<HTMLButtonElement>("button", { name: /^Save verb/ });
    expect([save.getAttribute("aria-disabled"), save.title]).toEqual(["true", CORE_LOCKED]);
    await userEvent.click(save);
    expect((await screen.findByText(CORE_LOCKED)).getAttribute("role")).toBe("status");
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
    expect(sent(server, "PUT", `/api/objects/${ROOM}/verbs/look`)).toEqual([]);
  });

  it("opens a property read-only for a wizard, its badge and Save saying why", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    render(<TextEditor target={{ object: ROOT, prop: "description", seq: 1 }} wizard />);
    const code = await codeView(`Text of #${ROOT}.description`);
    expect(code.state.readOnly).toBe(true);
    expect(screen.getByText("locked core").getAttribute("title")).toBe(CORE_LOCKED);
    const save = screen.getByRole<HTMLButtonElement>("button", { name: /^Save property/ });
    expect(save.title).toBe(CORE_LOCKED);
    await userEvent.click(save);
    expect(await screen.findByText(CORE_LOCKED)).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ROOT}/props/description`)).toEqual([]);
  });

  it("tells anyone else, whom it keeps out anyway, that it is not theirs, as ever", async () => {
    mockServer({ loggedIn: "alice", coreLock: true });
    const { unmount } = render(<VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} viewer={ALICE} />);
    await codeView();
    expect(screen.getByText("read-only")).toBeDefined();
    expect(screen.queryByText("locked core")).toBeNull();
    expect(screen.getByRole("button", { name: /^Save verb/ }).title).toBe(NOT_YOURS);
    unmount();
    render(<TextEditor target={{ object: ROOT, prop: "description", seq: 1 }} />);
    await codeView(`Text of #${ROOT}.description`);
    expect(screen.getByText("read-only")).toBeDefined();
    expect(screen.getByRole("button", { name: /^Save property/ }).title).toBe(NOT_YOURS_PROP);
  });
});

describe("the mock's core lock", () => {
  it("says what is locked, and refuses a wizard each change to it, in the server's words", async () => {
    const server = mockServer({ loggedIn: "merlin", coreLock: true });
    expect(CORE_OBJECTS).toContain(THING);
    const thing = await api.object(THING);
    expect(thing.locked).toBe(true);
    expect(thing.props.every((p) => !p.writable && p.locked === true)).toBe(true);
    expect(thing.verbs.filter((v) => v.defined_on === THING || v.defined_on === ROOT).some((v) => v.editable)).toBe(
      false,
    );
    expect((await api.verb(ROOM, "look")).locked).toBe(true);
    expect((await api.object(FIRST_ROOM)).locked).toBe(false);
    const refused = { status: 403, message: coreLockedError(THING) };
    await expect(api.setProp(THING, "weight", 2)).rejects.toMatchObject(refused);
    await expect(api.setFertile(THING, false)).rejects.toMatchObject(refused);
    await expect(api.recycle(THING)).rejects.toMatchObject({ status: 409 }); // rejected for having children first
    await expect(api.move(THING, MERLIN)).rejects.toMatchObject(refused);
    await expect(api.move(ALICE, ROOM)).rejects.toMatchObject({
      status: 403,
      message: coreLockedError(ROOM),
    });
    expect(server.obj(THING).props.weight.value).toBe(1);
    // Creating a child of a locked prototype succeeds.
    expect((await api.create({ parent: THING, name: "a lamp", where: "inventory" })).locked).toBe(false);
  });

  it("is a wizard's alone to unlock, in the settings", async () => {
    const server = mockServer({ loggedIn: "alice", coreLock: true });
    server.grant(ALICE, "programmer", "admin");
    expect((await api.adminSettings()).core_locked).toBe(true);
    await expect(api.setAdminSettings({ core_locked: false })).rejects.toMatchObject({
      status: 403,
      message: "Only a wizard can lock or unlock the core.",
    });
    server.session = server.accounts[0]; // switch to Merlin
    expect((await api.setAdminSettings({ core_locked: false })).core_locked).toBe(false);
    await api.setProp(THING, "weight", 2);
    expect(server.obj(THING).props.weight.value).toBe(2);
    expect("core_locked" in (await api.adminSettings())).toBe(true);
  });

  it("is not there unless asked for, as an older server has none", async () => {
    mockServer({ loggedIn: "merlin" });
    expect("locked" in (await api.object(THING))).toBe(false);
    expect("core_locked" in (await api.adminSettings())).toBe(false);
    await api.setProp(THING, "weight", 2);
  });
});
