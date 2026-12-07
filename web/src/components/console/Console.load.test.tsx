// Tests lazy loading of the editor chunk for syntax-highlighting `;` eval and result lines in the transcript.

import { render, screen, waitFor, within } from "@testing-library/react";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { mockServer, sent } from "../../test/helpers";
import { Console, type Line } from "./Console";

// Defer the editor chunk import until released by the test, tracking load count.
const chunk = vi.hoisted(() => {
  let release = () => {};
  const here = new Promise<void>((resolve) => (release = resolve));
  return { asked: 0, here, release: () => release() };
});
vi.mock("../../editor/editor", async (importOriginal) => {
  chunk.asked += 1;
  await chunk.here;
  return importOriginal();
});

const TEXT: Line = { id: 1, kind: "text", text: "You see a rock here." };
const CODE: Line[] = [
  { id: 2, kind: "eval", text: ";1 + 2" },
  { id: 3, kind: "result", text: "=> 3" },
];

describe("Console, while the editor's chunk loads", () => {
  it("shows code in the transcript plain, asking for the chunk only once a line is code, and then coloured", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const props = { onSend: () => true, onOpenSource: () => {}, inputRef: createRef<HTMLElement>() };
    const { rerender } = render(<Console {...props} lines={[TEXT]} />);
    const log = screen.getByRole("log", { name: "The world" });
    await waitFor(() => expect(sent(server, "GET", "/api/commands")).toHaveLength(1));
    expect(chunk.asked).toBe(0); // Plain transcript lines do not trigger the editor chunk.

    rerender(<Console {...props} lines={[TEXT, ...CODE]} />);
    const echo = within(log).getByText((_, el) => el?.tagName === "P" && el.textContent === "› ;1 + 2");
    const result = within(log).getByText((_, el) => el?.tagName === "PRE" && el.textContent === "=> 3");
    const tokens = () => [echo, result].map((line) => line.querySelectorAll("code span[class]").length);
    expect(tokens()).toEqual([0, 0]); // Plain text while loading; existing lines remain visible.
    expect(within(log).getByText("You see a rock here.")).toBeDefined();
    await waitFor(() => expect(chunk.asked).toBe(1));

    chunk.release();
    await waitFor(() => expect(tokens().every((n) => n > 0)).toBe(true));
    expect(within(echo).getByText("1").className).not.toBe("");
    expect(echo.textContent).toBe("› ;1 + 2");
    expect(result.textContent).toBe("=> 3");
    expect(chunk.asked).toBe(1);
  });
});
