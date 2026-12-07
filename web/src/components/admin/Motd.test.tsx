// Tests for MOTD markdown rendering, console display on connect, and admin settings editing.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { renderMarkdown, webAddress } from "../../markdown";
import { ALICE, MERLIN } from "../../mock/server";
import { cssRule, mockServer, sent, startIn, stylesheet } from "../../test/helpers";
import { OpenObject } from "../objects/ObjChip";
import { AdminPane, MAX_MOTD } from "./AdminPane";

/** Render markdown into a wrapper div and return the element for assertions. */
function drawn(text: string): HTMLElement {
  const { container } = render(<div>{renderMarkdown(text)}</div>);
  return container.firstElementChild as HTMLElement;
}

describe("renderMarkdown", () => {
  it("keeps paragraphs and their line breaks", () => {
    const box = drawn("Welcome to the world.\nMind the rock.\n\n\nThe garden is north.\n");
    expect(Array.from(box.children).map((p) => [p.tagName, p.innerHTML])).toEqual([
      ["P", "Welcome to the world.<br>Mind the rock."],
      ["P", "The garden is north."],
    ]);
    expect(drawn("  \n\n").children).toHaveLength(0);
  });

  it("draws emphasis, strong text and code, and escapes", () => {
    const box = drawn(
      "A *small* and _quiet_ world, **very** __old__, with `look` and \\*stars\\* and snake_case_names.",
    );
    expect(box.innerHTML).toBe(
      "<p>A <em>small</em> and <em>quiet</em> world, <strong>very</strong> <strong>old</strong>, with " +
        "<code>look</code> and *stars* and snake_case_names.</p>",
    );
    expect(drawn("**bold *and leaning***").innerHTML).toBe("<p><strong>bold <em>and leaning</em></strong></p>");
  });

  it("links to the web only, each in a tab of its own, and leaves markup as text", () => {
    const box = drawn(
      "See [the guide](https://example.org/guide) or <http://example.org/>, not [this](javascript:alert(1)) " +
        "nor [that](mailto:me@example.org). <b>Not bold</b> <script>x</script>",
    );
    const links = within(box).getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href"), a.getAttribute("target"), a.getAttribute("rel")]))
      .toEqual([
        ["the guide", "https://example.org/guide", "_blank", "noopener noreferrer"],
        ["http://example.org/", "http://example.org/", "_blank", "noopener noreferrer"],
      ]);
    expect(box.textContent).toContain("not this nor that.");
    expect(box.textContent).toContain("<b>Not bold</b> <script>x</script>");
    expect(box.querySelector("b, script")).toBeNull();
    expect([webAddress("https://x.org"), webAddress("ftp://x.org"), webAddress("nope")]).toEqual([
      "https://x.org/",
      null,
      null,
    ]);
  });
});

describe("Console, the message of the day", () => {
  it("shows it as a block of its own, after who the connection is", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    server.motd = "Welcome, *everyone*.\nThe garden is open.\n\nRead [the guide](https://example.org/guide).";
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    const motd = await within(log).findByRole("region", { name: "Message of the day" });
    expect(motd.previousElementSibling?.textContent).toBe(`Connected as Alice (#${ALICE}).`);
    expect(Array.from(motd.querySelectorAll("p")).map((p) => p.innerHTML)).toEqual([
      "Welcome, <em>everyone</em>.<br>The garden is open.",
      'Read <a href="https://example.org/guide" target="_blank" rel="noopener noreferrer">the guide</a>.',
    ]);
  });

  it("draws its left rule as the room card draws its own, straight, with no frame to bend it", async () => {
    const css = await stylesheet("Console.module.css");
    // Use only border-left (no outer 1px border) so the accent rule meets square corners cleanly.
    const motd = cssRule(css, ".motd");
    expect(Object.keys(motd).filter((p) => p.startsWith("border"))).toEqual(["border-left", "border-radius"]);
    expect(motd).toMatchObject({
      "border-left": "2px solid var(--accent)",
      "border-radius": "0 var(--radius) var(--radius) 0",
    });
    const room = cssRule(css, ".room");
    expect(room["border-radius"]).toBe(motd["border-radius"]);
  });

  it("shows none where there is none", async () => {
    startIn("play");
    mockServer({ loggedIn: "alice" });
    render(<App />);
    const log = await screen.findByRole("log", { name: "The world" });
    await within(log).findByText(`Connected as Alice (#${ALICE}).`);
    expect(within(log).queryByRole("region", { name: "Message of the day" })).toBeNull();
  });
});

describe("AdminPane, the message of the day", () => {
  it("is set in the settings, saved with the rest, and cleared", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(
      <OpenObject.Provider value={vi.fn()}>
        <AdminPane active viewer={MERLIN} wizard />
      </OpenObject.Provider>,
    );
    const form = await screen.findByRole("form", { name: "Settings" });
    const field = within(form).getByLabelText(/^Message of the day/) as HTMLTextAreaElement;
    expect(field.value).toBe("");
    expect(field.maxLength).toBe(MAX_MOTD);
    await userEvent.type(field, "Welcome.{Enter}{Enter}Mind the rock.");
    await userEvent.click(within(form).getByRole("button", { name: "Save world settings" }));
    expect(await within(form).findByText("Saved.")).toBeDefined();
    expect(sent(server, "PUT", "/api/admin/settings").map((r) => r.body)).toEqual([
      { motd: "Welcome.\n\nMind the rock." },
    ]);
    expect(server.motd).toBe("Welcome.\n\nMind the rock.");
    await userEvent.clear(field);
    await userEvent.click(within(form).getByRole("button", { name: "Save world settings" }));
    await waitFor(() => expect(sent(server, "PUT", "/api/admin/settings")).toHaveLength(2));
    expect(sent(server, "PUT", "/api/admin/settings")[1].body).toEqual({ motd: "" });
    await waitFor(() => expect(server.motd).toBe(""));
  });
});
