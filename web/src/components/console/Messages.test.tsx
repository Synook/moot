// Tests for grouping `*_msg` properties into a collapsible Messages section in CreateForm and DeclaredForm.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, THING, type MockServer } from "../../mock/server";
import type { Me, Prototype, Value } from "../../moot";
import { make, mockServer, rowAction, searchAndChoose, sent } from "../../test/helpers";
import { CreateForm } from "../objects/CreateForm";
import { isMessage, MESSAGE_NAME_HINT, messagesLabel } from "../objects/Fields";
import { ObjectBrowser } from "../objects/ObjectBrowser";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const MESSAGES = ["take_msg", "otake_msg", "drop_msg", "odrop_msg"];

/** Returns lowercase property field labels currently rendered in `form`, in DOM order. */
const shownFields = (form: HTMLElement) =>
  Array.from(form.querySelectorAll("label[for]"))
    .map((l) => l.textContent)
    .filter((t): t is string => !!t && /^[a-z_]+$/.test(t));

const toggle = (scope: HTMLElement) => within(scope).getByRole("button", { name: /^Messages/ });

function gallery(server: MockServer): Prototype {
  const [, found] = server.handle("GET", new URL("http://mock/api/gallery"), undefined);
  return (found as Prototype[]).find((p) => p.id === CHATTERBOX)!;
}

describe("messages", () => {
  it("are the properties whose names end in _msg, counted", () => {
    expect(["take_msg", "otake_msg", "msg", "message", "take_msgs"].map(isMessage)).toEqual([
      true,
      true,
      false,
      false,
      false,
    ]);
    expect([messagesLabel(1), messagesLabel(8)]).toEqual(["1 message", "8 messages"]);
  });
});

describe("CreateForm, messages", () => {
  it("folds them into a section at the end, with how many there are, which opens on a click", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const onCreated = vi.fn();
    render(<CreateForm prototype={gallery(server)} onCancel={vi.fn()} onCreated={onCreated} />);
    const form = screen.getByRole("form", { name: "New Generic Chatterbox" });
    expect(shownFields(form)).toEqual(["description", "greeting", "replies"]);
    const section = within(form).getByRole("region", { name: "Messages 4 messages" });
    expect(toggle(section).getAttribute("aria-expanded")).toBe("false");
    expect(within(form).queryByLabelText("take_msg")).toBeNull();
    // Rendered after regular declared fields.
    expect(section.compareDocumentPosition(within(form).getByLabelText("replies")) & Node.DOCUMENT_POSITION_PRECEDING)
      .toBeTruthy();

    await userEvent.click(toggle(section));
    expect(toggle(section).getAttribute("aria-expanded")).toBe("true");
    expect(shownFields(form)).toEqual(["description", "greeting", "replies", ...MESSAGES]);
    const take = within(form).getByLabelText("take_msg") as HTMLInputElement;
    expect(take.value).toBe("You take {thing}.");
    // Each message field preserves its description hint.
    const help = document.getElementById(take.getAttribute("aria-describedby")!)!;
    expect(help.textContent).toBe("What someone who picks it up is told.");

    await userEvent.clear(take);
    await userEvent.type(take, "You scoop up {{thing}.");
    await userEvent.click(toggle(section)); // Collapsing preserves edited values.
    expect(within(form).queryByLabelText("take_msg")).toBeNull();
    await userEvent.click(toggle(section));
    expect((within(form).getByLabelText("take_msg") as HTMLInputElement).value).toBe("You scoop up {thing}.");

    await userEvent.type(within(form).getByLabelText("Name"), "Polly");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(sent(server, "POST", "/api/objects")[0].body).toEqual({
      parent: CHATTERBOX,
      name: "Polly",
      where: "inventory",
      props: { take_msg: "You scoop up {thing}." }, // Only modified message fields are submitted.
    });
  });
});

describe("DeclaredForm, messages", () => {
  /** Creates Alice's chatterbox Polly with custom `messages` and opens its settings form in ObjectBrowser. */
  async function showPolly(server: MockServer, messages: Record<string, string> = {}) {
    const polly = make(server, { parent: CHATTERBOX, name: "Polly", where: "here", props: messages });
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${polly.id} Polly` }));
    const article = await screen.findByRole("article", { name: `Polly (#${polly.id})` });
    return { polly, form: within(article).getByRole("form", { name: "Settings of Polly" }) };
  }

  it("folds them, closed while each says what its prototype's does", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { form } = await showPolly(server);
    expect(shownFields(form)).toEqual(["description", "greeting", "replies"]);
    const section = within(form).getByRole("region", { name: "Messages 4 messages" });
    expect(toggle(section).getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(toggle(section));
    expect(shownFields(form)).toEqual(["description", "greeting", "replies", ...MESSAGES]);
  });

  it("opens by itself when one says something other than its default, and saves a change to one", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { polly, form } = await showPolly(server, { drop_msg: "You set {thing} down gently." });
    const section = within(form).getByRole("region", { name: "Messages 4 messages" });
    expect(toggle(section).getAttribute("aria-expanded")).toBe("true");
    expect((within(form).getByLabelText("drop_msg") as HTMLInputElement).value).toBe("You set {thing} down gently.");
    const take = within(form).getByLabelText("take_msg");
    await userEvent.clear(take);
    await userEvent.type(take, "You lift {{thing}.");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    await within(form).findByText("Saved.");
    expect(sent(server, "PUT", `/api/objects/${polly.id}/props/take_msg`).map((r) => r.body)).toEqual([
      { value: "You lift {thing}." },
    ]);
  });

  it("opens to show a message the server would not take", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { form } = await showPolly(server);
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "PUT" && url.pathname.endsWith("/props/otake_msg")
        ? [403, { error: "You can't change that property." }]
        : handle(method, url, body),
    );
    const section = within(form).getByRole("region", { name: "Messages 4 messages" });
    await userEvent.click(toggle(section));
    const otake = within(form).getByLabelText("otake_msg");
    await userEvent.clear(otake);
    await userEvent.type(otake, "{{name} grabs {{thing}.");
    await userEvent.click(toggle(section)); // Collapse section while retaining the unsaved edit.
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect((await within(form).findByRole("status")).textContent).toBe("Not saved: otake_msg.");
    expect(toggle(section).getAttribute("aria-expanded")).toBe("true");
    expect(within(form).getByLabelText("otake_msg").getAttribute("aria-invalid")).toBe("true");
  });
});

describe("A message just added or declared", () => {
  /** Creates Alice's lamp with `colour`, extra declarations, and own properties, then opens it in ObjectBrowser. */
  async function showLamp(server: MockServer, declares: Record<string, Value>, own: Record<string, Value>) {
    const lamp = make(server, { parent: THING, name: "a lamp", where: "inventory" });
    const prop = (value: Value) => ({ value, owner: ALICE, perms: "rc", defines: true });
    const props = server.obj(lamp.id).props;
    props.declarations = prop({ colour: { type: "str", description: "What colour it is." }, ...declares });
    props.colour = prop("red");
    for (const [name, value] of Object.entries(own)) props[name] = prop(value);
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await searchAndChoose("lamp", `a lamp #${lamp.id}`);
    return screen.findByRole("article", { name: `a lamp (#${lamp.id})` });
  }

  const settings = (article: HTMLElement) => within(article).getByRole("form", { name: "Settings of a lamp" });
  /** Returns text contents of all elements referenced by `field`'s `aria-describedby`. */
  const describedBy = (field: HTMLElement) =>
    (field.getAttribute("aria-describedby") ?? "")
      .split(" ")
      .map((id) => document.getElementById(id)?.textContent)
      .filter(Boolean);

  it("says, as its name is typed to add it, that it is a message, and once added opens Messages on it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const article = await showLamp(server, { shine_msg: { type: "str", description: "What it says as it shines." } }, {});
    expect(within(article).queryByRole("region", { name: /^Messages/ })).toBeNull(); // No message properties yet.
    await userEvent.click(within(article).getByRole("button", { name: "Add property" }));
    const form = within(article).getByRole("form", { name: "Add a property" });
    const name = within(form).getByLabelText("Property name");
    await userEvent.type(name, "shine");
    expect(within(form).queryByText(MESSAGE_NAME_HINT)).toBeNull();
    expect(describedBy(name)).toEqual([]);
    await userEvent.type(name, "_msg");
    expect(describedBy(name)).toEqual([MESSAGE_NAME_HINT]);
    await userEvent.type(within(form).getByLabelText("Value"), "{{name} shines.");
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));

    // Once added, the declared message appears under Messages, which expands and focuses the field.
    const section = await within(article).findByRole("region", { name: "Messages 1 message" });
    expect(toggle(section).getAttribute("aria-expanded")).toBe("true");
    const field = within(settings(article)).getByLabelText("shine_msg") as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(field));
    expect(field.value).toBe("{name} shines.");
  });

  it("says so as a declaration is named, and once declared opens Messages on its field", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const article = await showLamp(server, {}, { look_msg: "{name} looks at the lamp." });
    await userEvent.click((await rowAction(article, "look_msg", "Declare look_msg"))!);
    const editor = within(article).getByRole("form", { name: "Declarations of a lamp" });
    expect(describedBy(within(editor).getByLabelText("Name of declaration 2"))).toEqual([MESSAGE_NAME_HINT]);
    const colour = within(editor).getByLabelText("Name of declaration 1");
    expect(describedBy(colour)).toEqual([]);
    await userEvent.type(colour, "_msg");
    expect(describedBy(colour)).toEqual([MESSAGE_NAME_HINT]);
    await userEvent.clear(colour);
    await userEvent.type(colour, "colour");
    await userEvent.click(within(editor).getByRole("button", { name: "Save declarations" }));

    const section = await within(article).findByRole("region", { name: "Messages 1 message" });
    expect(toggle(section).getAttribute("aria-expanded")).toBe("true");
    const field = within(settings(article)).getByLabelText("look_msg");
    await waitFor(() => expect(document.activeElement).toBe(field));
    // Subsequent refreshes respect the user's collapsed state instead of re-expanding.
    await userEvent.click(toggle(section));
    await userEvent.click(within(article).getByRole("button", { name: /^Refresh / }));
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${idOf(article)}`).length).toBeGreaterThan(1));
    expect(toggle(within(settings(article)).getByRole("region", { name: /^Messages/ })).getAttribute("aria-expanded")).toBe(
      "false",
    );
  });
});

/** Parses the numeric object ID from an article's `aria-label` (e.g., "a lamp (#12)"). */
const idOf = (article: HTMLElement) => Number(/#(\d+)\)$/.exec(article.getAttribute("aria-label") ?? "")![1]);
