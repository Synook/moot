import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, ROCK } from "../../mock/server";
import type { Value } from "../../moot";
import { codeView, mockServer, sent, setCode } from "../../test/helpers";
import { jsonProblem, NOT_YOURS_PROP, TextEditor, type TextTarget } from "./TextEditor";

const target = (prop: string, json = false, object = ALICE): TextTarget => ({
  object,
  prop,
  seq: 1,
  ...(json ? { json } : {}),
});

/** Defines a read-write property owned by Alice on `object`. */
function give(server: ReturnType<typeof mockServer>, name: string, value: Value, object = ALICE) {
  server.obj(object).props[name] = { value, owner: ALICE, perms: "rw", defines: true };
}

describe("TextEditor, as JSON", () => {
  it("opens a dict laid out as JSON, refuses to save it until it parses, and saves the value with PUT", async () => {
    const server = mockServer({ loggedIn: "alice" });
    give(server, "scores", { chess: 3, go: [1, 2] });
    const onSaved = vi.fn();
    render(<TextEditor target={target("scores", true)} onSaved={onSaved} />);
    const view = await codeView(`JSON of #${ALICE}.scores`);
    expect(view.state.doc.toString()).toBe('{\n  "chess": 3,\n  "go": [\n    1,\n    2\n  ]\n}');
    expect(view.dom.querySelector(".cm-lineNumbers")).not.toBeNull();
    expect(screen.getByText(/^The value, as JSON, of/)).toBeDefined();

    setCode(view, '{"chess": 3,\n "go": }');
    expect(await screen.findByText(/^Not JSON yet, at line 2:/)).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: /^Save property/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/^Not saved\. It is not JSON yet\./);
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/scores`)).toHaveLength(0);

    setCode(view, '{"chess": 4, "go": []}');
    await waitFor(() => expect(screen.queryByText(/^Not JSON yet/)).toBeNull());
    await userEvent.click(screen.getByRole("button", { name: /^Save property/ }));
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/scores`).map((r) => r.body)).toEqual([
      { value: { chess: 4, go: [] } },
    ]);
    expect(server.obj(ALICE).props.scores.value).toEqual({ chess: 4, go: [] });
    expect(onSaved).toHaveBeenCalledWith(ALICE);
  });

  it("saves a prototype's declarations, and shows why the server will not take them", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const declarations = { colour: { type: "str", description: "What colour it is." } };
    give(server, "declarations", declarations);
    render(<TextEditor target={target("declarations", true)} />);
    const view = await codeView(`JSON of #${ALICE}.declarations`);
    setCode(view, '{"colour": {"type": "colour", "description": "What colour it is."}}');
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Not saved: 'colour' is declared with a type, one of str, text, int, float, bool, list, dict, obj",
    );
    setCode(view, '{"colour": {"type": "str", "description": "What colour it is.", "default": "red"}}');
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/declarations`).map((r) => r.body)).toEqual([
      { value: { colour: { type: "colour", description: "What colour it is." } } },
      { value: { colour: { type: "str", description: "What colour it is.", default: "red" } } },
    ]);
  });

  it("reads a list it may not change, whose Save and Ctrl+Enter say so", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.obj(ROCK).props.ranks = { value: ["page", "squire"], owner: 2, perms: "r", defines: true };
    const { unmount } = render(<TextEditor target={target("ranks", true, ROCK)} />);
    let view = await codeView(`JSON of #${ROCK}.ranks`);
    expect(view.state.doc.toString()).toBe('[\n  "page",\n  "squire"\n]');
    expect(view.state.readOnly).toBe(true);
    expect(screen.getByText("read-only")).toBeDefined();
    // Full read-only text is exposed in an aria-details region for assistive technology.
    const copy = screen.getByRole("region", { name: `JSON of #${ROCK}.ranks in full` });
    expect(copy.textContent).toBe('[\n  "page",\n  "squire"\n]');
    expect(view.contentDOM.getAttribute("aria-details")).toBe(copy.id);
    // Save uses aria-disabled so clicking it still explains why saving is blocked.
    const save = screen.getByRole<HTMLButtonElement>("button", { name: /^Save property/ });
    expect([save.getAttribute("aria-disabled"), save.disabled, save.title]).toEqual(["true", false, NOT_YOURS_PROP]);
    await userEvent.click(save);
    expect((await screen.findByRole("alert")).textContent).toBe("This property isn't yours to change.");
    unmount();

    render(<TextEditor target={target("ranks", true, ROCK)} />);
    view = await codeView(`JSON of #${ROCK}.ranks`);
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.click(view.contentDOM);
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect((await screen.findByRole("alert")).textContent).toBe(NOT_YOURS_PROP);
    expect(sent(server, "PUT", `/api/objects/${ROCK}/props/ranks`)).toEqual([]);
  });

  it("opens a short string as text, and saves it as a string", async () => {
    const server = mockServer({ loggedIn: "alice" });
    give(server, "motto", "Carpe diem.");
    render(<TextEditor target={target("motto")} />);
    const view = await codeView(`Text of #${ALICE}.motto`);
    expect(view.dom.querySelector(".cm-lineNumbers")).toBeNull();
    setCode(view, "Carpe noctem.");
    await userEvent.click(screen.getByRole("button", { name: /^Save property/ }));
    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/motto`).map((r) => r.body)).toEqual([
      { value: "Carpe noctem." },
    ]);
  });

  it("will not open what is not text as text", async () => {
    const server = mockServer({ loggedIn: "alice" });
    give(server, "scores", { chess: 3 });
    render(<TextEditor target={target("scores")} />);
    expect((await screen.findByRole("alert")).textContent).toBe(
      `#${ALICE}.scores is not text. Edit it in Objects.`,
    );
  });
});

describe("jsonProblem", () => {
  it("says where text is not JSON, from the browser's message", () => {
    expect(jsonProblem('{"a": 1}')).toBeNull();
    const problem = jsonProblem('{\n  "a": 1,\n}');
    expect(problem?.line).toBeGreaterThanOrEqual(2);
    expect(problem?.message).toBeTruthy();
    expect(jsonProblem("")).toMatchObject({ line: 1, col: 1 });
  });
});
