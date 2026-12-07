// Test helpers for component and stylesheet tests (mock server, DOM queries,
// CodeMirror views, and static CSS/source inspection).

import { EditorView } from "@codemirror/view";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { MODE_KEY, type Mode } from "../components/workspace/Workspace";
import { MockServer, notFound } from "../mock/server";
import type { NewObject, ObjectInfo } from "../moot";

/** Creates a `MockServer` and stubs global `fetch` and `WebSocket` with it. */
export function mockServer(options?: ConstructorParameters<typeof MockServer>[0]): MockServer {
  const server = new MockServer(options);
  vi.stubGlobal("fetch", server.fetch);
  vi.stubGlobal("WebSocket", server.WebSocket);
  return server;
}

/** Makes `server` return a non-JSON 404 for paths matching `missing` (optionally limited to `method`). */
export function withoutRoutes(server: MockServer, missing: RegExp, method?: string): void {
  const handle = server.handle.bind(server);
  vi.spyOn(server, "handle").mockImplementation((asked, url, body) =>
    missing.test(url.pathname) && (method === undefined || asked === method) ? notFound() : handle(asked, url, body),
  );
}

/**
 * Clicks `el` and returns whether app handlers called `preventDefault()`.
 * Prevents default afterwards so jsdom does not attempt unsupported navigation.
 */
export function clickPrevented(el: Element, init?: MouseEventInit): boolean {
  let prevented = false;
  const after = (event: Event) => {
    prevented = event.defaultPrevented;
    event.preventDefault();
  };
  window.addEventListener("click", after);
  try {
    fireEvent.click(el, init);
  } finally {
    window.removeEventListener("click", after);
  }
  return prevented;
}

/** Sets the persisted workspace mode (`"play"` or `"build"`) in `localStorage`. */
export function startIn(mode: Mode): void {
  localStorage.setItem(MODE_KEY, mode);
}

/** Creates an object directly on `server` as the current session's player without logging an HTTP fetch. */
export function make(server: MockServer, object: NewObject): ObjectInfo {
  const [status, info] = server.handle("POST", new URL("http://mock/api/objects"), object);
  if (status !== 201) throw new Error(`could not make ${object.name}: ${JSON.stringify(info)}`);
  return info as ObjectInfo;
}

/** Sets `location` to `path` via `history.replaceState`. */
export function openAt(path: string): void {
  history.replaceState(null, "", path);
}

/** Returns the login page's sign-up form, expanding it first if collapsed. */
export async function signupForm(): Promise<HTMLElement> {
  const part = await screen.findByRole("region", { name: "New here?" });
  const open = within(part).queryByRole("form", { name: "Sign up" });
  if (open) return open;
  await userEvent.click(within(part).getByRole("button", { name: "Sign up" }));
  return within(part).getByRole("form", { name: "Sign up" });
}

/** Opens and submits the login page's sign-up form. */
export async function signUp(login: string, password: string, again = password): Promise<HTMLElement> {
  const form = await signupForm();
  for (const [label, text] of [
    ["Login", login],
    ["Password", password],
    ["Password again", again],
  ]) {
    const field = within(form).getByLabelText(label);
    await userEvent.clear(field);
    if (text) await userEvent.type(field, text);
  }
  await userEvent.click(within(form).getByRole("button", { name: "Sign up" }));
  return form;
}

/** Logs out via the header account menu. */
export async function logOut(): Promise<void> {
  const header = screen.getAllByRole("banner")[0];
  const menu = within(header).getByRole("button", { expanded: false, name: /\(#\d+\)$/ });
  await userEvent.click(menu);
  await userEvent.click(
    within(screen.getByRole("group", { name: "Account" })).getByRole("button", { name: "Log out" }),
  );
}

/** Matches a verb button or editor tab label like `#3.look`. */
export const verbNamed = (verb: string) => new RegExp(`^#\\d+\\.${verb}$`);

/** Opens an object view's "More actions" menu and returns its Recycle button. */
export async function recycleIn(article: HTMLElement): Promise<HTMLElement> {
  const more = within(article).getByRole("button", { name: "More actions" });
  if (more.getAttribute("aria-expanded") !== "true") await userEvent.click(more);
  return within(within(article).getByRole("group", { name: /^More for / })).getByRole("button", { name: "Recycle" });
}

/** Opens a property or verb row's overflow menu (`More for <name>`) and returns the `action` item, or null. */
export async function rowAction(container: HTMLElement, name: string, action: string): Promise<HTMLElement | null> {
  const more = within(container).queryByRole("button", { name: `More for ${name}` });
  if (!more) return null;
  if (more.getAttribute("aria-expanded") !== "true") await userEvent.click(more);
  const menu = within(container).getByRole("group", { name: `More for ${name}` });
  return within(menu).queryByRole("button", { name: action });
}

/** Expands the "Inherited" properties disclosure inside an object view if collapsed. */
export async function unfoldInherited(article: HTMLElement): Promise<void> {
  const fold = within(article).queryByRole("button", { name: /^Inherited / });
  if (fold && fold.getAttribute("aria-expanded") !== "true") await userEvent.click(fold);
}

/** Finds the Objects pane search combobox. */
export const searchBox = () => screen.findByRole("combobox", { name: "Search objects" });

/** Searches for `text` in the Objects pane and selects `option` from the results listbox. */
export async function searchAndChoose(text: string, option: string | RegExp): Promise<void> {
  await screen.findAllByRole("article");
  const box = await searchBox();
  await userEvent.clear(box);
  await userEvent.type(box, text);
  const found = await screen.findByRole("listbox", { name: "Objects found" });
  await userEvent.click(await within(found).findByRole("option", { name: option }));
}

/** Opens the Objects pane prototype gallery and selects `option`. */
export async function chooseInGallery(option: string | RegExp): Promise<void> {
  await screen.findAllByRole("article");
  await userEvent.click(await searchBox());
  const gallery = await screen.findByRole("listbox", { name: "Prototypes" });
  await userEvent.click(await within(gallery).findByRole("option", { name: option }));
}

/** Returns recorded requests matching `method` and `path` (including query string). */
export function sent(server: MockServer, method: string, path: string) {
  return server.requests.filter((r) => r.method === method && r.path === path);
}

/** Waits for the initial `/api/commands` fetch and its post-location-event debounced refresh to settle. */
export async function commandsAsked(server: MockServer): Promise<void> {
  await waitFor(() => {
    if (sent(server, "GET", "/api/commands").length === 0) throw new Error("the command list is not asked for yet");
  });
  await new Promise((settled) => setTimeout(settled, 250));
}

/** Finds the CodeMirror `EditorView` whose content textbox matches `label`. */
export async function codeView(label: string | RegExp = /^Source of/): Promise<EditorView> {
  const content = await screen.findByRole("textbox", { name: label });
  const view = EditorView.findFromDOM(content as HTMLElement);
  if (!view) throw new Error("no editor view");
  return view;
}

/** Returns the sibling element immediately above the command line form, skipping its empty polite live region. */
export function aboveCommandLine(form: HTMLElement): Element | null {
  const note = form.previousElementSibling;
  if (note?.getAttribute("aria-live") !== "polite" || note.textContent !== "") throw new Error("no quiet note there");
  return note.previousElementSibling;
}

/** Replaces the entire CodeMirror document as a simulated typing transaction. */
export function setCode(view: EditorView, text: string): void {
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text }, userEvent: "input.type" });
}

/** Returns the 1-based line number of the main cursor head in `view`. */
export function cursorLine(view: EditorView): number {
  return view.state.doc.lineAt(view.state.selection.main.head).number;
}

/** Reads a raw CSS module file from disk under `components/` (since Vitest does not load CSS declarations). */
export async function stylesheet(file: string): Promise<string> {
  const fs = "node:fs"; // Dynamic string avoids requiring @types/node in browser tsconfig.
  const { readFileSync, readdirSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
    readdirSync: (path: string, options: { recursive: true }) => string[];
  };
  const here = (import.meta as unknown as { dirname: string }).dirname;
  if (file.startsWith("../") || file.includes("/")) {
    return readFileSync(`${here}/../components/${file}`, "utf8");
  }
  const components = `${here}/../components`;
  const match = readdirSync(components, { recursive: true })
    .map((f) => f.replaceAll("\\", "/"))
    .find((f) => f === file || f.endsWith(`/${file}`));
  if (!match) throw new Error(`stylesheet not found under components/: ${file}`);
  return readFileSync(`${components}/${match}`, "utf8");
}

/** Reads and parses `web/index.html` into a DOM `Document`. */
export async function indexPage(): Promise<Document> {
  const fs = "node:fs";
  const { readFileSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
  };
  const here = (import.meta as unknown as { dirname: string }).dirname;
  return new DOMParser().parseFromString(readFileSync(`${here}/../../index.html`, "utf8"), "text/html");
}

/** Reads all CSS files under `src/components/` and `src/styles/`, keyed by path under `src/`. */
export async function stylesheets(): Promise<Record<string, string>> {
  const fs = "node:fs";
  const { readFileSync, readdirSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
    readdirSync: (path: string, options: { recursive: true }) => string[];
  };
  const src = `${(import.meta as unknown as { dirname: string }).dirname}/..`;
  const found: Record<string, string> = {};
  for (const dir of ["components", "styles"]) {
    for (const file of readdirSync(`${src}/${dir}`, { recursive: true })
      .map((f) => f.replaceAll("\\", "/"))
      .filter((f) => f.endsWith(".css"))
      .sort()) {
      found[`${dir}/${file}`] = readFileSync(`${src}/${dir}/${file}`, "utf8");
    }
  }
  return found;
}

/** Reads all `.ts` and `.tsx` source files under `src/`, keyed by relative path. */
export async function sources(): Promise<Record<string, string>> {
  const fs = "node:fs";
  const { readFileSync, readdirSync } = (await import(/* @vite-ignore */ fs)) as {
    readFileSync: (path: string, encoding: "utf8") => string;
    readdirSync: (path: string, options: { recursive: true }) => string[];
  };
  const src = `${(import.meta as unknown as { dirname: string }).dirname}/..`;
  const found: Record<string, string> = {};
  for (const file of readdirSync(src, { recursive: true }).map((f) => f.replaceAll("\\", "/"))) {
    if (/\.tsx?$/.test(file)) found[file] = readFileSync(`${src}/${file}`, "utf8");
  }
  return found;
}

/** Splits `css` into dedented rules inside `@media <query>` blocks (`inside`) and everything else (`outside`). */
export function cssMedia(css: string, query: string): { inside: string; outside: string } {
  const head = `@media ${query} {`;
  let inside = "";
  let outside = "";
  let from = 0;
  for (let at = css.indexOf(head); at >= 0; at = css.indexOf(head, from)) {
    outside += css.slice(from, at);
    let depth = 0;
    let end = at + head.length - 1;
    for (; end < css.length; end++) {
      if (css[end] === "{") depth++;
      else if (css[end] === "}" && --depth === 0) break;
    }
    inside += css.slice(at + head.length, end).replace(/\n {2}/g, "\n") + "\n";
    from = end + 1;
  }
  return { inside, outside: outside + css.slice(from) };
}

/** Stubs `innerWidth` and `matchMedia` for viewport `width` and pointer precision (`"fine"` or `"coarse"`). */
export function atWidth(width: number, pointer: "fine" | "coarse" = "fine"): void {
  vi.stubGlobal("innerWidth", width);
  vi.stubGlobal("matchMedia", (query: string) => {
    const max = query.match(/max-width:\s*([\d.]+)px/);
    const min = query.match(/min-width:\s*([\d.]+)px/);
    const pointed = query === (pointer === "fine" ? "(hover: hover)" : "(pointer: coarse)");
    const matches = max ? width <= Number(max[1]) : min ? width >= Number(min[1]) : pointed;
    return { matches, media: query, addEventListener: () => {}, removeEventListener: () => {} };
  });
}

/** Parses declarations of the first rule matching exact `selector` in `css`, throwing if absent. */
export function cssRule(css: string, selector: string): Record<string, string> {
  const at = css.indexOf(`\n${selector} {`);
  if (at < 0) throw new Error(`no rule for ${selector}`);
  const body = css.slice(css.indexOf("{", at) + 1, css.indexOf("}", at));
  return Object.fromEntries(
    body
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .split(";")
      .map((d) => d.trim())
      .filter(Boolean)
      .map((d) => [d.slice(0, d.indexOf(":")).trim(), d.slice(d.indexOf(":") + 1).trim()]),
  );
}

/** Parses every non-nested rule block in `css` into normalized selector and property-declaration map pairs. */
export function cssRules(css: string): { selector: string; declarations: Record<string, string> }[] {
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...bare.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, head, body]) => ({
    selector: head
      .split(",")
      .map((s) => s.trim())
      .join(",\n"),
    declarations: cssRule(`\nrule {${body}}`, "rule"),
  }));
}

/** Translates a CSS module `selector` to runtime class names using `classes`, preserving `:global(...)`. */
export function moduleSelector(selector: string, classes: Record<string, string>): string {
  return selector.replace(
    /:global\(((?:[^()]|\([^()]*\))*)\)|\.([A-Za-z_][\w-]*)/g,
    (_, global: string | undefined, name: string | undefined) => global ?? `.${classes[name!]}`,
  );
}
