// Tests for command length limits: preserving over-length input, showing warnings, and blocking Enter.

import { EditorView } from "@codemirror/view";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { ALICE, MOCK_BUILTINS } from "../../mock/server";
import { mockServer, setCode, startIn } from "../../test/helpers";
import { CommandLine, LINE_TOO_LONG, lineLength, lineRefusedText, MAX_LINE, tooLong } from "./CommandLine";

/** Return the active command input (plain `<input>` or CodeMirror content). */
const commandLine = () => screen.getByRole("textbox", { name: "Command" });

/** Return the polite live-region note element above the command form. */
function note(): HTMLElement {
  const field = commandLine();
  const form = field.closest("form")!;
  const element = form.previousElementSibling as HTMLElement;
  expect(element.tagName).toBe("P");
  expect(element.getAttribute("aria-live")).toBe("polite");
  return element;
}

/** Return the space-separated `aria-describedby` IDs on the command input. */
const describedBy = () => (commandLine().getAttribute("aria-describedby") ?? "").split(" ").filter(Boolean);

function renderLine(options: { describedBy?: string } = {}) {
  const onSend = vi.fn((_line: string, _shown: string) => true);
  render(
    <CommandLine
      onSend={onSend}
      inputRef={createRef<HTMLElement>()}
      evaluates
      builtins={MOCK_BUILTINS}
      onPage={() => {}}
      describedBy={options.describedBy}
    />,
  );
  return onSend;
}

describe("CommandLine, a line longer than the server takes", () => {
  it("counts characters as the server does, by code point", () => {
    expect(MAX_LINE).toBe(1000);
    expect(lineLength("abc")).toBe(3);
    expect(lineLength("😀".repeat(3))).toBe(3); // Surrogate pairs count as one code point each.
    expect(tooLong("x".repeat(MAX_LINE))).toBe(false);
    expect(tooLong("x".repeat(MAX_LINE + 1))).toBe(true);
    expect(tooLong("😀".repeat(MAX_LINE))).toBe(false); // 2000 UTF-16 code units, 1000 code points.
    expect(tooLong("😀".repeat(MAX_LINE + 1))).toBe(true);
  });

  it("keeps a line pasted in the plain field whole, says so above it, and does not send it on Enter", async () => {
    const onSend = renderLine();
    const field = commandLine() as HTMLInputElement;
    expect(field.maxLength).toBe(-1); // No browser maxLength truncation.
    expect(note().textContent).toBe("");
    expect(field.hasAttribute("aria-describedby")).toBe(false);

    // Within limit shows no warning; exceeding it shows LINE_TOO_LONG and links aria-describedby.
    await userEvent.click(field);
    await userEvent.paste(`say ${"x".repeat(MAX_LINE - 4)}`);
    expect(field.value).toHaveLength(MAX_LINE);
    expect(note().textContent).toBe("");
    await userEvent.type(field, "y");
    expect(field.value).toHaveLength(MAX_LINE + 1);
    expect(note().textContent).toBe(LINE_TOO_LONG);
    expect(note().hasAttribute("data-refused")).toBe(false);
    expect(describedBy()).toEqual([note().id]);
    await userEvent.paste("z".repeat(1270));
    expect(field.value).toHaveLength(2271); // Full pasted text is retained without truncation.

    // Enter refuses to send, reports the character count, and keeps the draft intact.
    await userEvent.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(note().textContent).toBe(lineRefusedText(2271));
    expect(note().textContent).toBe("Not sent. This line has 2271 characters, and the most is 1000.");
    expect(note().getAttribute("data-refused")).toBe("true");
    expect(field.value).toHaveLength(2271);

    // Editing returns to the standard warning, and shortening below MAX_LINE allows sending.
    await userEvent.type(field, "{Backspace}");
    expect(note().textContent).toBe(LINE_TOO_LONG);
    await userEvent.clear(field);
    await userEvent.type(field, "say hi");
    expect(note().textContent).toBe("");
    expect(field.hasAttribute("aria-describedby")).toBe(false);
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledExactlyOnceWith("say hi", "say hi");
  });

  it("keeps a line pasted in the code editor whole, as one line, and does not send it on Enter", async () => {
    const onSend = renderLine();
    await userEvent.type(commandLine(), ";");
    await screen.findByTestId("eval-line");
    const view = EditorView.findFromDOM(commandLine())!;
    const code = `'${"x".repeat(1100)}'`;
    view.dispatch({
      changes: { from: 1, insert: `${code}\nprint(1)` },
      selection: { anchor: 1 + code.length + 9 },
      userEvent: "input.paste",
    });
    expect(view.state.doc.toString()).toBe(`;${code} print(1)`); // Newlines flatten to spaces without truncating text.
    expect(view.state.doc.lines).toBe(1);
    await waitFor(() => expect(note().textContent).toBe(LINE_TOO_LONG));
    expect(describedBy()).toEqual([note().id]);
    expect(view.contentDOM.getAttribute("aria-describedby")).toBe(note().id);

    await userEvent.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(note().textContent).toBe(lineRefusedText(1 + code.length + 9));
    expect(view.state.doc.length).toBe(1 + code.length + 9);

    setCode(view, ";1 + 2");
    await waitFor(() => expect(note().textContent).toBe(""));
    expect(view.contentDOM.hasAttribute("aria-describedby")).toBe(false);
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledExactlyOnceWith(";1 + 2", ";1 + 2");
  });

  it("is described by what the console gives it too, and the note beside it", async () => {
    renderLine({ describedBy: "gate-hint" });
    expect(describedBy()).toEqual(["gate-hint"]);
    await userEvent.click(commandLine());
    await userEvent.paste("x".repeat(MAX_LINE + 1));
    expect(describedBy()).toEqual(["gate-hint", note().id]);
  });
});

describe("Console, a line longer than the server takes", () => {
  it("sends nothing to the world, saying why just above the command line", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    const sentBefore = server.socket.sent.length;
    await userEvent.click(commandLine());
    await userEvent.paste(`say ${"x".repeat(1500)}`);
    expect(note().textContent).toBe(LINE_TOO_LONG);
    expect(log.contains(note())).toBe(false); // Warning renders in the dock outside the transcript log.
    await userEvent.keyboard("{Enter}");
    expect(note().textContent).toBe(lineRefusedText(1504));
    expect(server.socket.sent).toHaveLength(sentBefore);
    expect(within(log).queryByText(/^› say x/)).toBeNull(); // Refused line is not echoed to the transcript.
  });
});
