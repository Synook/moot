// Tests displaying 409 validation errors from object setter verbs (`set_name`, `set_description`,
// `set_message`) across Settings, the property table, the text editor, and CreateForm.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, type MockServer } from "../../mock/server";
import type { Me, ObjId, Prototype } from "../../moot";
import { codeView, make, mockServer, sent, setCode } from "../../test/helpers";
import { CreateForm } from "./CreateForm";
import { ObjectBrowser } from "./ObjectBrowser";
import { TextEditor } from "../editor/TextEditor";

const alice: Me = { login: "alice", player: ALICE, name: "Alice" };
const REFUSAL = "A description here is one line. Make it shorter.";
const MESSAGE_REFUSAL = "A message here names {thing}. Put it in.";
const NAME_REFUSAL = "A parrot's name ends in -y. Choose another.";

/** Installs a setter verb on `id` that always rejects writes with `words`. */
function refuses(server: MockServer, id: ObjId, setter: string, words: string) {
  server.obj(id).verbs[setter] = {
    source: `def ${setter}(*args):\n    fail("${words}")\n`,
    commands: [],
    owner: ALICE,
    perms: "rx",
    history: [],
  };
}

/** Creates Alice's chatterbox Polly and opens her Settings form in `ObjectBrowser`. */
async function showPolly(server: MockServer) {
  const polly = make(server, { parent: CHATTERBOX, name: "Polly", where: "here" });
  render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: `#${polly.id} Polly` }));
  const article = await screen.findByRole("article", { name: `Polly (#${polly.id})` });
  return { polly, form: within(article).getByRole("form", { name: "Settings of Polly" }) };
}

describe("a setter's refusal", () => {
  it("is shown at the field of the Settings form it was for, and nothing is saved", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { polly, form } = await showPolly(server);
    refuses(server, polly.id, "set_description", REFUSAL);
    const field = within(form).getByLabelText("description");
    await userEvent.clear(field);
    await userEvent.type(field, "A parrot, green and loud.");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(REFUSAL);
    expect(within(form).getByRole("status").textContent).toBe("Not saved: description.");
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect(sent(server, "PUT", `/api/objects/${polly.id}/props/description`)).toHaveLength(1);
    expect(server.obj(polly.id).props.description?.value).not.toBe("A parrot, green and loud.");
  });

  it("is shown for a message in the Messages section, which opens to show it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { polly, form } = await showPolly(server);
    refuses(server, polly.id, "set_message", MESSAGE_REFUSAL);
    const section = within(form).getByRole("region", { name: /^Messages/ });
    await userEvent.click(within(section).getByRole("button", { name: /^Messages/ }));
    const take = within(form).getByLabelText("take_msg");
    await userEvent.clear(take);
    await userEvent.type(take, "You lift it.");
    await userEvent.click(within(section).getByRole("button", { name: /^Messages/ })); // Collapse section with pending edit.
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(MESSAGE_REFUSAL);
    expect(within(form).getByRole("status").textContent).toBe("Not saved: take_msg.");
    expect(within(section).getByRole("button", { name: /^Messages/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("is shown where the properties table edits the value in place", async () => {
    const server = mockServer({ loggedIn: "alice" });
    refuses(server, ALICE, "set_description", REFUSAL);
    server.obj(ALICE).props.description = { value: "Short.", owner: ALICE, perms: "rc", defines: false };
    render(<ObjectBrowser me={alice} onOpenVerb={vi.fn()} />);
    await userEvent.click(await screen.findByRole("button", { name: `#${ALICE} Alice` }));
    const article = await screen.findByRole("article", { name: `Alice (#${ALICE})` });
    await userEvent.click(within(article).getByRole("button", { name: /^Inherited \d+ properties$/ }));
    await userEvent.click(within(article).getByRole("button", { name: "Edit description" }));
    const control = screen.getByLabelText("Value of description");
    await userEvent.clear(control);
    await userEvent.type(control, "Tall, with a hat.{Enter}");
    expect((await screen.findByRole("alert")).textContent).toBe(REFUSAL);
    expect(screen.getByLabelText("Value of description")).toBeDefined(); // Editor stays open for retry.
  });

  it("is shown by the editor pane, which keeps the text", async () => {
    const server = mockServer({ loggedIn: "alice" });
    refuses(server, ALICE, "set_description", REFUSAL);
    render(<TextEditor target={{ object: ALICE, prop: "description", seq: 1 }} />);
    const view = await codeView(`Text of #${ALICE}.description`);
    setCode(view, "Tall,\nwith a hat.");
    await userEvent.click(screen.getByRole("button", { name: /^Save property/ }));
    expect((await screen.findByRole("alert")).textContent).toBe(`Not saved: ${REFUSAL}`);
    await waitFor(() => expect(view.state.doc.toString()).toBe("Tall,\nwith a hat."));
  });

  it("is none where the object's setter lets the write be, and the form saves it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { polly, form } = await showPolly(server);
    server.obj(polly.id).verbs.set_description = {
      source: "def set_description(text):\n    inherited(text)\n",
      commands: [],
      owner: ALICE,
      perms: "rx",
      history: [],
    };
    const field = within(form).getByLabelText("description");
    await userEvent.clear(field);
    await userEvent.type(field, "A parrot.");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(server.obj(polly.id).props.description?.value).toBe("A parrot.");
  });

  it("is shown by the create form, which makes nothing", async () => {
    const server = mockServer({ loggedIn: "alice" });
    refuses(server, CHATTERBOX, "set_name", NAME_REFUSAL);
    const [, found] = server.handle("GET", new URL("http://mock/api/gallery"), undefined);
    const prototype = (found as Prototype[]).find((p) => p.id === CHATTERBOX)!;
    const onCreated = vi.fn();
    render(<CreateForm prototype={prototype} onCancel={vi.fn()} onCreated={onCreated} />);
    const form = screen.getByRole("form", { name: `New ${prototype.name}` });
    await userEvent.type(within(form).getByLabelText("Name"), "Polly");
    await userEvent.click(within(form).getByRole("button", { name: "Create" }));
    expect(await within(form).findByText(`Not made: ${NAME_REFUSAL}`)).toBeDefined();
    expect(onCreated).not.toHaveBeenCalled();
    expect(sent(server, "POST", "/api/objects")).toHaveLength(1);
  });
});
