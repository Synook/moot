// Verifies that Build-mode panes (`components/buildPanes.ts`) stay out of the
// initial `main.tsx` bundle and are dynamically imported only by `buildChunk.ts`.

import { describe, expect, it } from "vitest";
import { sources } from "./test/helpers";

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

/** Resolves a relative import `specifier` from `file` to a key in `all`, or null for external/CSS imports. */
function resolve(all: Record<string, string>, file: string, specifier: string): string | null {
  if (!specifier.startsWith(".")) return null;
  const path = file.split("/").slice(0, -1);
  for (const part of specifier.split("/")) {
    if (part === "..") path.pop();
    else if (part !== ".") path.push(part);
  }
  const named = path.join("/");
  return [named, `${named}.ts`, `${named}.tsx`, `${named}/index.ts`, `${named}/index.tsx`].find((f) => f in all) ?? null;
}

/** Returns all modules transitively reachable via static imports from `from`. */
function reached(all: Record<string, string>, from: string): Set<string> {
  const found = new Set([from]);
  for (const file of found) {
    for (const specifier of staticImports(all[file])) {
      const next = resolve(all, file, specifier);
      if (next) found.add(next);
    }
  }
  return found;
}

describe("the Build view's panes", () => {
  it("are not on the first screen, which keeps the console, the editor and the loader", async () => {
    const all = await sources();
    const first = reached(all, "main.tsx");
    expect([...first]).toEqual(
      expect.arrayContaining([
        "App.tsx",
        "components/workspace/Workspace.tsx",
        "components/console/Console.tsx",
        "components/console/CommandLine.tsx",
        "components/console/Letters.tsx",
        "components/editor/VerbEditor.tsx",
        "components/editor/TextEditor.tsx",
        "buildChunk.ts",
      ]),
    );
    const panes = reached(all, "components/buildPanes.ts");
    const theirs = [...panes].filter((f) => !first.has(f));
    expect(theirs).toEqual(
      expect.arrayContaining([
        "components/buildPanes.ts",
        "components/objects/ObjectBrowser.tsx",
        "components/guide/GuidePane.tsx",
        "components/tasks/TasksPane.tsx",
        "components/objects/CreateForm.tsx",
        "components/objects/ObjectList.tsx",
        "components/objects/DeclarationsEditor.tsx",
      ]),
    );
  });

  it("are imported by buildChunk alone, and by it on demand", async () => {
    const all = await sources();
    const app = Object.keys(all).filter((f) => !f.startsWith("test/") && !/\.test\./.test(f));
    const naming = app.filter((f) => /["']\.{1,2}\/(components\/)?buildPanes["']/.test(all[f]));
    expect(naming).toEqual(["buildChunk.ts"]);
    expect(all["buildChunk.ts"]).toMatch(/import\("\.\/components\/buildPanes"\)/);
    expect(staticImports(all["buildChunk.ts"]).filter((s) => s.includes("buildPanes"))).toEqual([]);
  });
});
