// Tests for the inline icon set and IconButton accessibility contract.

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { sources } from "../../test/helpers";
import { Icon, IconButton, ICONS } from "./icons";

describe("the icon set", () => {
  it("is a few icons, the ones the client uses", () => {
    expect(ICONS).toEqual([
      ...["back", "refresh", "edit", "open", "close", "more", "chevron", "maximize", "restore"],
      "inbox",
    ]);
  });

  it("draws each on the one grid, with the one stroke, hidden from a screen reader", () => {
    for (const name of ICONS) {
      const { container, unmount } = render(<Icon name={name} />);
      const svg = container.querySelector("svg")!;
      const attributes = ["viewBox", "width", "height", "fill", "stroke", "stroke-width", "stroke-linecap"].map((a) =>
        svg.getAttribute(a),
      );
      expect(attributes, name).toEqual(["0 0 16 16", "16", "16", "none", "currentColor", "1.5", "round"]);
      expect([svg.getAttribute("aria-hidden"), svg.getAttribute("focusable"), svg.dataset.icon]).toEqual([
        "true",
        "false",
        name,
      ]);
      // Verify all path and shape coordinates stay within the 16x16 grid.
      const numbers = [...svg.querySelectorAll("*")].flatMap((el) =>
        [...el.attributes]
          .filter((a) => ["d", "x", "y", "cx", "cy", "width", "height"].includes(a.name))
          .flatMap((a) => (a.value.match(/-?\d*\.?\d+/g) ?? []).map(Number)),
      );
      expect(numbers.length, name).toBeGreaterThan(0);
      expect(numbers.every((n) => n >= -16 && n <= 16), name).toBe(true);
      unmount();
    }
  });

  it("is the one place an icon is drawn: no other module draws one, but the grip's dots", async () => {
    const drawing = Object.entries(await sources())
      .filter(([file, source]) => !/\.test\.tsx?$/.test(file) && source.includes("<svg"))
      .map(([file]) => file)
      .sort();
    expect(drawing).toEqual(["components/common/icons.tsx", "components/workspace/LayoutMenu.tsx"]);
  });
});

describe("IconButton", () => {
  it("is the icon alone, with a name, a tooltip, and a control's size", () => {
    const onClick = vi.fn();
    render(
      <>
        <IconButton icon="edit" label="Edit weight" title="Edit it here" onClick={onClick} />
        <IconButton icon="refresh" label="Refresh a lamp" title="Show it again as it is now" bordered />
      </>,
    );
    const edit = screen.getByRole("button", { name: "Edit weight" });
    expect([edit.title, edit.textContent, edit.getAttribute("type"), edit.className]).toEqual([
      "Edit it here",
      "",
      "button",
      "icon-button",
    ]);
    expect(edit.children).toHaveLength(1);
    edit.click();
    expect(onClick).toHaveBeenCalledOnce();
    // bordered adds the standard button border class.
    expect(screen.getByRole("button", { name: "Refresh a lamp" }).className).toBe("icon-button button");
  });
});
