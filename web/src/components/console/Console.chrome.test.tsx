// Tests console chrome differences between Play view (borderless column with bottom scroll fade)
// and Build view (divider rule above the footer dock), plus the prompt-free command input.

import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { ALICE } from "../../mock/server";
import { cssRule, mockServer, startIn, stylesheet } from "../../test/helpers";
import type { Mode } from "../workspace/Workspace";

/** Render the app as Alice in `mode` and wait for the initial `look` room card. */
async function inTheRoom(mode: Mode) {
  startIn(mode);
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "look{Enter}");
  await within(log).findByRole("region", { name: "The First Room" });
  return { server, log };
}

/** Return the transcript wrapper that draws the bottom scroll-fade overlay. */
const transcriptOf = (log: HTMLElement) => log.parentElement!;

/** Return the fixed footer dock below the transcript. */
const dockOf = (log: HTMLElement) => transcriptOf(log).nextElementSibling as HTMLElement;

/**
 * Mock scroll metrics (`scrollHeight`, `clientHeight`, `scrollTop`, and scrollbar width) on `log`
 * in jsdom and return a helper that scrolls to a given offset and fires a scroll event.
 */
function layOut(log: HTMLElement, content: number, shown: number, bar = 0) {
  let top = 0;
  Object.defineProperties(log, {
    scrollHeight: { configurable: true, get: () => content },
    clientHeight: { configurable: true, get: () => shown },
    scrollTop: { configurable: true, get: () => top, set: (v: number) => (top = Math.min(v, content - shown)) },
    offsetWidth: { configurable: true, get: () => 800 },
    clientWidth: { configurable: true, get: () => 800 - bar },
  });
  return (to: number) => {
    log.scrollTop = to;
    fireEvent.scroll(log);
  };
}

describe("Console, its chrome", () => {
  it("plays with no rule and no borders, a shadow at the transcript's foot while there is more below", async () => {
    const { log } = await inTheRoom("play");
    expect(transcriptOf(log).hasAttribute("data-fade")).toBe(true);
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(false); // At bottom of transcript.
    const pane = document.getElementById("pane-console")!;
    expect(pane.querySelector("[data-rule]")).toBeNull();
    expect(dockOf(log).contains(screen.getByRole("navigation", { name: "Exits" }))).toBe(true);

    // The fade overlay lives on the outer wrapper rather than inside the scroll container.
    expect([...transcriptOf(log).children]).toEqual([log]);
    expect(log.hasAttribute("data-more")).toBe(false);

    // Verify CSS invariants: pointer-events-free bottom gradient on `.transcript`, offset by `--scrollbar`,
    // without sticky positioning, mask-image, or borders on the Play-view column and dock.
    const css = await stylesheet("Console.module.css");
    expect(cssRule(css, ".transcript")).toMatchObject({ position: "relative", flex: "1", "min-height": "0" });
    expect(cssRule(css, ".transcript[data-fade]")).toEqual({ "--fade": "2.25rem" });
    expect(cssRule(css, ".transcript[data-fade][data-more]::after")).toEqual({
      content: '""',
      position: "absolute",
      right: "var(--scrollbar, 0px)",
      bottom: "0",
      left: "0",
      height: "var(--fade)",
      background: "linear-gradient(to top, var(--bg), transparent)",
      "pointer-events": "none",
    });
    expect(cssRule(css, ".output")).toMatchObject({ flex: "1", "overflow-y": "auto" });
    const bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
    // Verify the exact set of `::after` rules in Console.module.css.
    expect(bare.match(/[^\n{}]*::after[^{]*\{/g)?.map((s) => s.trim())).toEqual([
      ".transcript[data-fade][data-more]::after {",
      ".output [data-via]::after {",
      ".output [data-via]::after {",
      ".marker::after {",
    ]);
    expect(bare).not.toMatch(/position: sticky/);
    expect(bare).not.toMatch(/mask-image/);
    expect(cssRule(css, ".output").padding).toBe("0.75rem var(--gutter)");
    expect(Object.keys(cssRule(css, ".prompt")).filter((p) => p.startsWith("border"))).toEqual([]);
    expect(Object.keys(cssRule(css, ".dock")).filter((p) => p.startsWith("border"))).toEqual([]);
    const workspace = await stylesheet("Workspace.module.css");
    const column = cssRule(workspace, '.workspace[data-mode="play"] .console');
    expect(Object.keys(column).filter((p) => p.startsWith("border"))).toEqual([]);
  });

  it("says there is more below while the reader has scrolled back, by more than a pixel, and not at the end", async () => {
    const { server, log } = await inTheRoom("play");
    const scrollTo = layOut(log, 2000, 500);
    scrollTo(1000); // Scrolled up 500px from the bottom.
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(true);
    scrollTo(1499); // Within 1px of the bottom counts as at the bottom.
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(false);
    scrollTo(1495);
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(true);
    scrollTo(1500);
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(false);
    // Incoming lines do not force auto-scroll while scrolled up.
    scrollTo(200);
    server.socket.emit({ type: "text", text: "Bob waves." });
    await within(log).findByText("Bob waves.");
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(true);
    // Sending a command jumps back to the bottom and clears `data-more`.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "say hi{Enter}");
    await within(log).findByText('You say, "hi"');
    expect(log.scrollTop).toBe(1500);
    expect(transcriptOf(log).hasAttribute("data-more")).toBe(false);
  });

  it("keeps the shadow short of a scrollbar that takes room, and over the whole width where none does", async () => {
    const { log } = await inTheRoom("play");
    const transcript = transcriptOf(log);
    expect(transcript.style.getPropertyValue("--scrollbar")).toBe(""); // Zero-width scrollbar in jsdom.
    const scrollTo = layOut(log, 2000, 500, 15); // Classic 15px desktop scrollbar.
    scrollTo(1000);
    expect(transcript.style.getPropertyValue("--scrollbar")).toBe("15px");
    layOut(log, 2000, 500)(1000); // Overlay scrollbar takes no width.
    expect(transcript.style.getPropertyValue("--scrollbar")).toBe("");
  });

  it("builds with a rule over what does not scroll: over the exits, and over a question above them", async () => {
    const { server, log } = await inTheRoom("build");
    expect(transcriptOf(log).hasAttribute("data-fade")).toBe(false);
    const dock = dockOf(log);
    expect(dock.hasAttribute("data-rule")).toBe(true);
    const row = screen.getByRole("navigation", { name: "Exits" });
    const form = screen.getByRole("textbox", { name: "Command" }).closest("form")!;
    const note = form.previousElementSibling; // Empty live-region length note.
    expect(note?.textContent).toBe("");
    expect([...dock.children]).toEqual([row, note, form]); // Exits bar, length note, command form.
    const css = await stylesheet("Console.module.css");
    expect(cssRule(css, ".dock[data-rule]")["border-top"]).toBe("1px solid var(--rule)");

    // Active question prompts appear inside the dock above the exits bar.
    server.ask("Ready to go on?", ALICE, () => {});
    const question = await screen.findByRole("region", { name: "Question" });
    expect([...dock.children]).toEqual([question, row, note, form]);

    // Switching back to Play view removes the dock rule and restores the bottom fade.
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(dock.hasAttribute("data-rule")).toBe(false);
    expect(transcriptOf(log).hasAttribute("data-fade")).toBe(true);
  });

  it("has no mark before the command line's field, which keeps its name, as code too", async () => {
    await inTheRoom("play");
    const input = screen.getByRole("textbox", { name: "Command" });
    const form = input.closest("form")!;
    expect(form.firstElementChild).toBe(input); // No leading prompt glyph.
    expect(form.querySelector("label")).toBeNull();
    expect(form.textContent).not.toContain("›");
    expect(input.getAttribute("aria-label")).toBe("Command");

    // Same in Build view and in CodeMirror `;` eval mode.
    await userEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(screen.getByRole("textbox", { name: "Command" }).closest("form")!.textContent).not.toContain("›");
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), ";");
    await screen.findByTestId("eval-line");
    const code = screen.getByRole("textbox", { name: "Command" });
    expect(code.tagName).not.toBe("INPUT");
    expect(code.closest("form")!.querySelector("label")).toBeNull();
    expect(code.closest("form")!.textContent).not.toContain("›");
  });
});
