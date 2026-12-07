import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MERLIN, MOCK_INVITE, type MockServer } from "../../mock/server";
import { whenLabel } from "../../moot";
import { mockServer, sent, withoutRoutes } from "../../test/helpers";
import { expiryLabel, Invites, usedByLabel, usesLabel } from "./Invites";
import { OpenObject } from "../objects/ObjChip";
import { AdminPane } from "./AdminPane";

function renderInvites() {
  render(
    <OpenObject.Provider value={vi.fn()}>
      <Invites active />
    </OpenObject.Provider>,
  );
}

/** Find the list item for an invite code. */
const item = (code: string) => screen.findByRole("listitem", { name: `Invite ${code}` });

/** Stub navigator.clipboard, which jsdom does not implement. */
function stubClipboard(writeText = vi.fn(async (_text: string) => {})) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  return writeText;
}

afterEach(() => {
  Reflect.deleteProperty(navigator, "clipboard");
});

const DAY = 86_400_000;

describe("Invites", () => {
  it("is in the Admin pane, after the players", async () => {
    mockServer({ loggedIn: "merlin" });
    render(
      <OpenObject.Provider value={vi.fn()}>
        <AdminPane active viewer={MERLIN} wizard />
      </OpenObject.Provider>,
    );
    expect(await screen.findByRole("region", { name: "Invites" })).toBeDefined();
    expect(await item(MOCK_INVITE)).toBeDefined();
  });

  it("lists each invitation: its link, how many more it admits, when it expires, and who made it", async () => {
    mockServer({ loggedIn: "merlin" });
    renderInvites();
    const invite = await item(MOCK_INVITE);
    expect(within(invite).getByText("For the Tuesday group.")).toBeDefined();
    expect(within(invite).getByRole("textbox", { name: `Link of ${MOCK_INVITE}` })).toHaveProperty(
      "value",
      `${location.origin}/?invite=${MOCK_INVITE}`,
    );
    expect(within(invite).getByText("3 uses left")).toBeDefined();
    expect(within(invite).getByText(/^expires /)).toBeDefined();
    expect(within(invite).getByRole("button", { name: `#${MERLIN} Merlin` })).toBeDefined();
    expect(within(invite).getByText("Used by nobody yet")).toBeDefined();
  });

  it("makes a single-use invitation, for so many days, with a note", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderInvites();
    await item(MOCK_INVITE);
    const form = screen.getByRole("form", { name: "New invite" });
    expect(within(form).getByRole("radio", { name: "Single use" })).toHaveProperty("checked", true);
    expect(within(form).getByRole("spinbutton", { name: "Number of uses" })).toHaveProperty("disabled", true);
    const days = within(form).getByLabelText("Days until it expires, empty for never");
    await userEvent.clear(days);
    await userEvent.type(days, "3");
    await userEvent.type(within(form).getByLabelText("Note for whoever follows the link"), "For Bob.");
    await userEvent.click(within(form).getByRole("button", { name: "Make invite" }));

    const made = await item("invite-2");
    expect(within(made).getByText("For Bob.")).toBeDefined();
    expect(within(made).getByText("1 use left")).toBeDefined();
    // Newly created invites appear first, matching server ordering.
    expect(
      within(screen.getByRole("list", { name: "Invites" }))
        .getAllByRole("listitem")
        .map((li) => li.getAttribute("aria-label")),
    ).toEqual(["Invite invite-2", `Invite ${MOCK_INVITE}`]);
    expect(within(form).getByRole("status").textContent).toBe("Made invite-2. Copy its link below.");
    expect(sent(server, "POST", "/api/admin/invites").map((r) => r.body)).toEqual([
      { uses: 1, expires_in_days: 3, note: "For Bob." },
    ]);
    expect(within(form).getByLabelText("Note for whoever follows the link")).toHaveProperty("value", "");
  });

  it("makes one for a number of uses, or unlimited, which never expires when no days are given", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    renderInvites();
    await item(MOCK_INVITE);
    const form = screen.getByRole("form", { name: "New invite" });
    await userEvent.click(within(form).getByRole("radio", { name: "A number of uses" }));
    const count = within(form).getByRole("spinbutton", { name: "Number of uses" });
    await userEvent.clear(count);
    await userEvent.type(count, "0");
    await userEvent.click(within(form).getByRole("button", { name: "Make invite" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(
      "The number of uses is a whole number from 1 to 1000.",
    );
    await userEvent.clear(count);
    await userEvent.type(count, "12");
    await userEvent.click(within(form).getByRole("button", { name: "Make invite" }));
    expect(within(await item("invite-2")).getByText("12 uses left")).toBeDefined();

    await userEvent.click(within(form).getByRole("radio", { name: "Unlimited" }));
    await userEvent.clear(within(form).getByLabelText("Days until it expires, empty for never"));
    await userEvent.click(within(form).getByRole("button", { name: "Make invite" }));
    const unlimited = await item("invite-3");
    expect(within(unlimited).getByText("unlimited")).toBeDefined();
    expect(within(unlimited).getByText("never expires")).toBeDefined();
    expect(sent(server, "POST", "/api/admin/invites").map((r) => r.body)).toEqual([
      { uses: 12, expires_in_days: 7, note: "" },
      { uses: null, expires_in_days: null, note: "" },
    ]);
  });

  it("copies an invitation's link: the server's whole link where it has one", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.publicUrl = "https://moot.example.org/";
    const writeText = stubClipboard();
    renderInvites();
    const invite = await item(MOCK_INVITE);
    await userEvent.click(within(invite).getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(`https://moot.example.org/?invite=${MOCK_INVITE}`);
    expect(within(invite).getByRole("status").textContent).toBe("Copied.");
  });

  it("copies the link on this page's site where the server has no public address", async () => {
    mockServer({ loggedIn: "merlin" });
    const writeText = stubClipboard();
    renderInvites();
    await userEvent.click(within(await item(MOCK_INVITE)).getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(`${location.origin}/?invite=${MOCK_INVITE}`);
  });

  it("selects the link for the keys to copy where there is no clipboard", async () => {
    mockServer({ loggedIn: "merlin" });
    stubClipboard(
      vi.fn(async () => {
        throw new Error("refused");
      }),
    );
    renderInvites();
    const invite = await item(MOCK_INVITE);
    await userEvent.click(within(invite).getByRole("button", { name: "Copy link" }));
    expect((await within(invite).findByRole("alert")).textContent).toBe("Not copied. The link is selected, so press Ctrl+C.");
    expect(document.activeElement).toBe(within(invite).getByRole("textbox", { name: `Link of ${MOCK_INVITE}` }));
  });

  it("revokes an invitation once the admin says so, in the app's dialog and not the browser's", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const native = vi.spyOn(window, "confirm");
    renderInvites();
    const invite = await item(MOCK_INVITE);
    const revoke = within(invite).getByRole("button", { name: `Revoke ${MOCK_INVITE}` });
    await userEvent.click(revoke);
    const dialog = screen.getByRole("alertdialog", { name: `Revoke the invite ${MOCK_INVITE}?` });
    expect(within(dialog).getByText("Its link stops working. No one else can sign up with it.")).toBeDefined();
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(revoke);
    expect(sent(server, "DELETE", "/api/admin/invites/1")).toHaveLength(0);

    await userEvent.click(revoke);
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("There are no invites.")).toBeDefined();
    expect(sent(server, "DELETE", "/api/admin/invites/1")).toHaveLength(1);
    expect(server.invites).toEqual([]);
    expect(native).not.toHaveBeenCalled();
  });

  it("names a few of those who signed up with one, and how many more", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    addInvite(server, { code: "group-chat", uses_left: null, used_by: ["bob", "carol", "dave", "erin", "frank"] });
    addInvite(server, { code: "spent", uses_left: 0, used_by: ["gina"], expires: Date.now() - DAY });
    renderInvites();
    const group = await item("group-chat");
    expect(within(group).getByText("Used by bob, carol, dave and 2 more").title).toBe("bob, carol, dave, erin, frank");
    expect(within(group).getByText("unlimited")).toBeDefined();
    const spent = await item("spent");
    expect(within(spent).getByText("used up")).toBeDefined();
    expect(within(spent).getByText(/^expired /)).toBeDefined();
    expect(within(spent).getByText("Used by gina")).toBeDefined();
  });

  it("is not there where the server has no invitations", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /^\/api\/admin\/invites/);
    render(
      <OpenObject.Provider value={vi.fn()}>
        <AdminPane active viewer={MERLIN} wizard />
      </OpenObject.Provider>,
    );
    await screen.findByRole("table", { name: "Players" });
    await waitFor(() => expect(sent(server, "GET", "/api/admin/invites").length).toBeGreaterThan(0));
    expect(screen.queryByRole("region", { name: "Invites" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("invitation labels", () => {
  it("says how many more an invitation admits, when it expires, and who used it", () => {
    expect([usesLabel(null), usesLabel(0), usesLabel(1), usesLabel(4)]).toEqual([
      "unlimited",
      "used up",
      "1 use left",
      "4 uses left",
    ]);
    const now = Date.UTC(2026, 9, 25);
    expect(expiryLabel(null, now)).toBe("never expires");
    expect(expiryLabel(now / 1000 + 3600, now)).toBe(`expires ${whenLabel(now / 1000 + 3600)}`);
    expect(expiryLabel(now / 1000 - 3600, now)).toBe(`expired ${whenLabel(now / 1000 - 3600)}`);
    expect(usedByLabel([])).toBe("nobody yet");
    expect(usedByLabel(["bob", "carol"])).toBe("bob and carol");
    expect(usedByLabel(["a", "b", "c"])).toBe("a, b and c");
    expect(usedByLabel(["a", "b", "c", "d"])).toBe("a, b, c and 1 more");
  });
});

function addInvite(server: MockServer, invite: Partial<MockServer["invites"][number]> & { code: string }) {
  server.invites.push({
    id: server.invites.length + 10,
    uses_left: 1,
    expires: null,
    note: "",
    created_by: MERLIN,
    used_by: [],
    ...invite,
  });
}
