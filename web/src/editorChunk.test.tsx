// Verifies that CodeMirror and `editor/` are only dynamically imported via
// `editorChunk`, and that verb editing and eval input degrade gracefully on load failure.

import { EditorView } from "@codemirror/view";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { CommandLine } from "./components/console/CommandLine";
import { VerbEditor } from "./components/editor/VerbEditor";
import { ROOM } from "./mock/server";
import { mockServer, sources } from "./test/helpers";

// Simulate three failed chunk fetches (e.g. a stale deploy) before succeeding.
const chunk = vi.hoisted(() => ({ asked: 0 }));
vi.mock("./editor/editor", async (importOriginal) => {
  chunk.asked += 1;
  if (chunk.asked <= 3) throw new Error("Failed to fetch dynamically imported module");
  return importOriginal();
});

/**
 * Extracts runtime static import/re-export specifiers from `source`, excluding
 * type-only imports/exports and dynamic `import()`.
 */
function staticImports(source: string): string[] {
  return [
    ...source.matchAll(/^\s*(?:import|export)\s+(?!type\s)[^;]*?\sfrom\s*["']([^"']+)["']/gm),
    ...source.matchAll(/^\s*import\s*["']([^"']+)["']/gm),
  ].map((m) => m[1]);
}

/** Returns whether `specifier` imported from `file` targets CodeMirror or `editor/`. */
function editors(file: string, specifier: string): boolean {
  if (/^(@codemirror|@lezer)\/|^style-mod(\/|$)/.test(specifier)) return true;
  if (!specifier.startsWith(".")) return false;
  const path = file.split("/").slice(0, -1);
  for (const part of specifier.split("/")) {
    if (part === "..") path.pop();
    else if (part !== ".") path.push(part);
  }
  return path[0] === "editor";
}

describe("the editor's chunk", () => {
  it("is imported statically by no module of the app's outside editor/, except for its types", async () => {
    const all = await sources();
    // Test files and test helpers may import editor internals directly; app modules may not.
    const app = Object.keys(all).filter(
      (f) => !f.startsWith("editor/") && !f.startsWith("test/") && !/\.test\./.test(f),
    );
    expect(app).toEqual(expect.arrayContaining(["main.tsx", "components/console/CommandLine.tsx", "editorChunk.tsx"]));
    const found = app.flatMap((file) =>
      staticImports(all[file]).flatMap((s) => (editors(file, s) ? [`${file}: ${s}`] : [])),
    );
    expect(found).toEqual([]);

    // Sanity-check that runtime static imports are detected while type-only and dynamic imports are ignored.
    const sample = [
      'import { EvalLine } from "../../editor/EvalLine";',
      'import type { CodeEditorHandle } from "../../editor/CodeEditor";',
      "import {\n  CodeEditor,\n  type CodeEditorProps,\n} from '../../editor/CodeEditor';",
      'export { tags } from "@lezer/highlight";',
      'export type { Text } from "@codemirror/state";',
      'import "style-mod";',
      'const later = () => import("../../editor/editor");',
      'import { api } from "../../moot";',
    ].join("\n");
    expect(staticImports(sample).filter((s) => editors("components/console/Console.tsx", s))).toEqual([
      "../../editor/EvalLine",
      "../../editor/CodeEditor",
      "@lezer/highlight",
      "style-mod",
    ]);
    expect(editors("main.tsx", "./editor/highlight")).toBe(true);
    expect(editors("components/console/Console.tsx", "../../editorChunk")).toBe(false);
    expect(staticImports(all["editor/CodeEditor.tsx"])).toContain("@codemirror/view");
  });

  it("did not load: the verb editor says so, and the command line stays plain, and asks again as it is focused", async () => {
    mockServer({ loggedIn: "merlin" });
    const onSend = vi.fn((_line: string, _shown: string) => true);
    render(
      <>
        <VerbEditor target={{ object: ROOM, verb: "look", seq: 1 }} />
        <CommandLine onSend={onSend} inputRef={createRef()} evaluates builtins={[]} onPage={() => {}} />
      </>,
    );
    // VerbEditor displays the load-failure alert while keeping its save button intact.
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The editor did not load. Reload the page to try again.",
    );
    expect(screen.getByRole("button", { name: /^Save verb/ })).toBeDefined();
    expect(chunk.asked).toBe(1);

    // Typing a `;` line retries loading the chunk; while unavailable, the plain input still submits.
    const field = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
    await userEvent.type(field, ";1 + 2");
    await waitFor(() => expect(chunk.asked).toBe(2));
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenLastCalledWith(";1 + 2", ";1 + 2");
    expect(field.isConnected).toBe(true);

    // Refocusing with `;` input retries again; once loaded, EvalLine replaces the plain input.
    await userEvent.type(field, ";x");
    await waitFor(() => expect(chunk.asked).toBe(3));
    expect(field.isConnected).toBe(true);
    await userEvent.tab();
    expect(document.activeElement).not.toBe(field);
    await userEvent.click(field);
    await screen.findByTestId("eval-line");
    expect(chunk.asked).toBe(4);
    const view = EditorView.findFromDOM(screen.getByRole("textbox", { name: "Command" }))!;
    expect(view.state.doc.toString()).toBe(";x");
    await waitFor(() => expect(view.hasFocus).toBe(true));
  });
});
