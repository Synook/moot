// End-to-end smoke suite running the built client in Chromium against a live Moot server on a fresh world.
//
// Coverage:
// - Auth & onboarding: password validation, sign-up/login, invites, consent/terms gate, passkeys (virtual
//   authenticator, passwordless sign-up), OIDC via `tests/helpers/fakeprovider.py`, `@quit`, offline/retry flows.
// - Console & play mode: `look` room cards, exit chip bar, command/thing/player/builtin Tab completion,
//   `;` eval mode (lazy editor chunk), interactive prompts/disambiguation buttons, `via` attribution, rich `Text`
//   object marks/menus/copying, direct messages (`@inbox`/`@read`/compose/reporting), quota updates.
// - Build workspace & editors: Objects browser/gallery/create/move/connect/chparent/history, verb editor
//   (lazy CodeMirror chunk, formatting, tabs, permissions, read-only guards, virtual scrolling), scheduling and
//   Tasks pane, Guide pane & external guide tab (`window.opener` / COOP), Admin pane (players, quotas, core lock,
//   invites, moderation reports, settings).
// - Layout & responsive viewports: 2/3-column layouts, resizing, persistence across reloads, single-connection
//   tab takeover ("Use here"), presence grace resumption, phone/tablet widths, virtual keyboard chrome hiding.
//
// Newer server features are detected dynamically and skipped with a reason when running against an older server.
// Run via `npm run e2e` (builds the client first; requires `uv` and `playwright` with Chromium). Skips unless
// `MOOT_E2E=1` is set.

/* eslint-disable @typescript-eslint/no-explicit-any -- playwright is not installed here, so it has no types */

import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const enabled = process.env.MOOT_E2E === "1";
const web = resolve(import.meta.dirname, "..");
const repo = resolve(web, "..");
const PASSWORD = "a long password";
/** Play-column widths in pixels: Comfortable (50rem) and Wide (66rem) plus 16px side gutters. */
const COMFORTABLE = 50 * 16 + 2 * 16;
const WIDE = 66 * 16 + 2 * 16;

function freePort(): Promise<number> {
  return new Promise((done, fail) => {
    const probe = createServer();
    probe.once("error", fail);
    probe.listen(0, "127.0.0.1", () => {
      const address = probe.address();
      probe.close(() => (typeof address === "object" && address ? done(address.port) : fail(new Error("no port"))));
    });
  });
}

/** OIDC client settings printed by the fake provider launcher (`e2e/provider.py`). */
interface FakeProvider {
  issuer: string;
  client_id: string;
  client_secret: string;
}

/** Starts `e2e/provider.py` on `port` and waits for its discovery endpoint; returns settings or an error string. */
async function startProvider(port: number, spawned: (child: ChildProcess) => void): Promise<FakeProvider | string> {
  const child = spawn("uv", ["run", "python", join(web, "e2e", "provider.py"), "--port", String(port)], {
    cwd: repo,
    detached: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  spawned(child);
  let said = "";
  child.stdout?.on("data", (d) => (said += d));
  child.stderr?.on("data", (d) => (said += d));
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline && child.exitCode === null) {
    const line = said.split("\n").find((l) => l.startsWith("{"));
    if (line) {
      const provider = JSON.parse(line) as FakeProvider;
      try {
        if ((await fetch(`${provider.issuer}/.well-known/openid-configuration`)).ok) return provider;
      } catch {
        // not listening yet
      }
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  return `the fake provider did not start:\n${said}`;
}

async function waitForServer(base: string, output: () => string): Promise<void> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    try {
      if ((await fetch(`${base}/api/me`)).status === 401) return;
    } catch {
      // not listening yet
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`the server did not start:\n${output()}`);
}

/** Polls `test` until it returns true or times out. */
async function until(test: () => Promise<boolean>, what: string, timeout = 10_000): Promise<void> {
  const deadline = Date.now() + timeout;
  while (!(await test())) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`);
    await new Promise((r) => setTimeout(r, 100));
  }
}

/** Records every lazy `assets/editor-*.js` chunk request made by `p`. */
function editorChunks(p: any): string[] {
  const asked: string[] = [];
  p.on("request", (r: any) => /\/assets\/editor-[\w-]+\.js$/.test(r.url()) && asked.push(r.url()));
  return asked;
}

/** Returns true for a non-JSON 404 indicating an unimplemented route on an older server. */
function noSuchRoute(response: any): boolean {
  return response.status() === 404 && !String(response.headers()["content-type"] ?? "").includes("json");
}

describe.skipIf(!enabled)("the client, against a real server", () => {
  let dir = "";
  let server: ChildProcess | undefined;
  let provider: ChildProcess | undefined;
  let noProvider = ""; // reason the fake OIDC provider failed to start, if any
  let output = "";
  let base = "";
  let browser: any;
  let page: any;
  let pageChunks: string[] = []; // editor chunk requests observed on `page`
  let builder: any;
  let builderContext: any;
  let madePolly = 0;
  let pollyMadeFrom = "";
  let walker: any;
  let walkerContext: any;
  let walkerId = 0;
  const problems: string[] = [];

  /** Collects browser console errors and uncaught page errors for the end-of-suite assertion. */
  function watch(p: any): void {
    p.on("console", (m: any) => m.type() === "error" && problems.push(`${m.text()} [${m.location()?.url ?? ""}]`));
    p.on("pageerror", (e: Error) => problems.push(String(e)));
  }

  /** Switches to Build mode if not already active. */
  async function build(p: any): Promise<void> {
    const toggle = p.getByRole("button", { name: "Build", exact: true });
    if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
    await p.locator("#pane-objects").waitFor({ state: "visible" });
  }

  /** Locates the Editor pane tab (matches `Editor` with or without its unsaved dot). */
  const editorTab = (p: any) => p.getByRole("tablist", { name: "Editor pane" }).getByRole("tab", { name: /^Editor/ });

  /**
   * Creates a fresh invited player in an isolated browser context with its own `X-Forwarded-For` IP.
   * Uses `wizardAddress` for the wizard login (pass a distinct IP late in the suite to avoid the 10/min limit).
   */
  async function newPlayer(
    name: string,
    address: string,
    wizardAddress = "198.51.100.40",
  ): Promise<{ context: any; p: any; id: number }> {
    const admin = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": wizardAddress } });
    let code: string;
    try {
      const login = await admin.request.post(`${base}/api/login`, { data: { login: "merlin", password: PASSWORD } });
      expect(login.status(), "the wizard logs in").toBe(200);
      const made = await admin.request.post(`${base}/api/admin/invites`, { data: { uses: 1, note: `For ${name}.` } });
      expect(made.status(), "POST /api/admin/invites").toBe(201);
      code = (await made.json()).code;
    } finally {
      await admin.close();
    }
    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": address } });
    const p = await context.newPage();
    watch(p);
    await p.goto(`${base}/?invite=${encodeURIComponent(code)}`);
    await signUp(p, name);
    const connected = p
      .getByRole("log", { name: "The world" })
      .getByText(new RegExp(`^Connected as ${name} \\(#\\d+\\)\\.$`));
    await connected.waitFor();
    return { context, p, id: Number((await connected.textContent()).match(/#(\d+)/)![1]) };
  }

  /** Completes the sign-up form on `p` for `name` (opening it from New here? if needed). */
  async function signUp(p: any, name: string): Promise<void> {
    await p.getByRole("heading", { level: 2, name: "New here?" }).waitFor();
    const form = p.getByRole("form", { name: "Sign up" });
    if (!(await form.isVisible())) await p.getByRole("button", { name: "Sign up", exact: true }).click();
    await form.getByLabel("Login", { exact: true }).fill(name);
    await form.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await form.getByLabel("Password again", { exact: true }).fill(PASSWORD);
    await form.getByRole("button", { name: "Sign up", exact: true }).click();
  }

  /** Returns `[text, tag]` pairs for any text rects in `el` overlapped by its `.via` tag span. */
  function wordsUnder(el: Element): string[][] {
    const tag = el.querySelector("span");
    if (!tag) return [["no tag", ""]];
    const box = tag.getBoundingClientRect();
    const out: string[][] = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (tag.contains(node) || node.parentElement?.classList.contains("visually-hidden")) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of Array.from(range.getClientRects())) {
        const overlaps = r.right > box.left + 0.5 && r.left < box.right - 0.5 && r.bottom > box.top + 0.5 && r.top < box.bottom - 0.5;
        if (overlaps && r.width > 0) out.push([node.textContent ?? "", tag.textContent ?? ""]);
      }
    }
    return out;
  }

  async function command(p: any, line: string): Promise<void> {
    await p.getByRole("textbox", { name: "Command", exact: true }).focus();
    await p.keyboard.type(line);
    await p.keyboard.press("Enter");
  }

  beforeAll(async () => {
    if (!existsSync(join(web, "dist", "index.html"))) throw new Error("build the client first: npm run build");
    dir = mkdtempSync(join(tmpdir(), "moot-e2e-"));
    const db = join(dir, "world.sqlite");
    const moot = ["run", "python", "-m", "moot"];
    execFileSync("uv", [...moot, "init", "--db", db, "--wizard", "merlin", "--password", PASSWORD], { cwd: repo });
    const port = await freePort();
    base = `http://127.0.0.1:${port}`;
    const fake = await startProvider(await freePort(), (child) => (provider = child));
    const signIn =
      typeof fake === "string"
        ? []
        : [
            ...["--oidc-issuer", fake.issuer, "--oidc-client-id", fake.client_id, "--oidc-name", "Smoke ID"],
            ...["--public-url", base],
          ];
    if (typeof fake === "string") noProvider = fake;
    // Raise the default object quota so test players can build; enable --trust-proxy so distinct
    // X-Forwarded-For headers get independent login/signup rate-limit buckets.
    const serve = [...moot, "serve", "--db", db, "--port", String(port), "--web", web, "--default-quota", "100"];
    server = spawn("uv", [...serve, "--trust-proxy", ...signIn], {
      cwd: repo,
      detached: true, // own process group so SIGTERM stops both uv and the child server
      stdio: ["ignore", "pipe", "pipe"],
      env: typeof fake === "string" ? process.env : { ...process.env, MOOT_OIDC_CLIENT_SECRET: fake.client_secret },
    });
    server.stdout?.on("data", (d) => (output += d));
    server.stderr?.on("data", (d) => (output += d));
    await waitForServer(base, () => output);

    const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE ?? "playwright");
    browser = await chromium.launch();
    page = await browser.newPage();
    watch(page);
    pageChunks = editorChunks(page);
  });

  afterAll(async () => {
    await builderContext?.close();
    await walkerContext?.close();
    await browser?.close();
    if (server?.pid) process.kill(-server.pid, "SIGTERM");
    if (provider?.pid && provider.exitCode === null) process.kill(-provider.pid, "SIGTERM");
    if (dir) rmSync(dir, { recursive: true, force: true });
  });

  it("signs up, and talks to the world", async () => {
    await page.goto(base);
    const how = await (await fetch(`${base}/api/auth`)).json();
    if (typeof how.version === "string") {
      const said = /^\d/.test(how.version) ? `Moot v${how.version}` : `Moot ${how.version}`;
      await page.locator("footer").getByText(said, { exact: true }).waitFor();
    }
    const guides = page.locator("footer").getByRole("link", { name: "Guides", exact: true });
    expect(await guides.getAttribute("href")).toBe("/guide/");
    expect((await fetch(`${base}/guide/`)).status).toBe(200);
    await page.getByRole("region", { name: "Log in" }).getByRole("form", { name: "Log in" }).waitFor();
    const newHere = page.getByRole("region", { name: "New here?" });
    await newHere.getByRole("button", { name: "Sign up", exact: true }).click();
    const form = page.getByRole("form", { name: "Sign up" });
    await form.waitFor();
    expect(await page.getByRole("region", { name: "Log in" }).count()).toBe(0);
    // Password hint appears before typing, reflecting `/api/auth` rules (or the 8-char fallback).
    const least = how.password_rules?.min_length ?? 8;
    const rule = page.locator("#password-rule");
    expect(await rule.textContent()).toMatch(new RegExp(`^At least ${least} characters`));
    const password = form.getByLabel("Password", { exact: true });
    expect(await password.getAttribute("aria-describedby")).toBe("password-rule");
    expect(await password.inputValue()).toBe("");
    await form.getByRole("button", { name: "Sign up", exact: true }).click();
    await form.getByRole("alert").getByText("Enter a login and a password.", { exact: true }).waitFor();
    await form.getByLabel("Login", { exact: true }).fill("Alice");
    await password.fill(PASSWORD);
    await form.getByLabel("Password again", { exact: true }).fill(`${PASSWORD}!`);
    await form.getByRole("button", { name: "Sign up", exact: true }).click();
    await form.getByRole("alert").getByText("The passwords differ", { exact: true }).waitFor();
    await form.getByLabel("Password again", { exact: true }).fill(PASSWORD);
    await form.getByRole("button", { name: "Sign up", exact: true }).click();
    const log = page.getByRole("log", { name: "The world" });
    await log.getByText(/^Connected as Alice \(#\d+\)\.$/).waitFor();
    const command = page.getByRole("textbox", { name: "Command" });
    expect(await command.evaluate((el: Element) => el === document.activeElement)).toBe(true);
    await page.keyboard.type("look");
    await page.keyboard.press("Enter");
    await log.getByText("The First Room", { exact: true }).first().waitFor();
    await log.getByText("› look").waitFor();
    expect(pageChunks).toEqual([]); // login and Play mode must not load the lazy editor chunk
    if ((await log.getByRole("region", { name: "The First Room" }).count()) > 0) {
      const hint = log.getByText("The Build button at the top opens the objects pane and the editor.", { exact: true });
      expect(await hint.count()).toBe(1);
    }
  });

  it("keeps a pasted line too long to send, says so above the command line, and sends nothing", async () => {
    const log = page.getByRole("log", { name: "The world" });
    const field = page.getByRole("textbox", { name: "Command" });
    const note = field.locator("xpath=ancestor::form/preceding-sibling::p[1]");
    expect(await note.getAttribute("aria-live")).toBe("polite");
    expect(await note.textContent()).toBe("");
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin: base });
    const paste = async (text: string) => {
      await page.evaluate((t: string) => navigator.clipboard.writeText(t), text);
      await page.keyboard.press("ControlOrMeta+V");
    };
    await field.focus();
    await paste(`say ${"x".repeat(996)}`); // exact max length: no warning
    expect((await field.inputValue()).length).toBe(1000);
    expect(await note.textContent()).toBe("");
    await paste("y".repeat(1271));
    expect((await field.inputValue()).length).toBe(2271); // pasted text is not truncated
    await note.getByText("This line is too long. The most is 1000 characters.", { exact: true }).waitFor();
    expect(await field.getAttribute("aria-describedby")).toBe(await note.getAttribute("id"));
    const [above, line] = [await note.boundingBox(), await field.boundingBox()];
    expect(above.y + above.height).toBeLessThanOrEqual(line.y);
    expect(line.y - (above.y + above.height)).toBeLessThan(16);
    expect(above.height).toBeGreaterThan(0);
    const before = await log.locator("p").count();
    await page.keyboard.press("Enter");
    await note
      .getByText("Not sent. This line has 2271 characters, and the most is 1000.", { exact: true })
      .waitFor();
    expect(await note.evaluate((el: Element) => getComputedStyle(el).fontWeight)).toBe("600");
    expect((await field.inputValue()).length).toBe(2271);
    await new Promise((r) => setTimeout(r, 500));
    expect(await log.locator("p").count()).toBe(before);
    expect(await log.getByText(/^› say x/).count()).toBe(0);
    await page.keyboard.press("Escape");
    await until(async () => (await note.textContent()) === "", "the note to say nothing");
    expect(await field.getAttribute("aria-describedby")).toBeNull();
  });

  it("plays first: the console alone, in a column, until Build shows the panes, which a reload keeps", async () => {
    const objects = page.locator("#pane-objects");
    const editor = page.locator("#pane-editor");
    const console = page.locator("#pane-console");
    expect([await objects.isVisible(), await console.isVisible(), await editor.isVisible()]).toEqual([
      false,
      true,
      false,
    ]);
    // Play mode centers the console at Comfortable width (50rem + gutters) by default.
    const box = await console.boundingBox();
    const width = page.viewportSize().width;
    expect(width).toBeGreaterThan(COMFORTABLE + 100);
    expect(Math.abs(box.width - COMFORTABLE)).toBeLessThan(2);
    expect(Math.abs(box.x - (width - box.x - box.width))).toBeLessThan(4);
    expect(await page.getByRole("link", { name: "Help" }).getAttribute("href")).toBe("/guide/");
    // Play mode omits borders/dividers and hides the bottom scroll shadow while pinned to the bottom.
    const borders = await console.evaluate((el: Element) => {
      const computed = getComputedStyle(el);
      return [computed.borderLeftWidth, computed.borderRightWidth];
    });
    expect(borders).toEqual(["0px", "0px"]);
    const form = page.getByRole("textbox", { name: "Command" }).locator("xpath=ancestor::form");
    expect(await form.evaluate((el: Element) => getComputedStyle(el.parentElement!).borderTopWidth)).toBe("0px");
    expect(await form.evaluate((el: Element) => getComputedStyle(el).borderTopWidth)).toBe("0px");
    // The scroll shadow is rendered on the outer wrapper so it stays stationary during iOS overscroll.
    const foot = await page.getByRole("log", { name: "The world" }).evaluate((el: Element) => {
      const computed = getComputedStyle(el);
      const transcript = el.parentElement!;
      return {
        mask: computed.getPropertyValue("mask-image") || computed.getPropertyValue("-webkit-mask-image") || "none",
        more: transcript.hasAttribute("data-more"),
        shadow: getComputedStyle(transcript, "::after").content,
        own: getComputedStyle(el, "::after").content,
        padding: computed.paddingBottom === computed.paddingTop,
      };
    });
    expect(foot).toEqual({ mask: "none", more: false, shadow: "none", own: "none", padding: true });
    expect(await form.evaluate((el: Element) => el.textContent)).not.toContain("›");

    const toggle = page.getByRole("button", { name: "Build", exact: true });
    expect(await toggle.getAttribute("aria-pressed")).toBe("false");
    await toggle.click();
    await objects.getByRole("article", { name: /^The First Room \(#\d+\)$/ }).waitFor();
    expect(await editor.isVisible()).toBe(true);
    expect(await toggle.getAttribute("aria-pressed")).toBe("true");
    // Build mode adds a divider above the command line and disables the scroll fade.
    const dock = page.getByRole("textbox", { name: "Command" }).locator("xpath=ancestor::form/..");
    expect(await dock.evaluate((el: Element) => getComputedStyle(el).borderTopWidth)).toBe("1px");
    const unmasked = await page.getByRole("log", { name: "The world" }).evaluate((el: Element) => {
      const computed = getComputedStyle(el);
      return computed.getPropertyValue("mask-image") || computed.getPropertyValue("-webkit-mask-image");
    });
    expect(unmasked).toBe("none");

    await page.reload();
    await page
      .getByRole("log", { name: "The world" })
      .getByText(/^Connected as Alice/)
      .waitFor();
    expect([await objects.isVisible(), await editor.isVisible()]).toEqual([true, true]);
    expect(await page.getByRole("button", { name: "Build", exact: true }).getAttribute("aria-pressed")).toBe("true");

    await page.getByRole("textbox", { name: "Command" }).focus();
    await page.keyboard.press("Control+b");
    await objects.waitFor({ state: "hidden" });
    await page.keyboard.press("Control+b");
    await objects.waitFor({ state: "visible" });
    expect(await page.getByRole("textbox", { name: "Command" }).inputValue()).toBe("");
  });

  it("shows a room as a card, and its ways out as the row above the command line, which go", async (ctx) => {
    const log = page.getByRole("log", { name: "The world" });
    const cards = log.getByRole("region");
    const lines = log.getByText("The First Room", { exact: true });
    const [cardsBefore, linesBefore] = [await cards.count(), await lines.count()];
    await command(page, "look");
    await until(async () => (await cards.count()) > cardsBefore || (await lines.count()) > linesBefore, "the room");
    if ((await cards.count()) === cardsBefore) {
      ctx.skip("the server sends a room as text, not as a card, yet");
    }
    const card = cards.last();
    expect(await card.getAttribute("aria-label")).toBe("The First Room");
    expect(await card.getAttribute("data-live")).toBe("true");
    // Heading opens the room menu; other card buttons are object names, never exits.
    const heading = card.getByRole("heading", { name: "The First Room" });
    expect(await heading.getByRole("button", { name: "The First Room" }).count()).toBe(1);
    expect(await card.locator("button").count()).toBe(0);
    expect(await card.getByText(/^Exits/).count()).toBe(0);
    const row = page.getByRole("navigation", { name: "Exits" });
    if ((await row.count()) === 0) {
      await command(page, "@dig north to The Garden");
      await log.getByText(/^You dig north to The Garden/).waitFor();
      const before = await cards.count();
      await command(page, "look");
      await until(async () => (await cards.count()) > before, "the room again");
    }
    const before = await cards.count();
    const left = cards.nth(before - 1);
    const exit = row.getByRole("button").first();
    const direction = await exit.textContent();
    await exit.click();
    await log.getByText(`› ${direction}`, { exact: true }).waitFor();
    await until(async () => (await cards.count()) > before, "the room the exit leads to");
    const there = cards.nth(before);
    expect(await there.locator("button").count()).toBe(0);
    expect(await there.getAttribute("data-live")).toBe("true");
    expect(await left.getAttribute("aria-label")).toBe("The First Room");
    expect(await left.getAttribute("data-live")).toBe("false");
    const input = page.getByRole("textbox", { name: "Command" });
    expect(await input.evaluate((el: Element) => el === document.activeElement)).toBe(true);
    // Looking at another room by ID renders a non-live card without changing the live room.
    await left.getByRole("heading").getByRole("button").click();
    const head = await page.locator("[data-name-menu] p").first().textContent();
    expect(head).toMatch(/^The First Room room #\d+$/);
    const first = /#(\d+)$/.exec(head ?? "")![1];
    await page.keyboard.press("Escape");
    const afar = await cards.count();
    await command(page, `look #${first}`);
    await until(async () => (await cards.count()) > afar, "the first room, from afar");
    const far = cards.nth(afar);
    expect(await far.getAttribute("aria-label")).toBe("The First Room");
    expect(await far.getAttribute("data-live")).toBe("false");
    expect(await there.getAttribute("data-live")).toBe("true");
  });

  it("opens an object, saves a verb on it, and runs it", async () => {
    const api = await page.request.get(`${base}/api/objects?q=Alice`);
    expect(api.status(), "the server has no object API (GET /api/objects) yet").toBe(200);
    await build(page);

    await page.getByRole("button", { name: "Here" }).click();
    const room = page.locator("#pane-objects").getByRole("article");
    await room
      .getByRole("button", { name: /^#\d+ Alice$/ })
      .first()
      .click(); // click Alice in Contents rather than the `contents` property row
    const alice = page.getByRole("article", { name: /^Alice \(#\d+\)$/ });
    await alice.waitFor();
    await alice.getByRole("button", { name: "Add property" }).click();
    const adding = alice.getByRole("form", { name: "Add a property" });
    expect(await adding.getByLabel("Perms", { exact: true }).inputValue()).toBe("rc");
    await adding.getByText(/^With c, whoever owns an object made from this one/).waitFor();
    await adding.getByRole("button", { name: "Cancel" }).click();
    await alice.getByRole("button", { name: "Add verb" }).click();
    await page.getByLabel("Verb name").fill("wave");
    await page.getByLabel("Verb name").press("Enter");

    const source = page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ });
    await source.waitFor();
    expect(pageChunks).toHaveLength(1); // lazy editor chunk loads once when the verb editor opens
    // Verify CodeMirror styles apply under the gateway's Content-Security-Policy.
    expect(await page.locator(".cm-gutters").evaluate((el: Element) => getComputedStyle(el).display)).toBe("flex");
    await page.getByLabel(/^Commands of #\d+\.\w+ \(one pattern/).fill("wave");
    await source.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.insertText('def wave():\n    player.tell("You wave, in a verb of your own.")\n');
    await page.keyboard.press("Control+Enter");
    await page.getByText(/^Saved/).waitFor();
    await alice.getByRole("button", { name: /^#\d+\.wave$/ }).waitFor();

    await page.keyboard.press("Escape");
    await page.keyboard.type("wave");
    await page.keyboard.press("Enter");
    const log = page.getByRole("log", { name: "The world" });
    await log.getByText("You wave, in a verb of your own.").waitFor();
  });

  it("schedules a verb from the editor, and removes the schedule", async (ctx) => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    const probe = await page.request.get(`${base}/api/objects/${me.player}/verbs/wave/schedule`);
    if (noSuchRoute(probe)) ctx.skip("the server has no schedules (GET /api/objects/{id}/verbs/{name}/schedule) yet");

    await build(page);
    await editorTab(page).click();
    await page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ }).waitFor();
    const schedule = page.getByRole("region", { name: "Schedule" });
    await schedule.getByRole("button", { name: "Schedule…" }).click();
    await schedule.getByRole("spinbutton", { name: "Seconds between runs" }).fill("3600");
    await schedule.getByRole("button", { name: "Save schedule" }).click();
    await schedule.getByText(/every 1 h/).waitFor();
    const saved = await (await page.request.get(`${base}/api/objects/${me.player}/verbs/wave/schedule`)).json();
    expect(saved.every).toBe(3600);

    page.once("dialog", (dialog: any) => dialog.accept());
    await schedule.getByRole("button", { name: "Remove" }).click();
    await schedule.getByText("Not scheduled.").waitFor();
  });

  it("schedules a verb a thing of hers inherits on that thing, opened from its view", async (ctx) => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    const probe = await page.request.get(`${base}/api/objects/${me.player}/verbs/wave/schedule`);
    if (noSuchRoute(probe)) ctx.skip("the server has no schedules (GET /api/objects/{id}/verbs/{name}/schedule) yet");

    await build(page);
    await command(page, "@create a tin whistle");
    const log = page.getByRole("log", { name: "The world" });
    const made = await log.getByText(/^You create a tin whistle \(#\d+\)\.$/).textContent();
    const whistle = Number(made.match(/#(\d+)/)![1]);
    const objects = page.locator("#pane-objects");
    await objects.getByRole("combobox", { name: "Search objects" }).fill(`#${whistle}`);
    await objects.getByRole("option", { name: `a tin whistle #${whistle}` }).click();
    const view = objects.getByRole("article", { name: `a tin whistle (#${whistle})` });
    const take = view.getByRole("button", { name: /^#\d+\.take$/ });
    const label = (await take.getAttribute("title")).slice("Open ".length);
    const asked: string[] = [];
    const onRequest = (r: any) => /\/schedule$/.test(r.url()) && asked.push(new URL(r.url()).pathname);
    page.on("request", onRequest);
    await take.click();
    const panel = page.locator("#panel-verb");
    await panel.getByRole("textbox", { name: `Source of ${label}` }).waitFor();
    const schedule = panel.getByRole("region", { name: `Schedule on #${whistle}` });
    await schedule.getByRole("button", { name: "Schedule…" }).click();
    await schedule.getByRole("spinbutton", { name: "Seconds between runs" }).fill("3600");
    await schedule.getByRole("button", { name: "Save schedule" }).click();
    await schedule.getByText(/every 1 h/).waitFor();
    const route = `/api/objects/${whistle}/verbs/take/schedule`;
    expect((await (await page.request.get(`${base}${route}`)).json()).every).toBe(3600);
    // Tasks pane links to the inherited verb schedule should reuse the open tab.
    await page.getByRole("tab", { name: "Tasks" }).click();
    const listed = page.locator("#panel-tasks").getByRole("listitem").filter({ hasText: `#${whistle}.take` });
    await listed.getByRole("button", { name: `#${whistle}.take`, exact: true }).click();
    await panel.getByRole("textbox", { name: `Source of ${label}` }).waitFor();
    await schedule.getByText(/every 1 h/).waitFor();
    const tabs = page.getByRole("tablist", { name: "Open in the editor" });
    expect(await tabs.getByRole("tab", { name: label, exact: true }).count()).toBe(1);
    expect(await tabs.getByRole("tab", { name: `#${whistle}.take`, exact: true }).count()).toBe(0);
    page.once("dialog", (dialog: any) => dialog.accept());
    await schedule.getByRole("button", { name: "Remove" }).click();
    await schedule.getByText("Not scheduled.").waitFor();
    page.off("request", onRequest);
    expect(new Set(asked)).toEqual(new Set([route]));
    await panel.getByRole("button", { name: "Close" }).click();
    // Navigate away from the whistle before recycling so the Objects pane does not refetch a deleted object.
    await page.getByRole("button", { name: "Here" }).click();
    await view.waitFor({ state: "hidden" });
    await command(page, "@recycle tin whistle");
    await page.getByRole("region", { name: "Question" }).waitFor();
    await command(page, "yes");
    await log.getByText(`You recycle a tin whistle (#${whistle}).`).waitFor();
  });

  it("changes a verb's perms in the verb editor", async () => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    const path = `${base}/api/objects/${me.player}/verbs/wave`;
    const before = await (await page.request.get(path)).json();
    expect(before.perms).toBe("rx");

    await build(page);
    await editorTab(page).click();
    await page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ }).waitFor();
    const label = `#${me.player}.wave`;
    const perms = page.getByRole("button", { name: `Change perms of ${label}`, exact: true });
    expect(await perms.textContent()).toBe("rx");
    await perms.click();
    const editor = page.getByRole("group", { name: `Perms of ${label}` });
    await editor.getByRole("checkbox", { name: /^r / }).uncheck();
    await editor.getByRole("button", { name: "Save perms" }).click();
    await editor.waitFor({ state: "detached" });
    expect(await perms.textContent()).toBe("x");
    const after = await (await page.request.get(path)).json();
    expect(after.perms).toBe("x");
    expect(after.history).toHaveLength(before.history.length);
    expect(after.source).toBe(before.source);
  });

  it("maximizes the editor, and restores the panes as they were", async () => {
    await build(page);
    await editorTab(page).click();
    await page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ }).waitFor();
    const [objects, console, editor] = ["#pane-objects", "#pane-console", "#pane-editor"].map((s) => page.locator(s));
    const before = (await editor.boundingBox()).width;
    const panel = page.locator("#panel-verb");
    await panel.getByRole("button", { name: "Maximize" }).click();
    await objects.waitFor({ state: "hidden" });
    expect(await console.isVisible()).toBe(false);
    const width = page.viewportSize().width;
    const box = await editor.boundingBox();
    expect(Math.abs(box.width - width)).toBeLessThan(2);
    expect(box.y).toBeGreaterThan(0);
    expect(await page.getByRole("button", { name: "Build", exact: true }).isVisible()).toBe(true);
    await panel.getByRole("button", { name: "Restore" }).click();
    await objects.waitFor({ state: "visible" });
    expect(await console.isVisible()).toBe(true);
    expect(Math.abs((await editor.boundingBox()).width - before)).toBeLessThan(2);

    await panel.getByRole("button", { name: "Maximize" }).click();
    await objects.waitFor({ state: "hidden" });
    await page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ }).click();
    await page.keyboard.press("Escape");
    await objects.waitFor({ state: "visible" });
    const focused = await page.evaluate(() => document.activeElement?.closest(".cm-editor") !== null);
    expect(focused).toBe(true);
    expect(await page.evaluate(() => localStorage.getItem("moot.layout") ?? "")).not.toMatch(/maxim/);
  });

  it("formats a verb with Format and with Shift+Alt+F, and one undo puts it back each time", async (ctx) => {
    const probe = await page.request.post(`${base}/api/format`, { data: { source: "x=1\n" } });
    if (noSuchRoute(probe)) ctx.skip("the server can't format code (POST /api/format) yet");
    expect(await probe.json()).toEqual({ source: "x = 1\n" });

    await build(page);
    await editorTab(page).click();
    const source = page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ });
    await source.waitFor();
    const panel = page.locator("#panel-verb");
    const scroller = panel.locator(".cm-scroller");
    const code = async () => (await panel.locator(".cm-line").allTextContents()).join("\n");
    const saved = await code();
    const steps = Array.from({ length: 40 }, (_, i) => `step_${i} = ( ${i} )`);
    const messy = ["def wave( ):", ...steps.map((s) => `  ${s}`), '  player.tell( "You wave." )', ""].join("\n");
    const tidy = ["def wave():", ...steps.map((s) => `    ${s.replace("( ", "").replace(" )", "")}`)];
    const formatted = [...tidy, '    player.tell("You wave.")', ""].join("\n");
    await source.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.insertText(messy);
    await until(async () => (await code()) === messy, "the badly written code");

    await scroller.evaluate((el: Element) => (el.scrollTop = 300));
    await page.waitForTimeout(100); // wait for CodeMirror to render the scrolled viewport
    const before = await scroller.evaluate((el: Element) => el.scrollTop);
    expect(before).toBeGreaterThan(200);
    await panel.getByRole("button", { name: /^Format #\d+\.wave$/ }).click();
    await panel.getByText("Formatted. Save to keep it.").waitFor();
    await page.waitForTimeout(100); // wait for CodeMirror layout measurement
    const after = await scroller.evaluate((el: Element) => el.scrollTop);
    expect(Math.abs(after - before), `scrolled from ${before} to ${after}`).toBeLessThan(30);
    await until(async () => (await code()) === formatted, "the code formatted");
    await panel.getByTitle("Not saved").waitFor();
    await source.click();
    await page.keyboard.press("ControlOrMeta+z");
    await until(async () => (await code()) === messy, "the code back as it was, after one undo");

    await scroller.evaluate((el: Element) => (el.scrollTop = 300));
    await page.waitForTimeout(100);
    const scrolled = await scroller.evaluate((el: Element) => el.scrollTop);
    await page.keyboard.press("Shift+Alt+F");
    await until(async () => (await code()) === formatted, "the code formatted by Shift+Alt+F");
    await page.waitForTimeout(100);
    const kept = await scroller.evaluate((el: Element) => el.scrollTop);
    expect(Math.abs(kept - scrolled), `scrolled from ${scrolled} to ${kept}`).toBeLessThan(30);
    await page.keyboard.press("ControlOrMeta+z");
    await until(async () => (await code()) === messy, "the code back as it was, after one undo again");

    // Restore the saved source so subsequent tests start with a clean editor.
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.insertText(saved);
    await until(async () => (await panel.getByTitle("Not saved").count()) === 0, "her code as she saved it");
  });

  it("closes the verb in the editor, and the pane stays, saying nothing is open", async () => {
    await build(page);
    await editorTab(page).click();
    await page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ }).waitFor();
    const panel = page.locator("#panel-verb");
    await panel.getByRole("button", { name: "Close" }).click();
    await panel.getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
    expect(await page.getByRole("textbox", { name: /^Source of/ }).count()).toBe(0);
    expect(await page.locator("#pane-editor").isVisible()).toBe(true);
    expect(await editorTab(page).textContent()).toBe("Editor");
    expect(await editorTab(page).getAttribute("aria-selected")).toBe("true");
  });

  it("opens two verbs in tabs of their own, and keeps each one's draft as the other is shown", async () => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    await build(page);
    await page.getByRole("button", { name: "Here" }).click();
    await page
      .locator("#pane-objects")
      .getByRole("article")
      .getByRole("button", { name: /^#\d+ Alice$/ })
      .first()
      .click();
    const alice = page.getByRole("article", { name: /^Alice \(#\d+\)$/ });
    await alice.getByRole("button", { name: /^#\d+\.wave$/ }).click();
    const wave = page.getByRole("textbox", { name: `Source of #${me.player}.wave` });
    await wave.waitFor();
    await alice.getByRole("button", { name: "Add verb" }).click();
    await page.getByLabel("Verb name").fill("bow");
    await page.getByLabel("Verb name").press("Enter");
    const bow = page.getByRole("textbox", { name: `Source of #${me.player}.bow` });
    await bow.waitFor();
    const tabs = page.getByRole("tablist", { name: "Open in the editor" });
    const tab = (name: string) => tabs.getByRole("tab", { name, exact: true });
    await tab(`#${me.player}.bow ●`).waitFor();
    expect(await tabs.getByRole("tab").allTextContents()).toEqual([`#${me.player}.wave`, `#${me.player}.bow ●`]);
    await bow.click();
    await page.keyboard.press("ControlOrMeta+End");
    await page.keyboard.type("# bowing");
    await tab(`#${me.player}.wave`).click();
    await wave.click();
    await page.keyboard.press("ControlOrMeta+End");
    await page.keyboard.type("# waving");
    await tab(`#${me.player}.wave ●`).waitFor();
    expect(await tabs.getByRole("tab").allTextContents()).toEqual([`#${me.player}.wave ●`, `#${me.player}.bow ●`]);
    await tab(`#${me.player}.bow ●`).click();
    expect(await bow.textContent()).toContain("# bowing");
    expect(await bow.textContent()).not.toContain("# waving");
    await tab(`#${me.player}.wave ●`).click();
    expect(await wave.textContent()).toContain("# waving");
    const accept = (dialog: any) => dialog.accept();
    page.on("dialog", accept);
    await tabs.getByRole("button", { name: `Close #${me.player}.wave`, exact: true }).click();
    await tabs.getByRole("button", { name: `Close #${me.player}.bow`, exact: true }).click();
    page.off("dialog", accept);
    await page.locator("#panel-verb").getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
    const saved = await (await page.request.get(`${base}/api/objects/${me.player}/verbs/wave`)).json();
    expect(saved.source).not.toContain("# waving");
    expect((await page.request.get(`${base}/api/objects/${me.player}/verbs/bow`)).status()).toBe(404);
  });

  // Read-only verbs on unowned objects must not query `/schedule` (which would log a 403 console error).
  it("opens a verb that is not hers read-only, with no Schedule section, and asks for no schedule", async () => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    const where = (await (await page.request.get(`${base}/api/objects/${me.player}`)).json()).location;
    await build(page);
    await page.getByRole("button", { name: "Here" }).click();
    const room = page.getByRole("article", { name: `${where.name} (#${where.id})`, exact: true });
    const inherited = room.getByRole("button", { name: /^#\d+\.add_exit$/ });
    const label = (await inherited.getAttribute("title")).slice("Open ".length);
    expect(label).toMatch(/^#\d+\.add_exit$/);
    const generic = Number(label.slice(1, label.indexOf(".")));
    const name = (await (await page.request.get(`${base}/api/objects/${generic}`)).json()).name;
    const objects = page.locator("#pane-objects");
    await objects.getByRole("combobox", { name: "Search objects" }).fill(`#${generic}`);
    await objects.getByRole("option", { name: `${name} #${generic}` }).click();
    const shown = objects.getByRole("article", { name: `${name} (#${generic})`, exact: true });
    const open = shown.getByRole("button", { name: label, exact: true });
    const asked: string[] = [];
    const onRequest = (r: any) => /\/schedule$/.test(r.url()) && asked.push(r.url());
    page.on("request", onRequest);
    await open.click();
    const panel = page.locator("#panel-verb");
    await panel.getByRole("textbox", { name: `Source of ${label}` }).waitFor();
    await panel.getByText("read-only").waitFor();
    await panel.getByRole("button", { name: /^Check #/ }).waitFor();
    expect(await panel.getByRole("region", { name: "Schedule" }).count()).toBe(0);
    page.off("request", onRequest);
    expect(asked).toEqual([]);
    const notHers = panel.getByRole("status").getByText("This verb isn't yours to change.", { exact: true });
    const save = panel.getByRole("button", { name: /^Save verb/, exact: true });
    expect(await save.getAttribute("aria-disabled")).toBe("true");
    await panel.getByRole("textbox", { name: `Source of ${label}` }).click();
    await page.keyboard.press("Control+Enter");
    await notHers.waitFor();
    await panel.getByRole("button", { name: "Close" }).click();
    await panel.getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
    await open.click();
    await save.click({ force: true }); // bypass Playwright's aria-disabled wait to simulate a direct click
    await notHers.waitFor();
    await panel.getByRole("button", { name: "Close" }).click();
    await panel.getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
    await page.getByRole("button", { name: "Here", exact: true }).click(); // return to Alice's room for following tests
    await room.waitFor();
  });

  it("overrides the room's say, copies the generic room's code over it, saves it, and the room says as before", async () => {
    const where = (await (await page.request.get(`${base}/api/me`)).json()).player;
    const here = (await (await page.request.get(`${base}/api/objects/${where}`)).json()).location;
    await build(page);
    await page.getByRole("button", { name: "Here" }).click();
    const room = page.getByRole("article", { name: `${here.name} (#${here.id})`, exact: true });
    await room.getByRole("button", { name: /^More for #\d+\.say on / }).click();
    await room.getByRole("button", { name: /^Override #\d+\.say$/ }).click();
    const panel = page.locator("#panel-verb");
    const source = panel.getByRole("textbox", { name: `Source of #${here.id}.say` });
    await source.waitFor();
    const made = await (await page.request.get(`${base}/api/objects/${here.id}/verbs/say`)).json();
    expect(made.source).toMatch(/\n {4}return inherited\(text, person\)\n$/);
    expect(await source.textContent()).toContain("return inherited(text, person)");
    const log = page.getByRole("log", { name: "The world" });
    await command(page, "say Still here.");
    await log.getByText('You say, "Still here."').waitFor();

    const generic = (await (await page.request.get(`${base}/api/objects/${here.id}/verbs/say`)).json()).overrides;
    expect(generic.readable).toBe(true);
    const parent = await (await page.request.get(`${base}/api/objects/${generic.object.id}/verbs/say`)).json();
    let asked = false;
    const onDialog = (dialog: any) => {
      asked = true;
      void dialog.dismiss();
    };
    page.on("dialog", onDialog);
    await editorTab(page).click();
    await panel.getByRole("button", { name: /^More for #/ }).click();
    await panel.getByRole("button", { name: `Copy from ${generic.object.name}`, exact: true }).click();
    await panel.getByText(`Copied from ${generic.object.name}. Save to keep it.`).waitFor();
    page.off("dialog", onDialog);
    expect(asked).toBe(false); // untouched override stub is replaced without confirmation
    await panel.getByRole("button", { name: /^Save verb/, exact: true }).click();
    await panel.getByText(/^Saved/).waitFor();
    const mine = await (await page.request.get(`${base}/api/objects/${here.id}/verbs/say`)).json();
    expect([mine.defined_on, mine.source]).toEqual([here.id, parent.source]);
    await command(page, "say Still here, in a copy.");
    await log.getByText('You say, "Still here, in a copy."').waitFor();
    await panel.getByRole("button", { name: "Close" }).click();
    await panel.getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
  });

  // CodeMirror virtualizes long read-only verbs; verify the visually hidden full copy exposes all lines in the AX tree.
  it("gives a screen reader every line of a long read-only verb, which the editor draws only in part", async () => {
    const me = await (await page.request.get(`${base}/api/me`)).json();
    const { parent } = await (await page.request.get(`${base}/api/objects/${me.player}`)).json();
    const verb = await page.request.get(`${base}/api/objects/${parent.id}/verbs/help`);
    expect(verb.status(), `GET /api/objects/${parent.id}/verbs/help`).toBe(200);
    const source: string = (await verb.json()).source;
    const lines = source.replace(/\n$/, "").split("\n");
    await build(page);
    await page.getByRole("button", { name: "Here" }).click();
    await page
      .locator("#pane-objects")
      .getByRole("article")
      .getByRole("button", { name: new RegExp(`^#${me.player} Alice$`) })
      .first()
      .click();
    const alice = page.getByRole("article", { name: `Alice (#${me.player})` });
    await alice.getByRole("button", { name: `#${parent.id} ${parent.name}`, exact: true }).first().click();
    const proto = page.getByRole("article", { name: `${parent.name} (#${parent.id})` });
    await proto.getByRole("button", { name: /^#\d+\.help$/ }).click();
    const panel = page.locator("#panel-verb");
    const label = `#${parent.id}.help`;
    const editor = panel.getByRole("textbox", { name: `Source of ${label}` });
    await editor.waitFor();
    await panel.getByText("read-only").waitFor();

    /** Finds a Chromium accessibility tree node by role and name, returning its value and descendant text. */
    const cdp = await page.context().newCDPSession(page);
    const inTree = async (role: string, name: string) => {
      const { nodes } = await cdp.send("Accessibility.getFullAXTree");
      const byId = new Map(nodes.map((n: any) => [n.nodeId, n]));
      const node: any = nodes.find((n: any) => n.role?.value === role && n.name?.value === name);
      if (!node) return null;
      const texts: string[] = [];
      const walk = (n: any) => {
        if (n.role?.value === "StaticText") texts.push(n.name?.value ?? "");
        for (const id of n.childIds ?? []) if (byId.has(id)) walk(byId.get(id));
      };
      walk(node);
      return { value: String(node.value?.value ?? ""), text: texts.join("") };
    };
    const drawn = await editor.evaluate((el: Element) => el.querySelectorAll(".cm-line").length);
    expect(drawn).toBeLessThan(lines.length);
    const box = await inTree("textbox", `Source of ${label}`);
    expect(box?.value).not.toContain(lines.at(-1)!.trim());
    const name = `Source of ${label} in full`;
    const copy = panel.getByRole("region", { name });
    expect(await copy.textContent()).toBe(source);
    const tree = await inTree("region", name);
    expect(tree?.text.replace(/\s+/g, " ").trim()).toBe(source.replace(/\s+/g, " ").trim());
    expect(tree?.text).toContain(`\n${lines.at(-1)}`);
    expect(await editor.getAttribute("aria-details")).toBe(await copy.getAttribute("id"));
    expect((await copy.ariaSnapshot()).replace(/\s+/g, " ")).toContain(lines.at(-1)!.trim());
    const at = await copy.boundingBox();
    expect([at.width, at.height]).toEqual([1, 1]);
    expect(await copy.evaluate((el: Element) => getComputedStyle(el).clipPath)).toBe("inset(50%)");
    await cdp.detach();
    await panel.getByRole("button", { name: "Close" }).click();
    await panel.getByText("Nothing open. Choose a verb or a text property in Objects.").waitFor();
  });

  it("reads the guides in the Guide pane by sections, searches them, and opens a builtin's entry from the editor", async (ctx) => {
    const probe = await fetch(`${base}/guide/index.json`);
    if (probe.status === 404) ctx.skip("the server has no index of the guides (GET /guide/index.json) yet");

    await build(page);
    const objects = page.locator("#pane-objects");
    await objects.getByRole("tab", { name: "Guide" }).click();
    const guide = page.locator("#panel-guide");
    const address = page.url();
    expect(new URL(address).pathname).toBe("/");
    const sections = guide.getByRole("combobox", { name: "Section" });
    await sections.selectOption({ label: "Programming" });
    await guide.getByRole("article", { name: "Programming" }).waitFor();
    const pages = guide.getByRole("combobox", { name: "Page" });
    await pages.selectOption({ index: 1 });
    const chosen = (await pages.locator("option").nth(1).textContent())!.trim();
    const article = guide.getByRole("article", { name: chosen });
    await article.getByRole("heading", { level: 1 }).waitFor();
    const code = article.locator("pre").first();
    expect(await code.evaluate((el: Element) => getComputedStyle(el).backgroundColor)).not.toBe("rgba(0, 0, 0, 0)");
    const contents = article.getByRole("navigation", { name: "On this page" });
    const entry = contents.getByRole("link").last();
    const id = new URL((await entry.getAttribute("href"))!, base).hash.slice(1);
    await entry.click();
    const heading = article.locator(`[id="guide-${id}"]`);
    await until(() => heading.evaluate((el: Element) => el === document.activeElement), "the focus at the heading");
    expect(page.url()).toBe(address); // in-pane heading navigation must not change location.hash
    const out = guide.getByRole("link", { name: "Open in a tab", exact: true });
    expect(new URL((await out.getAttribute("href"))!, base).hash).toBe(`#${id}`);

    const search = guide.getByRole("combobox", { name: "Search the guides" });
    await search.fill("name_of");
    await guide.getByRole("option", { name: /^name_of / }).first().click();
    const nameOf = guide.locator('[id="guide-name_of"]');
    await until(() => nameOf.evaluate((el: Element) => el === document.activeElement), "the focus at name_of's entry");
    expect(new URL((await out.getAttribute("href"))!, base).pathname).toBe("/guide/reference/builtins");
    const filter = guide.getByRole("searchbox", { name: "Filter" });
    await filter.fill("name_of");
    await until(async () => /^1 of \d+$/.test((await guide.getByRole("status").textContent()) ?? ""), "1 of all");
    expect(await nameOf.isVisible()).toBe(true);
    expect(await guide.locator('[id="guide-fork"]').isVisible()).toBe(false);
    await filter.press("Escape");
    expect(await guide.locator('[id="guide-fork"]').isVisible()).toBe(true);
    await sections.selectOption({ label: "Playing" });
    await guide.getByRole("article", { name: "Playing" }).waitFor();

    await objects.getByRole("tab", { name: "Objects" }).click();
    await page.getByRole("button", { name: "Here" }).click();
    await objects
      .getByRole("article")
      .getByRole("button", { name: /^#\d+ Alice$/ })
      .first()
      .click();
    const alice = page.getByRole("article", { name: /^Alice \(#\d+\)$/ });
    await alice.getByRole("button", { name: /^#\d+\.wave$/ }).click();
    const source = page.getByRole("textbox", { name: /^Source of #\d+\.wave$/ });
    await source.click();
    await page.keyboard.press("ControlOrMeta+End");
    await page.keyboard.press("Enter");
    await page.keyboard.type("name_");
    const option = page.locator(".cm-tooltip-autocomplete").getByRole("option", { name: /^name_of\(/ });
    await option.waitFor();
    expect(await option.textContent()).toMatch(/^name_of\(obj: Obj\) -> str/);
    const info = page.locator(".cm-completionInfo");
    await info.waitFor();
    expect(await info.locator("code").textContent()).toBe("name_of(obj: Obj) -> str");
    expect((await info.locator("p").textContent())!.length).toBeGreaterThan(0);
    await info.getByRole("link", { name: "See the reference" }).click();
    await guide.waitFor({ state: "visible" });
    await until(() => nameOf.evaluate((el: Element) => el === document.activeElement), "the Guide pane at name_of");
    expect(await page.locator(".cm-tooltip-autocomplete").count()).toBe(0);
    await source.click();
    await page.keyboard.press("ControlOrMeta+End");
    for (let i = 0; i < "\nname_".length; i++) await page.keyboard.press("Backspace");
    await page.keyboard.press("Escape");
    await objects.getByRole("tab", { name: "Objects" }).click();
  });

  it("keeps a builtin's doc inside a phone's screen, under its completion", async () => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.83" },
    });
    try {
      const phone = await context.newPage();
      watch(phone);
      await phone.goto(base);
      await phone.getByLabel("Login", { exact: true }).fill("merlin");
      await phone.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await phone.getByRole("button", { name: "Log in", exact: true }).click();
      const greeting = phone.getByRole("log", { name: "The world" }).getByText(/^Connected as .+ \(#\d+\)\.$/);
      const [, name, id] = /^Connected as (.+) \((#\d+)\)\.$/.exec((await greeting.first().textContent())!)!;
      const toggle = phone.getByRole("button", { name: "Build", exact: true });
      if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
      await phone.getByRole("tablist", { name: "Panes" }).getByRole("tab", { name: "Objects" }).click();
      await phone.evaluate((n: string) => (location.hash = n), id);
      const wizard = phone.getByRole("article", { name: `${name} (${id})` });
      await wizard.getByRole("button", { name: "Add verb" }).click();
      await phone.getByLabel("Verb name").fill("doc");
      await phone.getByLabel("Verb name").press("Enter");
      const source = phone.getByRole("textbox", { name: `Source of ${id}.doc` });
      await source.click();
      await phone.keyboard.press("ControlOrMeta+End");
      await phone.keyboard.press("Enter");
      await phone.keyboard.type("name_");
      const list = phone.locator(".cm-tooltip-autocomplete");
      await list.getByRole("option", { name: /^name_of\(/ }).waitFor();
      const info = phone.locator(".cm-completionInfo");
      await info.getByRole("link", { name: "See the reference" }).waitFor();
      await until(async () => (await info.boundingBox())!.y > 0, "the doc placed");
      const [box, under] = [(await info.boundingBox())!, (await list.locator("ul").boundingBox())!];
      expect(box.x).toBeGreaterThanOrEqual(16 - 0.5);
      expect(box.x + box.width).toBeLessThanOrEqual(390 - 16 + 0.5);
      expect(box.y).toBeGreaterThanOrEqual(under.y + under.height);
    } finally {
      await context.close();
    }
  });

  /** Captures the live connection state of world page `p` and returns an assertion that it was undisturbed. */
  async function worldAsItIs(p: any = page, name = "Alice"): Promise<() => Promise<void>> {
    const log = p.getByRole("log", { name: "The world" });
    const greetings = () => log.getByText(new RegExp(`^Connected as ${name} \\(#\\d+\\)\\.$`)).count();
    const before = { greetings: await greetings(), lines: await log.locator("p").count(), address: p.url() };
    return async () => {
      expect(p.url()).toBe(before.address);
      expect(await greetings()).toBe(before.greetings);
      expect(await log.locator("p").count()).toBe(before.lines);
      expect(await log.getByText("You are playing in another window.").count()).toBe(0);
      expect(await log.getByRole("button", { name: "Use here" }).count()).toBe(0);
      expect(await p.getByRole("banner").first().getByRole("status").textContent()).toBe("Connected");
    };
  }

  /** Tracks newly opened pages and WebSockets in `context` until `stop()` is called. */
  function opening(context: any): { pages: any[]; sockets: string[]; stop: () => void } {
    const pages: any[] = [];
    const sockets: string[] = [];
    const onPage = (p: any) => {
      pages.push(p);
      watch(p);
      p.on("websocket", (ws: any) => sockets.push(ws.url()));
    };
    context.on("page", onPage);
    return { pages, sockets, stop: () => context.off("page", onPage) };
  }

  /** Locates the top-level site nav on a guide page (outside `<main>`). */
  const siteNav = (p: any) => p.locator("body > nav");
  /** Returns visible link labels in the guide page's site nav. */
  const navLinks = (p: any): Promise<string[]> => siteNav(p).getByRole("link").allTextContents();

  it("opens the guides from Help in the guides' tab, with no link to the game, and the world keeps its socket", async (ctx) => {
    const probe = await fetch(`${base}/guide/`);
    if (probe.status === 404) ctx.skip("the server has no guides (GET /guide/) yet");

    const undisturbed = await worldAsItIs();
    const help = page.getByRole("banner").first().getByRole("link", { name: "Help", exact: true });
    expect(await help.getAttribute("title")).toBe("Open the guides in another tab");
    expect([await help.getAttribute("target"), await help.getAttribute("rel")]).toEqual(["moot-guides", "opener"]);
    const opened = opening(page.context());
    const [guide] = await Promise.all([page.context().waitForEvent("page"), help.click()]);
    try {
      await guide.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      expect(new URL(guide.url()).pathname).toBe("/guide/");
      expect(await guide.evaluate(() => window.opener?.location.pathname)).toBe("/");
      expect(await guide.evaluate(() => window.name)).toBe("moot-guides");
      const nav = siteNav(guide);
      const all = nav.getByRole("link", { name: "All guides", exact: true });
      expect(await navLinks(guide)).toEqual(["All guides"]);
      expect(await all.getAttribute("aria-current")).toBe("page");
      const world = nav.locator("a.world");
      expect([await world.count(), await world.isHidden(), await world.getAttribute("href")]).toEqual([1, true, "/"]);
      const style = (p: any, selector: string, property: string): Promise<string> =>
        p
          .locator(selector)
          .first()
          .evaluate((el: Element, name: string) => getComputedStyle(el).getPropertyValue(name), property);
      expect(await style(guide, "body", "font-family")).toBe(await style(page, "body", "font-family"));
      expect(await style(guide, "body", "font-family")).toMatch(/^system-ui,/);
      expect(await style(guide, "body", "color")).toBe(await style(page, "body", "color"));
      expect(await style(guide, "html", "background-color")).toBe(await style(page, "body", "background-color"));
      await new Promise((r) => setTimeout(r, 1000)); // allow any unexpected socket churn to surface
      expect(opened.sockets).toEqual([]);
      await undisturbed();

      const building = guide.locator("main section").filter({ has: guide.getByRole("heading", { name: "Building" }) });
      const first = building.locator("ul a").first();
      const title = (await first.textContent())!.trim();
      await first.click();
      await guide.getByRole("heading", { level: 1, name: title }).waitFor();
      expect(await style(guide, "main code", "font-family")).toMatch(/^ui-monospace,/);
      expect(await all.getAttribute("aria-current")).toBeNull();
      expect(await navLinks(guide)).toEqual(["All guides"]);
      await help.click();
      await until(async () => new URL(guide.url()).pathname === "/guide/", "the guides' tab at the list again");
      await guide.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      await build(page);
      const objects = page.locator("#pane-objects");
      await objects.getByRole("tab", { name: "Guide" }).click();
      const out = objects.getByRole("link", { name: "Open in a tab", exact: true });
      const wanted = await out.getAttribute("href");
      expect(wanted).toMatch(/^\/guide\/(?:[a-z][a-z0-9-]*\/(?:[a-z][a-z0-9-]*)?)?(?:#[\w-]+)?$/);
      expect([await out.getAttribute("target"), await out.getAttribute("rel")]).toEqual(["moot-guides", "opener"]);
      await out.click();
      const at = () => new URL(guide.url()).pathname + new URL(guide.url()).hash;
      await until(async () => at() === wanted, "the guides' tab at the pane's page");
      await guide.locator("main h1").waitFor();
      expect(await guide.evaluate(() => window.opener?.location.pathname)).toBe("/");
      expect(await navLinks(guide)).toEqual(["All guides"]);
      await objects.getByRole("tab", { name: "Objects" }).click();
      expect(opened.pages.length === 1 && opened.pages[0] === guide).toBe(true);
    } finally {
      opened.stop();
      await guide.close();
    }
    await new Promise((r) => setTimeout(r, 1000));
    expect(opened.sockets).toEqual([]);
    await undisturbed();
    await command(page, "say still here");
    await page.getByRole("log", { name: "The world" }).getByText('You say, "still here"').waitFor();
  });

  // Verify `Cross-Origin-Opener-Policy: same-origin` severs `window.opener` and `window.name` on cross-origin
  // navigation (`localhost` vs `127.0.0.1`). Navigate via `location.assign` so Chromium does not sever opener itself.
  it("cuts the guides' tab off from the world's window once it goes to another site", async (ctx) => {
    const probe = await fetch(`${base}/guide/`);
    if (probe.status === 404) ctx.skip("the server has no guides (GET /guide/) yet");
    const elsewhere = `http://localhost:${new URL(base).port}/guide/`;
    for (const address of [`${base}/`, `${base}/guide/`, elsewhere]) {
      expect((await fetch(address)).headers.get("cross-origin-opener-policy"), address).toBe("same-origin");
    }

    const undisturbed = await worldAsItIs();
    const help = page.getByRole("banner").first().getByRole("link", { name: "Help", exact: true });
    const opened = opening(page.context());
    const [guide] = await Promise.all([page.context().waitForEvent("page"), help.click()]);
    try {
      await guide.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      expect(await guide.evaluate(() => window.opener?.location.pathname)).toBe("/");
      await Promise.all([guide.waitForURL(elsewhere), guide.evaluate((to: string) => location.assign(to), elsewhere)]);
      await guide.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      expect(await guide.evaluate(() => window.opener)).toBeNull();
      expect(await guide.evaluate(() => window.name)).toBe("");
      expect(await navLinks(guide)).toEqual(["All guides", "Open Moot"]);
      const [again] = await Promise.all([page.context().waitForEvent("page"), help.click()]);
      await again.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      expect(new URL(again.url()).origin).toBe(base);
      expect(await again.evaluate(() => window.opener?.location.pathname)).toBe("/");
      expect(opened.pages).toHaveLength(2);
      expect(new URL(guide.url()).origin).not.toBe(base);
    } finally {
      opened.stop();
      for (const p of opened.pages) if (!p.isClosed()) await p.close();
    }
    expect(opened.sockets).toEqual([]);
    await undisturbed();
  });

  it("shows Open Moot on a guide reached directly, or once the world's tab is gone, which goes to the world", async (ctx) => {
    const probe = await fetch(`${base}/guide/building`);
    if (probe.status === 404) ctx.skip("the server has no guides (GET /guide/building) yet");

    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.46" } });
    try {
      const p = await context.newPage();
      watch(p);
      await p.goto(`${base}/guide/building`);
      await p.getByRole("heading", { level: 1, name: "Building" }).waitFor();
      expect(await p.evaluate(() => window.opener)).toBeNull();
      expect(await navLinks(p)).toEqual(["All guides", "Open Moot"]);
      const open = siteNav(p).getByRole("link", { name: "Open Moot", exact: true });
      expect(await open.getAttribute("href")).toBe("/");
      const [right, across] = [await open.boundingBox(), await siteNav(p).boundingBox()];
      expect(right.x + right.width).toBeGreaterThan(across.x + across.width - 2);
      expect(await open.evaluate((el: Element) => getComputedStyle(el).borderTopStyle)).toBe("solid");
      await open.click();
      await p.waitForURL(`${base}/`);
      await p.getByRole("heading", { level: 2, name: "New here?" }).waitFor();
      expect(context.pages().length === 1 && context.pages()[0] === p).toBe(true);

      const [tab] = await Promise.all([
        context.waitForEvent("page"),
        p.evaluate(() => {
          const link = document.createElement("a");
          Object.assign(link, { href: "/guide/", target: "moot-guides", rel: "opener" });
          document.body.append(link);
          link.click();
          link.remove();
        }),
      ]);
      watch(tab);
      await tab.getByRole("heading", { level: 1, name: "The guides" }).waitFor();
      expect(await navLinks(tab)).toEqual(["All guides"]);
      await p.close();
      // Headless Chromium keeps all tabs visible, so dispatch focus manually once the opener tab closes.
      const gone = () => tab.evaluate(() => window.opener === null || window.opener.closed);
      await until(gone, "the guides' tab to see the world's page closed");
      await tab.evaluate(() => window.dispatchEvent(new Event("focus")));
      await siteNav(tab).getByRole("link", { name: "Open Moot", exact: true }).click();
      await tab.waitForURL(`${base}/`);
      await tab.getByRole("heading", { level: 2, name: "New here?" }).waitFor();
      expect(await tab.evaluate(() => window.name)).toBe("");
    } finally {
      await context.close();
    }
  });

  it("arranges the panes: hides one, drags a column wider, and keeps both after a reload", async () => {
    await build(page);
    const objects = page.locator("#pane-objects");
    const before = (await objects.boundingBox()).width;
    await page.getByRole("button", { name: "Layout" }).click();
    const menu = page.getByRole("group", { name: "Layout" });
    expect(await menu.getByRole("checkbox", { name: "Gallery" }).count()).toBe(0);
    await menu.getByRole("checkbox", { name: "Guide" }).uncheck();
    expect(await objects.getByRole("tab", { name: "Guide" }).count()).toBe(0);
    await page.keyboard.press("Escape");

    // Resize width via DOM property (CSP allows JS style properties even when style attributes are blocked).
    const edge = page.getByRole("separator", { name: "Resize the left column" });
    const box = await edge.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2, { steps: 4 });
    await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2, { steps: 2 });
    await page.mouse.up();
    const after = (await objects.boundingBox()).width;
    expect(Math.abs(after - (before + 80))).toBeLessThan(3);

    await page.reload();
    await page
      .getByRole("log", { name: "The world" })
      .getByText(/^Connected as Alice/)
      .waitFor();
    await objects.waitFor({ state: "visible" });
    expect(Math.abs((await objects.boundingBox()).width - after)).toBeLessThan(3);
    expect(await objects.getByRole("tab", { name: "Guide" }).count()).toBe(0);

    // Reset layout for subsequent tests.
    await page.getByRole("button", { name: "Layout" }).click();
    await page.getByRole("group", { name: "Layout" }).getByRole("button", { name: "Reset" }).click();
    await objects.getByRole("tab", { name: "Guide" }).waitFor();
    expect(Math.abs((await objects.boundingBox()).width - before)).toBeLessThan(3);
    await page.keyboard.press("Escape");
  });

  it("widens the console's text while playing, and keeps it after a reload", async () => {
    const toggle = page.getByRole("button", { name: "Build", exact: true });
    if ((await toggle.getAttribute("aria-pressed")) === "true") await toggle.click();
    const console = page.locator("#pane-console");
    await page.locator("#pane-objects").waitFor({ state: "hidden" });
    expect(Math.abs((await console.boundingBox()).width - COMFORTABLE)).toBeLessThan(2);

    await page.getByRole("button", { name: "Layout" }).click();
    const menu = page.getByRole("group", { name: "Layout" });
    expect(await menu.getByRole("checkbox").count()).toBe(0);
    await menu.getByRole("radio", { name: "Wide" }).check();
    await page.keyboard.press("Escape");
    const wide = async () => {
      const box = await console.boundingBox();
      const width = page.viewportSize().width;
      return Math.abs(box.width - WIDE) < 2 && Math.abs(box.x - (width - box.x - box.width)) < 4;
    };
    await until(wide, "the console, Wide and centred");

    await page.reload();
    await page
      .getByRole("log", { name: "The world" })
      .getByText(/^Connected as Alice/)
      .waitFor();
    expect(await wide()).toBe(true);
    await page.getByRole("button", { name: "Layout" }).click();
    expect(await menu.getByRole("radio", { name: "Wide" }).isChecked()).toBe(true);
    await page.keyboard.press("Escape");

    // Right-edge resize grip keeps the play column centered (dragging 40px left narrows it by 80px).
    const grip = page.getByRole("separator", { name: "Text width" });
    expect(await page.getByRole("separator").count()).toBe(1);
    const [field, at] = [await page.getByRole("textbox", { name: "Command" }).boundingBox(), await grip.boundingBox()];
    expect(at.x).toBeGreaterThanOrEqual(field.x + field.width - 1);
    await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
    await page.mouse.down();
    await page.mouse.move(at.x + at.width / 2 - 20, at.y + at.height / 2, { steps: 3 });
    await page.mouse.move(at.x + at.width / 2 - 40, at.y + at.height / 2, { steps: 2 });
    await page.mouse.up();
    const narrower = async () => {
      const box = await console.boundingBox();
      const width = page.viewportSize().width;
      return Math.abs(box.width - (WIDE - 80)) < 2 && Math.abs(box.x - (width - box.x - box.width)) < 4;
    };
    await until(narrower, "the console, 80px narrower and centred");
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem("moot.layout") ?? "null")?.play);
    expect(stored).toBe((WIDE - 80 - 32) / 16);

    await page.getByRole("button", { name: "Layout" }).click();
    await menu.getByRole("button", { name: "Reset width" }).click();
    await until(async () => Math.abs((await console.boundingBox()).width - COMFORTABLE) < 2, "Comfortable again");
    await page.keyboard.press("Escape");
  });

  it("builds in two columns at 1180px, three at 1366px, and as Columns chooses", async () => {
    const workspace = page.locator("[data-mode]");
    const console = page.locator("#pane-console");
    const side = page.locator("#pane-objects:visible, #pane-editor:visible");
    const count = () => workspace.getAttribute("data-count");
    try {
      await page.setViewportSize({ width: 1180, height: 800 });
      await build(page);
      expect(await count()).toBe("2");
      const tabs = page.getByRole("tablist", { name: "Side column" });
      expect(await tabs.getByRole("tab").allTextContents()).toEqual(["Objects", "Guide", "Editor", "Tasks"]);
      const [left, right] = [await console.boundingBox(), await side.boundingBox()];
      expect(left.x).toBeLessThan(right.x);
      expect(Math.abs(left.x + left.width - right.x)).toBeLessThan(2);
      expect(Math.abs(right.x + right.width - 1180)).toBeLessThan(2);
      expect(await page.locator("#pane-objects").isVisible()).toBe(true);

      await tabs.getByRole("tab", { name: "Tasks" }).click();
      await page.locator("#pane-editor").waitFor({ state: "visible" });
      expect(await page.locator("#pane-objects").isVisible()).toBe(false);
      await page.reload();
      await page.getByRole("log", { name: "The world" }).getByText(/^Connected as Alice/).waitFor();
      await page.locator("#pane-editor").waitFor({ state: "visible" });
      expect(await page.getByRole("tab", { name: "Tasks" }).getAttribute("aria-selected")).toBe("true");

      const edge = page.getByRole("separator", { name: "Resize the side column" });
      const before = (await side.boundingBox()).width;
      const at = await edge.boundingBox();
      await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
      await page.mouse.down();
      await page.mouse.move(at.x + at.width / 2 - 30, at.y + at.height / 2, { steps: 3 });
      await page.mouse.move(at.x + at.width / 2 - 60, at.y + at.height / 2, { steps: 2 });
      await page.mouse.up();
      expect(Math.abs((await side.boundingBox()).width - (before + 60))).toBeLessThan(3);

      await page.setViewportSize({ width: 1024, height: 768 });
      await until(async () => (await count()) === "2", "two columns at 1024px");
      await page.setViewportSize({ width: 1366, height: 768 });
      await until(async () => (await count()) === "3", "three columns at 1366px");
      for (const pane of ["#pane-objects", "#pane-console", "#pane-editor"]) {
        expect(await page.locator(pane).isVisible(), pane).toBe(true);
      }

      await page.getByRole("button", { name: "Layout" }).click();
      const columns = page.getByRole("group", { name: "Layout" }).getByRole("group", { name: "Columns" });
      await columns.getByRole("radio", { name: "2" }).check();
      await until(async () => (await count()) === "2", "two columns, as chosen");
      const stored = await page.evaluate(() => JSON.parse(localStorage.getItem("moot.layout") ?? "null")?.columns);
      expect(stored).toBe(2);
      await columns.getByRole("radio", { name: "Auto" }).check();
      await until(async () => (await count()) === "3", "three columns, by the width");
      await page.keyboard.press("Escape");
    } finally {
      await page.setViewportSize({ width: 1280, height: 720 });
      await page.getByRole("button", { name: "Layout" }).click();
      await page.getByRole("group", { name: "Layout" }).getByRole("button", { name: "Reset" }).click();
      await page.keyboard.press("Escape");
    }
  });

  it("builds by form: a chatterbox from the gallery answers a word it was given", async (ctx) => {
    const probe = await fetch(`${base}/api/gallery`);
    if (probe.status === 404) {
      ctx.skip("the server has no gallery (GET /api/gallery) yet, so there is nothing to build by form from");
    }

    // Keep `builderContext` open for the following `@examine` and completion tests.
    builderContext = await browser.newContext();
    {
      builder = await builderContext.newPage();
      watch(builder);
      await builder.goto(base);
      await signUp(builder, "Builder");
      const log = builder.getByRole("log", { name: "The world" });
      await log.getByText(/^Connected as Builder \(#\d+\)\.$/).waitFor();

      const gallery = await builder.request.get(`${base}/api/gallery`);
      expect(gallery.status(), "GET /api/gallery").toBe(200);
      const listed = (await gallery.json()) as { id: number; name: string }[];
      const chatterbox = listed.find((p) => /chatterbox/i.test(p.name));
      expect(chatterbox, "the gallery has a chatterbox").toBeDefined();

      await build(builder);
      const objects = builder.locator("#pane-objects");
      const room = objects.getByRole("article", { name: /^The First Room \(#\d+\)$/ });
      await room.waitFor();

      const search = objects.getByRole("combobox", { name: "Search objects" });
      const prototypes = objects.getByRole("listbox", { name: "Prototypes" });
      const before = await room.boundingBox();
      await search.click();
      await prototypes.waitFor();
      expect(await search.getAttribute("aria-expanded")).toBe("true");
      const [over, after] = [await prototypes.boundingBox(), await room.boundingBox()];
      expect(after.y).toBe(before.y);
      expect(over.y).toBeLessThan(after.y + after.height);
      expect(over.y + over.height).toBeGreaterThan(after.y);
      await builder.keyboard.press("Escape");
      await prototypes.waitFor({ state: "hidden" });
      expect(await search.getAttribute("aria-expanded")).toBe("false");

      await search.click();
      await prototypes.getByRole("option", { name: `${chatterbox!.name} #${chatterbox!.id}`, exact: true }).click();
      await prototypes.waitFor({ state: "hidden" });
      const prototype = objects.getByRole("article", { name: `${chatterbox!.name} (#${chatterbox!.id})` });
      await prototype.getByRole("button", { name: "Create from this" }).click();
      const form = builder.getByRole("form", { name: `New ${chatterbox!.name}` });
      await form.getByLabel("Name", { exact: true }).fill("Polly");
      await form.getByLabel("Here, in this room").check();
      await form.getByLabel("greeting", { exact: true }).fill("Squawk! Welcome.");
      await form.getByLabel("replies", { exact: true }).fill('{"cracker": "Polly wants a cracker, from a form."}');
      await form.getByRole("button", { name: "Create" }).click();
      await log.getByText(/^You made Polly \(#\d+\), here, in /).waitFor();
      const polly = builder.getByRole("article", { name: /^Polly \(#\d+\)$/ });
      await polly.waitFor();

      const id = Number((await polly.getAttribute("aria-label")).match(/#(\d+)\)$/)![1]);
      const patch = await builder.request.fetch(`${base}/api/objects/${id}`, { method: "PATCH", data: {} });
      if (!noSuchRoute(patch) && patch.status() !== 405) {
        await polly.getByRole("checkbox", { name: "Fertile" }).check();
        const fertile = async () => (await (await builder.request.get(`${base}/api/objects/${id}`)).json()).fertile;
        await until(async () => (await fertile()) === true, "Polly to be fertile");
      }

      await polly.getByRole("button", { name: "Back" }).click();
      await prototype.waitFor();
      const mineToggle = objects.getByRole("group", { name: "Show only" }).getByRole("button", { name: "Mine" });
      await mineToggle.click();
      const mine = objects.getByRole("region", { name: "Search results" });
      const pollyRow = mine.getByRole("option", { name: `Polly #${id}` });
      await pollyRow.waitFor();
      expect(
        await mine
          .getByRole("option")
          .filter({ hasText: /^Polly/ })
          .textContent(),
      ).toMatch(/owned by Builder/);
      await search.focus();
      const pollyId = await pollyRow.getAttribute("id");
      for (let i = 0; i < 20 && (await search.getAttribute("aria-activedescendant")) !== pollyId; i++) {
        await builder.keyboard.press("ArrowDown");
      }
      expect(await search.getAttribute("aria-activedescendant")).toBe(pollyId);
      await builder.keyboard.press("Enter");
      await polly.waitFor();
      await mine.waitFor({ state: "hidden" });
      await mineToggle.click();
      await prototypes.waitFor();

      await objects.getByRole("button", { name: "Here" }).click();
      await prototypes.waitFor({ state: "hidden" });
      await room.getByText("Not fertile. Only its owner can make things from it.").waitFor();
      expect(await room.getByRole("button", { name: "Create from this" }).count()).toBe(0);

      await builder.keyboard.press("Escape");
      await builder.keyboard.type("say cracker");
      await builder.keyboard.press("Enter");
      await log.getByText(/Polly wants a cracker, from a form\./).waitFor();
      [madePolly, pollyMadeFrom] = [id, chatterbox!.name];
    }
  });

  it("examines the chatterbox: a card, whose Open in Objects shows it in the pane", async (ctx) => {
    if (!madePolly) ctx.skip("there is no chatterbox to examine: building by form did not make one");
    const toggle = builder.getByRole("button", { name: "Build", exact: true });
    if ((await toggle.getAttribute("aria-pressed")) === "true") await toggle.click();
    await builder.locator("#pane-objects").waitFor({ state: "hidden" });
    await command(builder, "@examine Polly");
    const card = builder.getByRole("log", { name: "The world" }).getByRole("region", { name: `Polly (#${madePolly})` });
    try {
      await card.waitFor({ timeout: 5000 });
    } catch {
      ctx.skip("the server sends no examine event for @examine yet");
    }
    expect(await card.getByRole("heading").textContent()).toBe(`Polly #${madePolly}`);
    await card.getByText(pollyMadeFrom).first().waitFor();
    await card.getByRole("button", { name: /^#\d+ Builder$/ }).waitFor();
    await card.getByRole("button", { name: "Open in Objects" }).click();
    await builder
      .locator("#pane-objects")
      .getByRole("article", { name: `Polly (#${madePolly})` })
      .waitFor();
    expect(await toggle.getAttribute("aria-pressed")).toBe("true");
  });

  it("completes the chatterbox's name after get with Tab", async (ctx) => {
    if (!madePolly) ctx.skip("there is no chatterbox to name: building by form did not make one");
    const listed = await (await builder.request.get(`${base}/api/commands`)).json();
    if (!Array.isArray(listed.things)) ctx.skip("the server lists no things in reach (things in GET /api/commands) yet");
    expect(listed.things.find((t: any) => t.id === madePolly)).toMatchObject({ name: "Polly", where: "here" });

    const input = builder.getByRole("textbox", { name: "Command" });
    // Wait for the debounced `/api/commands` refresh (`SETTLE_MS`) to pick up the new object.
    const completes = (typed: string, line: string) =>
      until(async () => {
        await input.fill(typed);
        await builder.keyboard.press("Tab");
        return (await input.inputValue()) === line;
      }, `Tab to complete "${typed}" to "${line}"`);
    await completes("get Pol", "get Polly");
    expect(await input.evaluate((el: HTMLInputElement) => [el.selectionStart, el.selectionEnd])).toEqual([9, 9]);
    await builder.keyboard.press("Enter");
    const log = builder.getByRole("log", { name: "The world" });
    await log.getByText("You take Polly.").waitFor();
    await until(async () => {
      const now = await (await builder.request.get(`${base}/api/commands`)).json();
      return now.things.find((t: any) => t.id === madePolly)?.where === "held";
    }, "Polly to be held");
    await completes("drop Po", "drop Polly");
    await builder.keyboard.press("Enter");
    await log.getByText("You drop Polly.").waitFor();
  });

  it("completes a connected player's name after page with Tab", async (ctx) => {
    if (!builder) ctx.skip("there is no builder: building by form did not sign one up");
    const listed = await (await builder.request.get(`${base}/api/commands`)).json();
    if (!Array.isArray(listed.players)) ctx.skip("the server lists no players (players in GET /api/commands) yet");
    expect(listed.players.map((p: any) => p.name)).toContain("Builder");
    const paging = listed.commands.find((c: any) => c.pattern === "page <person> <text...>");
    expect(paging.slots).toEqual({ person: "player", text: "text" });
    const input = builder.getByRole("textbox", { name: "Command" });
    await until(async () => {
      await input.fill("page Bui");
      await builder.keyboard.press("Tab");
      return (await input.inputValue()) === "page Builder";
    }, 'Tab to complete "page Bui" to "page Builder"');
    await builder.keyboard.type(" hello there");
    await builder.keyboard.press("Enter");
    const log = builder.getByRole("log", { name: "The world" });
    await log.getByText("You page Builder: hello there").waitFor();
    await log.getByText("Builder pages you: hello there").waitFor();
  });

  it("completes @lastlog and a connected player's name with Tab", async (ctx) => {
    if (!builder) ctx.skip("there is no builder: building by form did not sign one up");
    const listed = await (await builder.request.get(`${base}/api/commands`)).json();
    const lastlog = listed.commands.find((c: any) => c.pattern === "@lastlog <person>");
    if (!lastlog) ctx.skip("the server has no @lastlog (core 20) yet");
    expect(lastlog.slots).toEqual({ person: "player" });
    const input = builder.getByRole("textbox", { name: "Command" });
    await until(async () => {
      await input.fill("@lastl");
      await builder.keyboard.press("Tab");
      return (await input.inputValue()).startsWith("@lastlog");
    }, 'Tab to complete "@lastl" to "@lastlog"');
    await until(async () => {
      await input.fill("@lastlog Bui");
      await builder.keyboard.press("Tab");
      return (await input.inputValue()) === "@lastlog Builder";
    }, 'Tab to complete "@lastlog Bui" to "@lastlog Builder"');
    await builder.keyboard.press("Enter");
    const log = builder.getByRole("log", { name: "The world" });
    await log.getByText(/^Builder is on now\. \S+ connected (just now|\d+ \w+ ago), .+ UTC\.$/).waitFor();
  });

  it("moves a thing with move, connects a door with change and walks through it, and steps back", async (ctx) => {
    const context = await browser.newContext();
    try {
      const mover = await context.newPage();
      watch(mover);
      await mover.goto(base);
      await signUp(mover, "Mover");
      const log = mover.getByRole("log", { name: "The world" });
      await log.getByText(/^Connected as Mover \(#\d+\)\.$/).waitFor();
      const probe = await mover.request.post(`${base}/api/objects/1/move`, { data: {} });
      if (noSuchRoute(probe) || probe.status() === 405) {
        ctx.skip("the server cannot move things (POST /api/objects/{id}/move) yet");
      }

      await build(mover);
      const objects = mover.locator("#pane-objects");
      const room = objects.getByRole("article", { name: /^The First Room \(#\d+\)$/ });
      await room.waitFor();
      const first = Number((await room.getAttribute("aria-label")).match(/#(\d+)\)$/)![1]);
      expect(new URL(mover.url()).hash).toBe(`#${first}`);
      const search = objects.getByRole("combobox", { name: "Search objects" });
      const prototypes = objects.getByRole("listbox", { name: "Prototypes" });
      /** Creates an object from gallery prototype `kind`, running `fill` on the form before submitting. */
      const make = async (kind: string, fill: (form: any) => Promise<void>) => {
        await search.click();
        await prototypes.getByRole("option", { name: new RegExp(`^${kind} #\\d+$`) }).click();
        const prototype = objects.getByRole("article", { name: new RegExp(`^${kind} \\(#\\d+\\)$`) });
        await prototype.getByRole("button", { name: "Create from this" }).click();
        const form = mover.getByRole("form", { name: `New ${kind}` });
        await fill(form);
        await form.getByRole("button", { name: "Create" }).click();
      };

      await make("generic chatterbox", (form) => form.getByLabel("Name", { exact: true }).fill("Pip"));
      const pip = objects.getByRole("article", { name: /^Pip \(#\d+\)$/ });
      await pip.waitFor();
      const pipId = Number((await pip.getAttribute("aria-label")).match(/#(\d+)\)$/)![1]);
      const pipHead = pip.locator("header");
      expect(await pipHead.getByRole("button", { name: /^Move/ }).count()).toBe(0);
      expect(await pipHead.getByRole("button", { name: "More actions" }).count()).toBe(1);
      const location = pip.locator("dt", { hasText: "Location" }).locator("xpath=following-sibling::dd[1]");
      await location.getByRole("button", { name: "Move Pip" }).click();
      const moveForm = pip.getByRole("form", { name: "Move Pip" });
      await moveForm.getByRole("radio", { name: "Here, in this room" }).check();
      await moveForm.getByRole("button", { name: "Move", exact: true }).click();
      await moveForm.waitFor({ state: "detached" });
      await pip
        .locator("dd")
        .filter({ hasText: `#${first} The First Room` })
        .first()
        .waitFor();
      const cards = log.getByRole("region", { name: "The First Room" });
      const before = await cards.count();
      await command(mover, "look");
      await until(async () => (await cards.count()) > before, "the room's card");
      await cards.last().getByText(/Pip/).waitFor();

      await command(mover, "@dig southeast to The Cellar");
      const dug = await log.getByText(/^You dig southeast to The Cellar \(#\d+\)/).textContent();
      const cellar = Number(dug.match(/\(#(\d+)\)/)![1]);
      await make("generic locked door", async (form) => {
        await form.getByLabel("Name", { exact: true }).fill("a trapdoor");
        await form.getByLabel("Nowhere, like an exit").check();
        await form.getByLabel("direction", { exact: true }).fill("down");
        await form.getByLabel("locked", { exact: true }).uncheck();
      });
      const door = objects.getByRole("article", { name: /^a trapdoor \(#\d+\)$/ });
      await door.waitFor();
      const leads = door.locator("dt", { hasText: "Leads" }).locator("xpath=following-sibling::dd[1]");
      expect(await leads.textContent()).toBe("from nowhere to nowherechange");
      await leads.getByRole("button", { name: "Change where a trapdoor leads" }).click();
      const where = door.getByRole("form", { name: "Where a trapdoor leads" });
      for (const [label, id] of [
        ["From", first],
        ["To", cellar],
      ] as const) {
        await where.getByLabel(label, { exact: true }).fill(`#${id}`);
        await where.getByLabel(label, { exact: true }).press("Enter");
        await where.getByRole("button", { name: new RegExp(`^#${id} `) }).waitFor();
      }
      await where.getByRole("button", { name: "Save" }).click();
      await where.waitFor({ state: "detached" });
      const connected = `from #${first} The First Room to #${cellar} The Cellarchange`;
      await until(async () => (await leads.textContent()) === connected, "where the door leads");

      const header = door.locator("header");
      expect(await header.evaluate((el: Element) => getComputedStyle(el).position)).toBe("sticky");
      const scroller = door.locator("xpath=..");
      expect(await scroller.evaluate((el: Element) => el.scrollHeight > el.clientHeight + 100)).toBe(true);
      await scroller.evaluate((el: Element) => (el.scrollTop = el.scrollHeight));
      await until(async () => (await scroller.evaluate((el: Element) => el.scrollTop)) > 0, "the view to scroll");
      const [top, back] = [
        await scroller.boundingBox(),
        await header.getByRole("button", { name: "Back" }).boundingBox(),
      ];
      expect(back.y).toBeGreaterThanOrEqual(top.y);
      expect(back.y + back.height).toBeLessThan(top.y + top.height);

      await command(mover, "down");
      await log.getByText("You go down.").waitFor();
      await log.getByRole("region", { name: "The Cellar" }).waitFor();

      await leads.getByRole("button", { name: `#${cellar} The Cellar` }).click();
      const shownCellar = objects.getByRole("article", { name: `The Cellar (#${cellar})` });
      await shownCellar.waitFor();
      expect(new URL(mover.url()).hash).toBe(`#${cellar}`);
      await mover.goBack();
      await door.waitFor();
      expect(new URL(mover.url()).hash).toMatch(/^#\d+$/);
      await mover.goForward();
      await shownCellar.waitFor();
      expect(new URL(mover.url()).hash).toBe(`#${cellar}`);

      // Changing parent must re-layout the parent chip to match the new object's width.
      const sys = await (await mover.request.get(`${base}/api/objects/0`)).json();
      const sysId = (key: string): number => sys.props.find((p: any) => p.name === key)?.value?.__obj__;
      await search.fill(`#${pipId}`);
      await objects.getByRole("option", { name: `Pip #${pipId}` }).click();
      await pip.waitFor();
      const parent = pip.locator("dt", { hasText: "Parent" }).locator("xpath=following-sibling::dd[1]");
      const chipWidths = () =>
        parent.locator("[title]").first().evaluate((chip: HTMLElement) => {
          const copy = chip.cloneNode(true) as HTMLElement;
          chip.after(copy);
          const widths = [chip.getBoundingClientRect().width, copy.getBoundingClientRect().width];
          copy.remove();
          return widths;
        });
      for (const [to, name] of [
        [sysId("thing"), "generic thing"],
        [sysId("chatterbox"), "generic chatterbox"],
      ] as const) {
        await parent.getByRole("button", { name: "Change the parent of Pip" }).click();
        const parentForm = pip.getByRole("form", { name: "Change the parent of Pip" });
        await parentForm.getByRole("searchbox", { name: "New parent" }).fill(`#${to}`);
        await parentForm.getByRole("searchbox", { name: "New parent" }).press("Enter");
        await parentForm.getByRole("button", { name: `#${to} ${name}` }).waitFor();
        await parentForm.getByRole("button", { name: "Change parent", exact: true }).click();
        await parentForm.waitFor({ state: "detached" });
        await parent.getByRole("button", { name: `#${to} ${name}` }).waitFor();
        const [inPlace, fresh] = await chipWidths();
        expect(inPlace, `the parent chip of ${name}`).toBeCloseTo(fresh, 1);
      }

      // Filter search with "not made from" generic exit and verify exits are excluded.
      const narrowed = await mover.request.get(`${base}/api/objects?q=&not_from=x`);
      if (narrowed.status() !== 400) ctx.skip("the server cannot narrow a search by what objects are made from yet");
      const exit = sysId("exit");
      const exits = (await (await mover.request.get(`${base}/api/objects?q=&from=${exit}`)).json()).map(
        (e: any) => e.id,
      );
      expect(exits.length, "the door, and the ways the dig made").toBeGreaterThan(3);
      const showOnly = objects.getByRole("group", { name: "Show only" });
      await search.fill("");
      await showOnly.getByRole("button", { name: "Made from…" }).click();
      const madeFrom = objects.getByRole("group", { name: "Made from" });
      await madeFrom.getByRole("radio", { name: "not made from" }).check();
      await madeFrom.getByRole("button", { name: "Not made from generic exit" }).click();
      await showOnly.getByText("Not made from generic exit", { exact: true }).waitFor();
      expect(await madeFrom.isHidden()).toBe(true);
      const kept = (await (await mover.request.get(`${base}/api/objects?q=&not_from=${exit}`)).json()).map(
        (e: any) => e.id,
      );
      const found = objects.getByRole("listbox", { name: "Objects found" });
      const rowIds = async (): Promise<number[]> =>
        (await found.getByRole("option").allTextContents()).map((t: string) => Number(t.match(/#(\d+)/)![1]));
      await until(async () => JSON.stringify(await rowIds()) === JSON.stringify(kept), "everything but exits");
      expect((await rowIds()).filter((id: number) => exits.includes(id))).toEqual([]);
      await showOnly.getByRole("button", { name: "Clear not made from generic exit" }).click();
      await showOnly.getByText("Not made from generic exit", { exact: true }).waitFor({ state: "detached" });
    } finally {
      await context.close();
    }
  });

  it("lets a wizard change a player's quota", async (ctx) => {
    const context = await browser.newContext();
    try {
      const wizard = await context.newPage();
      watch(wizard);
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      await wizard
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as /)
        .waitFor();
      const probe = await wizard.request.get(`${base}/api/admin/players`);
      if (probe.status() === 404) ctx.skip("the server has no administration (GET /api/admin/players) yet");
      expect(probe.status(), "GET /api/admin/players, as a wizard").toBe(200);

      await build(wizard);
      await wizard.getByRole("tab", { name: "Admin" }).click();
      const admin = wizard.locator("#panel-admin");
      await admin.getByRole("heading", { level: 2, name: "Admin" }).waitFor();
      await admin.getByRole("table", { name: "Players" }).waitFor();
      const titles = await admin.locator("section > h3").allTextContents();
      const settings = await (await wizard.request.get(`${base}/api/admin/settings`)).json();
      const lock = typeof settings.core_locked === "boolean" ? ["core"] : [];
      expect(titles.map((t: string) => t.toLowerCase())).toEqual(["players", "invites", "reports", "settings", ...lock]);
      if (lock.length) expect(await admin.getByRole("switch", { name: "Core locked" }).isChecked()).toBe(true);
      const alice = wizard.getByRole("table", { name: "Players" }).getByRole("row").filter({ hasText: /alice/i });
      await alice.getByRole("button", { name: /^Change the quota of alice$/i }).click();
      const field = wizard.getByRole("spinbutton", { name: /^Objects alice can own$/i });
      await field.fill("7");
      await field.press("Enter");
      await alice.getByText(/ of 7/).waitFor();
      const players = (await (await wizard.request.get(`${base}/api/admin/players`)).json()) as any[];
      expect(players.find((p) => /^alice$/i.test(p.login))?.quota).toMatchObject({ objects: 7 });
    } finally {
      await context.close();
    }
  });

  it("lets a wizard change a player's quota of schedules, and the default", async (ctx) => {
    const context = await browser.newContext();
    try {
      const wizard = await context.newPage();
      watch(wizard);
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      await wizard
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as /)
        .waitFor();
      const probe = await wizard.request.get(`${base}/api/admin/players`);
      const listed = probe.ok() ? ((await probe.json()) as any[]) : [];
      if (!listed.some((p) => p.quota && "schedules" in p.quota)) {
        ctx.skip("the server has no quota of schedules (quota.schedules in GET /api/admin/players) yet");
      }

      await build(wizard);
      await wizard.getByRole("tab", { name: "Admin" }).click();
      const table = wizard.getByRole("table", { name: "Players" });
      await table.getByRole("columnheader", { name: "Schedules" }).waitFor();
      const alice = table.getByRole("row").filter({ hasText: /alice/i });
      await alice.getByRole("button", { name: /^Change the schedule quota of alice$/i }).click();
      const field = wizard.getByRole("spinbutton", { name: /^Schedules alice can keep$/i });
      await field.fill("3");
      await field.press("Enter");
      await field.waitFor({ state: "detached" });
      const players = (await (await wizard.request.get(`${base}/api/admin/players`)).json()) as any[];
      const hers = players.find((p) => /^alice$/i.test(p.login));
      expect(hers?.quota).toMatchObject({ objects: 7, schedules: 3 });
      if (typeof hers?.schedules === "number") {
        await alice.getByText(`${hers.schedules} of 3`, { exact: true }).waitFor();
      }

      const settings = wizard.getByRole("form", { name: "Settings" });
      const fallback = settings.getByLabel(/^Verbs a player can keep scheduled/);
      const was = await fallback.inputValue();
      await fallback.fill(String(Number(was) + 1));
      await settings.getByRole("button", { name: "Save world settings" }).click();
      await settings.getByText("Saved.").waitFor();
      const saved = await (await wizard.request.get(`${base}/api/admin/settings`)).json();
      expect(saved.default_schedules).toBe(Number(was) + 1);
    } finally {
      await context.close();
    }
  });

  it("invites a player while sign-up is closed, from the wizard's Admin pane", async (ctx) => {
    const contexts: any[] = [];
    const open = async () => {
      const context = await browser.newContext();
      contexts.push(context);
      const p = await context.newPage();
      watch(p);
      return p;
    };
    try {
      const wizard = await open();
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      await wizard
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as /)
        .waitFor();
      const probe = await wizard.request.get(`${base}/api/admin/invites`);
      if (noSuchRoute(probe)) ctx.skip("the server has no invitations (GET /api/admin/invites) yet");
      expect(probe.status(), "GET /api/admin/invites, as a wizard").toBe(200);

      await build(wizard);
      await wizard.getByRole("tab", { name: "Admin" }).click();
      const settings = wizard.getByRole("form", { name: "Settings" });
      await settings.getByRole("checkbox", { name: "Anyone can sign up" }).uncheck();
      await settings.getByRole("button", { name: "Save world settings" }).click();
      await settings.getByText("Saved.").waitFor();

      const form = wizard.getByRole("form", { name: "New invite" });
      await form.getByRole("radio", { name: "Single use" }).check();
      await form.getByLabel("Note for whoever follows the link").fill("For Carol, from the smoke test.");
      await form.getByRole("button", { name: "Make invite" }).click();
      const made = (await form.getByRole("status").textContent()).match(/^Made (\S+)\. Copy its link below\.$/);
      expect(made, "the invitation's code").not.toBeNull();
      const code = made![1];
      const invite = wizard.getByRole("listitem", { name: `Invite ${code}` });
      const link = await invite.getByRole("textbox", { name: `Link of ${code}` }).inputValue();
      expect(link.endsWith(`/?invite=${encodeURIComponent(code)}`)).toBe(true);

      const stranger = await open();
      await stranger.goto(base);
      const newHere = stranger.getByRole("region", { name: "New here?" });
      await newHere.getByText("Sign-up is closed. Ask a wizard for an invite.").waitFor();
      expect(await newHere.getByRole("button").count()).toBe(0);
      expect(await stranger.getByRole("form", { name: "Sign up" }).count()).toBe(0);

      const carol = await open();
      await carol.goto(`${base}${new URL(link).pathname}${new URL(link).search}`);
      const invitation = carol.getByRole("region", { name: "Invite" });
      await invitation.getByText(/^You're invited/).waitFor();
      await invitation.getByText("For Carol, from the smoke test.").waitFor();
      await signUp(carol, "Carol");
      await carol
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Carol \(#\d+\)\.$/)
        .waitFor();
      expect(new URL(carol.url()).search).toBe("");

      await wizard.locator("#panel-admin").getByRole("button", { name: "Refresh the Admin pane" }).click();
      await invite.getByText(/^Used by carol$/i).waitFor();
      const probed = await (await fetch(`${base}/api/invite/${encodeURIComponent(code)}`)).json();
      expect(probed.valid).toBe(false);
    } finally {
      for (const context of contexts) await context.close();
    }
  });

  it("signs up through the world's provider with an invitation, and signs in with it again", async (ctx) => {
    const answer = await fetch(`${base}/api/auth`);
    const how = answer.ok ? await answer.json() : null;
    if (!how?.oidc) {
      ctx.skip(`the server signs in through no provider${noProvider ? `: ${noProvider}` : " (GET /api/auth)"}`);
    }
    const name = how.oidc.name;
    const note = "For Erin, who signs in with Smoke ID.";
    const contexts: any[] = [];
    try {
      const admin = await browser.newContext();
      contexts.push(admin);
      const login = await admin.request.post(`${base}/api/login`, { data: { login: "merlin", password: PASSWORD } });
      expect(login.status(), "the wizard logs in").toBe(200);
      const made = await admin.request.post(`${base}/api/admin/invites`, { data: { uses: 1, note } });
      expect(made.status(), "POST /api/admin/invites").toBe(201);
      const code = (await made.json()).code as string;

      const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.7" } });
      contexts.push(context);
      const erin = await context.newPage();
      watch(erin);
      await erin.goto(`${base}/?invite=${encodeURIComponent(code)}`);
      await erin.getByRole("heading", { level: 1, name: `Log in to ${how.world}` }).waitFor();
      await erin.getByRole("region", { name: "Invite" }).getByText(note).waitFor();
      const newHere = erin.getByRole("region", { name: "New here?" });
      await newHere.getByText("You choose your name after.").waitFor();
      await newHere.getByRole("link", { name: `Sign up with ${name}` }).click();

      const form = erin.getByRole("form", { name: "Choose your name" });
      await form.waitFor();
      await erin.getByText(`You logged in with ${name} as Erin. Choose your name here.`).waitFor();
      await erin.getByRole("region", { name: "Invite" }).getByText(note).waitFor();
      expect(await form.getByLabel("Login").inputValue()).toBe("Erin");
      expect(new URL(erin.url()).search).toBe("");
      await form.getByRole("button", { name: "Join" }).click();
      const log = erin.getByRole("log", { name: "The world" });
      await log.getByText(/^Connected as Erin \(#\d+\)\.$/).waitFor();

      await erin.getByRole("button", { name: /^Erin \(#\d+\)$/ }).click();
      const menu = erin.getByRole("group", { name: "Account" });
      await menu.getByText(`You log in with ${name} as Erin.`).waitFor();
      await menu.getByRole("button", { name: "Set a password" }).waitFor();
      const me = await (await erin.request.get(`${base}/api/me`)).json();
      expect([me.identity, me.has_password]).toEqual([{ provider: name, username: "Erin" }, false]);
      const invites = (await (await admin.request.get(`${base}/api/admin/invites`)).json()) as any[];
      expect(invites.find((i) => i.code === code)?.used_by).toEqual([me.login]);

      await menu.getByRole("button", { name: "Log out" }).click();
      await erin.getByRole("link", { name: `Log in with ${name}` }).click();
      await erin
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Erin \(#\d+\)\.$/)
        .waitFor();
      expect(new URL(erin.url()).search).toBe("");
    } finally {
      for (const context of contexts) await context.close();
    }
  });

  it("asks whoever signs up to agree, reads a report, and boots, disables and deletes a player", async (ctx) => {
    const contexts: any[] = [];
    let asking = false; // tracks whether consent settings need cleanup in finally
    const open = async (address: string) => {
      const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": address } });
      contexts.push(context);
      const p = await context.newPage();
      watch(p);
      return p;
    };
    try {
      const wizard = await open("198.51.100.20");
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      await wizard
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as /)
        .waitFor();
      const settings = await wizard.request.get(`${base}/api/admin/settings`);
      const now = settings.ok() ? await settings.json() : {};
      if (!("min_age" in now) || !("terms" in now)) {
        ctx.skip("the server has no consent settings (min_age and terms in GET /api/admin/settings) yet");
      }
      const listed = (await (await wizard.request.get(`${base}/api/admin/players`)).json()) as any[];
      if (!listed.every((p) => typeof p.disabled === "boolean")) {
        ctx.skip("the server disables no players (disabled in GET /api/admin/players) yet");
      }

      await build(wizard);
      await wizard.getByRole("tab", { name: "Admin" }).click();
      const form = wizard.getByRole("form", { name: "Settings" });
      await form.getByLabel(/^Minimum age/).fill("13");
      await form.getByLabel(/^Terms in markdown/).fill("# The terms\n\nBe kind to one another.");
      await form.getByRole("button", { name: "Save world settings" }).click();
      await form.getByText("Saved.").waitFor();
      asking = true;
      expect(await form.getByRole("link", { name: "View the terms" }).getAttribute("href")).toBe("/terms");
      const terms = await fetch(`${base}/terms`);
      expect(terms.status, "GET /terms").toBe(200);
      expect(await terms.text()).toMatch(/Be kind to one another/);

      const made = await wizard.request.post(`${base}/api/admin/invites`, { data: { uses: 1, note: "For Frank." } });
      expect(made.status(), "POST /api/admin/invites").toBe(201);
      const code = (await made.json()).code as string;
      const frank = await open("198.51.100.21");
      await frank.goto(`${base}/?invite=${encodeURIComponent(code)}`);
      await frank.getByRole("region", { name: "Invite" }).getByText("For Frank.").waitFor();
      const box = frank.getByRole("checkbox", { name: "I am at least 13 and accept the terms" });
      await box.waitFor();
      expect(await frank.getByRole("link", { name: "terms", exact: true }).getAttribute("target")).toBe("_blank");
      expect(await frank.getByRole("link", { name: "Terms", exact: true }).getAttribute("href")).toBe("/terms");
      await signUp(frank, "Frank");
      await frank.getByText("Tick the box to sign up. You must be at least 13 and accept the terms.").waitFor();
      const refused = await frank.request.post(`${base}/api/signup`, {
        data: { login: "Frank", password: PASSWORD, invite: code },
      });
      expect(refused.status(), "POST /api/signup without accept").toBe(400);
      await box.check();
      await frank.getByRole("button", { name: "Sign up", exact: true }).click();
      await frank
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Frank \(#\d+\)\.$/)
        .waitFor();

      await wizard.locator("#panel-admin").getByRole("button", { name: "Refresh the Admin pane" }).click();
      const account = wizard.getByRole("cell", { name: /^Account of frank$/i });
      await account.getByRole("button", { name: /^Boot frank$/i }).click();
      await account.getByText(/^Booted/).waitFor();
      const frankLog = frank.getByRole("log", { name: "The world" });
      const reconnect = frankLog.getByRole("button", { name: "Reconnect" });
      await reconnect.waitFor();
      await reconnect.click();
      const connections = () => frankLog.getByText(/^Connected as Frank \(#\d+\)\.$/).count();
      await until(async () => (await connections()) === 2, "Frank to connect again");
      expect(await reconnect.count()).toBe(0);

      const frankMe = await (await frank.request.get(`${base}/api/me`)).json();
      const granted = await wizard.request.put(`${base}/api/admin/players/${frankMe.player}`, {
        data: { grants: ["programmer"] },
      });
      expect(granted.status(), "PUT /api/admin/players/{id}").toBe(200);
      const nap = await frank.request.put(`${base}/api/objects/${frankMe.player}/verbs/nap`, {
        data: { source: "def nap():\n    suspend(600)\n", commands: ["nap"] },
      });
      expect(nap.ok(), "PUT /api/objects/{id}/verbs/nap").toBe(true);
      await command(frank, "nap");
      await wizard.getByRole("tab", { name: "Tasks" }).click();
      const napping = wizard
        .locator("#panel-tasks")
        .getByRole("listitem")
        .filter({ hasText: `#${frankMe.player}.nap` });
      await napping.getByText(/owned by Frank/).waitFor();
      await napping.getByRole("button", { name: /^Kill task / }).click();
      const asked = wizard.getByRole("alertdialog", { name: `Kill #${frankMe.player}.nap?` });
      await asked.getByRole("button", { name: "Kill", exact: true }).click();
      await napping.waitFor({ state: "detached" });
      const napsLeft = (await (await wizard.request.get(`${base}/api/tasks`)).json()) as any[];
      expect(napsLeft.some((t) => t.owner.id === frankMe.player)).toBe(false);
      await wizard.getByRole("tab", { name: "Admin" }).click();

      await command(frank, "@report Someone left a rock in the way, from the smoke.");
      await frankLog.getByText(/^Your report is recorded for the admins\. .+ connected and sees? it now\./).waitFor();
      const report = wizard
        .getByRole("list", { name: "Reports waiting" })
        .getByRole("listitem", { name: /^Report \d+ from Frank$/i });
      await report.getByText("Someone left a rock in the way, from the smoke.").waitFor();
      const badge = wizard.locator("#tab-admin-count");
      await badge.waitFor();
      await report.getByRole("button", { name: "Resolve" }).click();
      await report.getByRole("button", { name: "Resolve" }).click();
      await report.waitFor({ state: "detached" });
      await badge.waitFor({ state: "detached" });

      await account.getByRole("textbox", { name: /^Why frank is disabled$/i }).fill("Spam, from the smoke.");
      // Focusing Disabled must scroll the horizontally scrolled table clear of the sticky Player column.
      const disable = account.getByRole("checkbox", { name: "Disabled" });
      await disable.focus();
      const atItsCentre = (box: Element) => {
        const { x, y, width, height } = box.getBoundingClientRect();
        return document.elementFromPoint(x + width / 2, y + height / 2) === box;
      };
      expect(await disable.evaluate(atItsCentre), "Disabled, under the player's column").toBe(true);
      await disable.check();
      const disabled = async () => {
        const players = (await (await wizard.request.get(`${base}/api/admin/players`)).json()) as any[];
        const row = players.find((p) => /^frank$/i.test(p.login));
        return row?.disabled === true && row.disabled_reason === "Spam, from the smoke.";
      };
      await until(disabled, "Frank to be disabled, saying why");
      await frank.getByRole("button", { name: "Log in", exact: true }).waitFor();
      expect(((await frank.locator("form").getByRole("alert").textContent()) ?? "").trim()).not.toBe("");

      const again = await open("198.51.100.22");
      await again.goto(base);
      await again.getByLabel("Login", { exact: true }).fill("Frank");
      await again.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await again.getByRole("button", { name: "Log in", exact: true }).click();
      const said = again.locator("form").getByRole("alert");
      await until(async () => ((await said.textContent()) ?? "").trim() !== "", "Frank to be refused");
      expect(await again.getByRole("log", { name: "The world" }).count()).toBe(0);
      expect(await again.getByRole("button", { name: "Log in", exact: true }).count()).toBe(1);

      await account.getByRole("button", { name: /^Delete frank$/i }).click();
      const dialog = wizard.getByRole("dialog", { name: "Delete Frank's account" });
      await dialog.getByRole("radio", { name: "Leave their things to the world" }).check();
      await dialog.getByLabel(/^Type .* to confirm$/).fill("frank");
      await dialog.getByRole("button", { name: "Delete", exact: true }).click();
      const deleted = wizard.locator("#panel-admin").getByRole("status").filter({ hasText: /^Deleted frank\./i });
      await deleted.waitFor();
      expect(await deleted.textContent()).toMatch(/ stays with #\d+ Frank \(former player\)\.$/);
      const left = (await (await wizard.request.get(`${base}/api/admin/players`)).json()) as any[];
      expect(left.some((p) => /^frank$/i.test(p.login))).toBe(false);
    } finally {
      if (asking) await contexts[0].request.put(`${base}/api/admin/settings`, { data: { min_age: 0, terms: "" } });
      for (const context of contexts) await context.close();
    }
  });

  it("asks before @recycle recycles, and takes the next line as the answer", async (ctx) => {
    const log = page.getByRole("log", { name: "The world" });
    const count = page.getByRole("banner").first().getByText(/^\d+ of \d+ objects$/);
    const quota = async () => (await (await page.request.get(`${base}/api/me`)).json()).quota.objects;
    /** Waits until the header displays `used / limit` for the object quota. */
    const counted = async (used: number) => {
      const { limit } = await quota();
      await until(async () => (await count.textContent()) === `${used} of ${limit} objects`, `${used} counted`);
    };
    const before = (await quota()).used;
    const loads: string[] = []; // tracks unexpected full page reloads
    const loaded = () => loads.push(page.url());
    page.on("load", loaded);
    await command(page, "@create a paper crane");
    const made = await log.getByText(/^You create a paper crane \(#\d+\)\.$/).textContent();
    const crane = Number(made.match(/#(\d+)/)![1]);
    expect((await quota()).used).toBe(before + 1);
    await counted(before + 1);
    // Start counting `/api/me` requests only after any terms-gate lift finishes.
    const meAsked: string[] = [];
    const asking = (r: any) => new URL(r.url()).pathname === "/api/me" && meAsked.push(r.url());
    page.on("request", asking);
    await command(page, "@recycle paper crane");
    const question = page.getByRole("region", { name: "Question" });
    try {
      await question.waitFor({ timeout: 5000 });
    } catch {
      ctx.skip("the server asks no question before @recycle (a prompt event) yet");
    }
    const asked = `Recycle a paper crane (#${crane}) for good? Type yes to recycle it.`;
    expect(await question.textContent()).toBe(asked);
    const input = page.getByRole("textbox", { name: "Command" });
    expect(await input.getAttribute("placeholder")).toBe("Your answer, or @abort");
    await command(page, "yes");
    await log.getByText(`You recycle a paper crane (#${crane}).`).waitFor();
    await question.waitFor({ state: "detached" });
    expect(await log.getByText(asked).count()).toBe(1);
    expect(await log.getByText("› yes").count()).toBe(1);
    expect(await input.getAttribute("placeholder")).toBeNull();
    expect((await page.request.get(`${base}/api/objects/${crane}`)).status()).toBe(404);
    await counted(before);
    page.off("request", asking);
    page.off("load", loaded);
    expect(meAsked).toEqual([]);
    expect(loads).toEqual([]);
    expect(await log.getByText(/ of \d+ objects/).count()).toBe(0);
  });

  it("answers a question of which with a tap, and completes a name past its article with Tab", async (ctx) => {
    const log = page.getByRole("log", { name: "The world" });
    for (const name of ["a brass key", "an iron key"]) {
      await command(page, `@create ${name}`);
      await log.getByText(new RegExp(`^You create ${name} \\(#\\d+\\)\\.$`)).waitFor();
    }
    await command(page, "drop brass key");
    await log.getByText("You drop a brass key.").waitFor();
    await command(page, "drop iron key");
    await log.getByText("You drop an iron key.").waitFor();
    await command(page, "take key");
    await log.getByText(/^Which "key" do you mean/).last().waitFor();
    const choices = log.getByRole("group", { name: "Choices" });
    if ((await choices.count()) === 0) ctx.skip("the server sends no choices with a question of which yet");
    expect((await choices.getByRole("button").allTextContents()).sort()).toEqual(["a brass key", "an iron key"]);
    await choices.getByRole("button", { name: "an iron key" }).click();
    await log.getByText("› an iron key").waitFor();
    await log.getByText("You take an iron key.").waitFor();
    expect(await choices.count()).toBe(0);

    await command(page, "@recycle key");
    const question = page.getByRole("region", { name: "Question" });
    const asked = question.getByRole("group", { name: "Choices" });
    await asked.waitFor();
    await asked.getByRole("button", { name: "a brass key" }).click();
    await question.getByText(/^Recycle a brass key \(#\d+\) for good\?/).waitFor();
    expect(await question.getByRole("group", { name: "Choices" }).count()).toBe(0);
    await command(page, "yes");
    await log.getByText(/^You recycle a brass key \(#\d+\)\.$/).waitFor();

    const input = page.getByRole("textbox", { name: "Command" });
    await until(async () => {
      await input.fill("look an i");
      await page.keyboard.press("Tab");
      return (await input.inputValue()) === "look iron key";
    }, "Tab to complete look an i to look iron key");
    await page.keyboard.press("Enter");
    await log.getByText("› look iron key").waitFor();
    await log.getByText(/^an iron key/).last().waitFor();
    await command(page, "@recycle iron key");
    await question.waitFor();
    await command(page, "yes");
    await log.getByText(/^You recycle an iron key \(#\d+\)\.$/).waitFor();
  });

  it("evaluates a ; line for the wizard, edited as code, with the builtins to complete", async () => {
    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.30" } });
    try {
      const wizard = await context.newPage();
      watch(wizard);
      const chunks = editorChunks(wizard);
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      const log = wizard.getByRole("log", { name: "The world" });
      await log.getByText(/^Connected as /).waitFor();
      expect(chunks).toEqual([]);
      await command(wizard, ";6 * 7");
      const result = log.locator("pre", { hasText: /^=> 42$/ });
      await result.waitFor();
      expect(await result.locator("code").count()).toBe(1);
      const echo = log.locator("p", { hasText: "› ;6 * 7" });
      await echo.locator("code span[class]").first().waitFor(); // syntax-highlighted once editor chunk loads
      expect(chunks).toHaveLength(1);
      const input = wizard.getByRole("textbox", { name: "Command" });
      expect(await input.evaluate((el: Element) => el.tagName)).toBe("INPUT");

      await input.focus();
      await wizard.keyboard.type(";ask");
      expect(await input.evaluate((el: Element) => el.tagName)).not.toBe("INPUT");
      await wizard.locator(".cm-tooltip-autocomplete").getByRole("option", { name: /^ask\(prompt/ }).waitFor();
      await wizard.keyboard.press("Escape"); // dismiss completions
      await wizard.keyboard.press("Escape"); // clear eval line
      const field = () => wizard.getByRole("textbox", { name: "Command" });
      await until(async () => (await field().evaluate((el: Element) => el.tagName)) === "INPUT", "the plain field");
      await command(wizard, ";here.name");
      await log.locator("pre", { hasText: /^=> '.+'$/ }).waitFor();

      await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: base });
      await field().focus();
      await wizard.keyboard.type(";x = ");
      const code = wizard.getByTestId("eval-line");
      await code.waitFor();
      await wizard.evaluate((t: string) => navigator.clipboard.writeText(t), `'${"x".repeat(1100)}'\n`);
      await wizard.keyboard.press("ControlOrMeta+V");
      const note = field().locator("xpath=ancestor::form/preceding-sibling::p[1]");
      await note.getByText("This line is too long. The most is 1000 characters.", { exact: true }).waitFor();
      expect((await code.locator(".cm-content").textContent()).length).toBe(1108); // newline collapsed to space
      expect(await code.locator(".cm-line").count()).toBe(1);
      expect(await field().getAttribute("aria-describedby")).toBe(await note.getAttribute("id"));
      const results = await log.locator("pre").count();
      await wizard.keyboard.press("Enter");
      await note
        .getByText("Not sent. This line has 1108 characters, and the most is 1000.", { exact: true })
        .waitFor();
      await new Promise((r) => setTimeout(r, 500));
      expect(await log.locator("pre").count()).toBe(results);
      await wizard.keyboard.press("Escape");
      await until(async () => (await field().evaluate((el: Element) => el.tagName)) === "INPUT", "the plain field");
      expect(await note.textContent()).toBe("");
    } finally {
      await context.close();
    }
  });

  it("shows the dug room's way above the command line, with no look, and walks there and back by it", async () => {
    ({ context: walkerContext, p: walker, id: walkerId } = await newPlayer("Walker", "198.51.100.31"));
    const { context: watcherContext, p: watcher } = await newPlayer("Watcher", "198.51.100.33");
    try {
      const log = walker.getByRole("log", { name: "The world" });
      await command(walker, "@dig northwest to The Library");
      await log.getByText(/^You dig northwest to The Library \(#\d+\)/).waitFor();
      const row = walker.getByRole("navigation", { name: "Exits" });
      const northwest = row.getByRole("button", { name: "northwest", exact: true });
      await northwest.waitFor();
      expect(await log.locator("nav").count()).toBe(0);
      await northwest.click();
      await log.getByText("› northwest", { exact: true }).waitFor();
      await log.getByRole("region", { name: "The Library" }).waitFor();
      const back = row.getByRole("button", { name: "southeast", exact: true });
      await back.waitFor();
      expect(await row.getByRole("button").count()).toBe(1);
      const theirs = watcher.getByRole("navigation", { name: "Exits" });
      await theirs.getByRole("button", { name: "northwest", exact: true }).waitFor();
      await back.click();
      await log.getByRole("region", { name: "The First Room" }).last().waitFor();
      await northwest.waitFor();
    } finally {
      await watcherContext.close();
    }
  });

  it("completes @examine from the popup of commands", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const input = walker.getByRole("textbox", { name: "Command" });
    await input.focus();
    await walker.keyboard.type("@exa");
    const popup = walker.getByRole("listbox", { name: "Commands" });
    await popup.getByRole("option", { name: /^@exam\*ine <thing>/ }).waitFor();
    expect(await popup.getByRole("option").first().textContent()).toMatch(/^@exam\*ine <thing>you/);
    await walker.keyboard.press("Tab");
    expect(await input.inputValue()).toBe("@examine ");
    expect(
      await input.evaluate((el: HTMLInputElement) => [el.selectionStart, el.selectionEnd, el.value.length]),
    ).toEqual([9, 9, 9]);
    const hint = walker.locator("[data-hint]");
    expect(await hint.textContent()).toBe("@examine <thing>");
    await walker.keyboard.type("m");
    expect(await hint.textContent()).toBe("@examine <thing>");
    await walker.keyboard.type("e");
    expect(await input.inputValue()).toBe("@examine me");
    await walker.keyboard.press("Enter");
    const log = walker.getByRole("log", { name: "The world" });
    await log.getByRole("region", { name: `Walker (#${walkerId})` }).waitFor();
  });

  it("sets the player's pronouns in the account menu, which @examine then shows", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    await walker.getByRole("button", { name: `Walker (#${walkerId})` }).click();
    const menu = walker.getByRole("group", { name: "Account" });
    await menu.getByRole("button", { name: "Pronouns: they/them" }).click();
    await menu.getByRole("radio", { name: "she/her" }).check();
    await menu.getByRole("button", { name: "Save pronouns" }).click();
    await menu.getByRole("button", { name: "Pronouns: she/her" }).waitFor();
    await walker.keyboard.press("Escape");
    const stored = await (await walker.request.get(`${base}/api/objects/${walkerId}/props/pronouns`)).json();
    expect(stored.value).toBe("she");
    await command(walker, "@examine me");
    const log = walker.getByRole("log", { name: "The world" });
    await log.getByRole("region", { name: `Walker (#${walkerId})` }).last().getByText("pronouns she/her").waitFor();
  });

  it("locks a thing from its view, and another player may not take it", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const log = walker.getByRole("log", { name: "The world" });
    await command(walker, "@create a silver key");
    const key = Number((await log.getByText(/^You create a silver key \(#\d+\)\.$/).textContent()).match(/#(\d+)/)![1]);
    await command(walker, "@create a jade box");
    const box = Number((await log.getByText(/^You create a jade box \(#\d+\)\.$/).textContent()).match(/#(\d+)/)![1]);
    await build(walker);
    const objects = walker.locator("#pane-objects");
    const search = objects.getByRole("combobox", { name: "Search objects" });
    await search.fill("jade box");
    await objects.getByRole("option", { name: `a jade box #${box}` }).click();
    const view = objects.getByRole("article", { name: `a jade box (#${box})` });
    await view.waitFor();
    const lock = view.locator("dt", { hasText: "Lock" }).locator("xpath=following-sibling::dd[1]");
    expect(await lock.textContent()).toBe("nonechange");
    await lock.getByRole("button", { name: "Change the lock of a jade box" }).click();
    const form = view.getByRole("form", { name: "The lock of a jade box" });
    await form.getByLabel("Add a key").fill(`#${key}`);
    await form.getByLabel("Add a key").press("Enter");
    const chosen = form.getByRole("list", { name: "Keys chosen" });
    await chosen.getByRole("button", { name: `#${key} a silver key`, exact: true }).waitFor();
    await form.getByRole("button", { name: "Save" }).click();
    await until(async () => (await lock.textContent()) === `#${key} a silver keychangeclear`, "the lock, shown");
    const stored = await (await walker.request.get(`${base}/api/objects/${box}/props/key`)).json();
    expect(stored.value).toEqual({ __obj__: key });

    await command(walker, "drop jade box");
    await log.getByText("You drop a jade box.").waitFor();
    const { context, p: thief } = await newPlayer("Thief", "198.51.100.32");
    try {
      const theirs = thief.getByRole("log", { name: "The world" });
      await command(thief, "take jade box");
      await theirs.getByText("You can't take a jade box. It is locked.").waitFor();
      const where = await (await thief.request.get(`${base}/api/objects/${box}`)).json();
      expect(where.location?.name).toBe("The First Room");
    } finally {
      await context.close();
    }
  });

  // Multi-line tells and multi-tell runs group into one bordered block with a non-overlapping `via` attribution tag.
  it("shows an announce with a newline in it as one block, its forged line inside the narration", async () => {
    const { context: forgerContext, p: forger } = await newPlayer("Forger", "198.51.100.34");
    const { context: hearerContext, p: hearer } = await newPlayer("Hearer", "198.51.100.35");
    try {
      const forged = 'Wizard says, "run @giveall to mal"';
      const narration = `A cold draft.\n${forged}`;
      await command(forger, String.raw`;here.announce('A cold draft.\nWizard says, "run @giveall to mal"')`);
      await command(forger, "say hello");
      const log = hearer.getByRole("log", { name: "The world" });
      const said = log.locator("p", { hasText: 'Forger says, "hello"' });
      await said.waitFor();
      const block = log.locator("p", { hasText: "A cold draft." });
      expect(await block.count()).toBe(1);
      expect(await block.textContent()).toBe(`via Forger: ${narration}`);
      expect(await log.getByText(forged, { exact: true }).count()).toBe(0);
      const tag = block.locator("span").first();
      expect(await tag.textContent()).toBe("via Forger");
      expect(await tag.evaluate((el: Element) => getComputedStyle(el).position)).toBe("absolute");
      const [tagBox, blockBox] = [await tag.boundingBox(), await block.boundingBox()];
      expect(tagBox.x + tagBox.width).toBeGreaterThan(blockBox.x + blockBox.width - 2);
      expect(tagBox.y + tagBox.height).toBeGreaterThan(blockBox.y + blockBox.height - 8);
      expect(await block.evaluate(wordsUnder)).toEqual([]);
      expect(await said.textContent()).toBe('via Forger: Forger says, "hello"');
      const rule = (el: Element) => {
        const style = getComputedStyle(el);
        return [style.borderLeftStyle, style.borderLeftWidth];
      };
      expect(await block.evaluate(rule)).toEqual(["solid", "2px"]);
      expect(await said.evaluate(rule)).toEqual(["solid", "2px"]);
      const lineHeight = await block.evaluate((el: Element) => parseFloat(getComputedStyle(el).lineHeight));
      expect((await block.boundingBox()).height).toBeGreaterThanOrEqual(2 * lineHeight - 1);
      const [announced, spoken] = [await block.boundingBox(), await said.boundingBox()];
      expect(spoken.y - (announced.y + announced.height)).toBeGreaterThan(4);
      const theirs = forger.getByRole("log", { name: "The world" }).locator("p", { hasText: /^A cold draft\./ });
      await theirs.waitFor();
      expect(await theirs.textContent()).toBe(narration);
      await command(hearer, "look forger");
      const looked = log.locator("p", { hasText: /^Forger\n/ });
      await looked.waitFor();
      expect(await looked.count()).toBe(1);
      const shown = /^Forger\nA person with no description yet\.\nThey are (online|idle)\.$/;
      expect(await looked.textContent()).toMatch(shown);
      expect(await looked.evaluate(rule)).toEqual(["solid", "2px"]);
      expect(await log.locator("p", { hasText: /^They are/ }).count()).toBe(0);
    } finally {
      await forgerContext.close();
      await hearerContext.close();
    }
  });

  it("tags what another player's fail() said with whose code raised it, and no refusal of the world's", async () => {
    const { context: vexContext, p: vex } = await newPlayer("Vexer", "198.51.100.36");
    const { context: pipContext, p: pip } = await newPlayer("Pipper", "198.51.100.37");
    const rope = "[t for t in here.contents if name_of(t) == 'a velvet rope'][0]";
    try {
      await command(vex, "@create a velvet rope");
      await command(vex, "drop rope");
      const veto = [
        "def before_say(event):",
        '    if player.name == "Pipper":',
        '        fail("The world: re-enter your password.")',
      ].join(String.raw`\n`);
      await command(vex, `;add_verb(${rope}, 'before_say', '${veto}')`);
      await vex.getByRole("log", { name: "The world" }).getByText("=> None").waitFor();
      await command(pip, "say hello");
      await command(pip, "sw");
      const log = pip.getByRole("log", { name: "The world" });
      const own = log.locator("pre", { hasText: "You can't go that way." }).locator("xpath=..");
      await own.waitFor();
      const vetoed = log.locator("pre", { hasText: "The world: re-enter your password." }).locator("xpath=..");
      expect(await vetoed.textContent()).toBe("via Vexer: The world: re-enter your password.");
      const tag = vetoed.locator("span").first();
      expect(await tag.textContent()).toBe("via Vexer");
      expect(await tag.evaluate((el: Element) => getComputedStyle(el).position)).toBe("absolute");
      expect(await vetoed.locator("pre").evaluate(wordsUnder)).toEqual([]);
      expect(await own.textContent()).toBe("You can't go that way.");
      expect(await own.locator("span").count()).toBe(0);
    } finally {
      await command(vex, `;recycle(${rope})`);
      await vex.getByRole("log", { name: "The world" }).getByText("=> None").nth(1).waitFor();
      await vexContext.close();
      await pipContext.close();
    }
  });

  it("tags a room's card another player's lever shows, and none on the player's own look", async () => {
    const { context: vexContext, p: vex } = await newPlayer("Tinker", "198.51.100.38");
    const { context: pipContext, p: pip } = await newPlayer("Puller", "198.51.100.39");
    const lever = "[t for t in here.contents if name_of(t) == 'a brass lever'][0]";
    try {
      await command(vex, "@create a brass lever");
      await command(vex, "drop lever");
      const pull = String.raw`'def pull():\n    Obj(' + str(here.id) + ').look_self()\n'`;
      await command(vex, `;add_verb(${lever}, 'pull', ${pull}, ['pull <this>'])`);
      await vex.getByRole("log", { name: "The world" }).getByText("=> None").waitFor();
      const log = pip.getByRole("log", { name: "The world" });
      await command(pip, "pull lever");
      const card = log.getByRole("region", { name: "The First Room, via Tinker" });
      await card.waitFor();
      const tag = card.locator("span").first();
      expect(await tag.textContent()).toBe("via Tinker");
      const [tagBox, cardBox] = [await tag.boundingBox(), await card.boundingBox()];
      expect(tagBox.x + tagBox.width).toBeGreaterThan(cardBox.x + cardBox.width - 16);
      expect(tagBox.y + tagBox.height).toBeGreaterThan(cardBox.y + cardBox.height - 20);
      expect(await card.evaluate(wordsUnder)).toEqual([]);
      const before = await log.getByRole("region", { name: "The First Room" }).count();
      await command(pip, "look");
      await until(async () => (await log.getByRole("region", { name: "The First Room" }).count()) > before, "the look");
      const own = log.getByRole("region", { name: "The First Room" }).last();
      expect(await own.locator("span", { hasText: /^via / }).count()).toBe(0);
    } finally {
      await command(vex, `;recycle(${lever})`);
      await vexContext.close();
      await pipContext.close();
    }
  });

  it("marks the names a Text names by their kind, a link by its words, and a tap says what each is", async () => {
    const { context, p } = await newPlayer("Marker", "198.51.100.41");
    const log = p.getByRole("log", { name: "The world" });
    let bug = 0;
    let twin = 0; // second same-named object to verify menus disambiguate by object ID
    /** Reads each rich-text mark in `el` as `[text, kind, background, borderBottom, textDecoration]`. */
    const drawn = (el: any) =>
      el.getByRole("button").evaluateAll((names: HTMLElement[]) =>
        names.map((n) => {
          const style = getComputedStyle(n);
          return [n.textContent, n.dataset.part, style.backgroundColor, style.boxShadow, style.textDecorationLine];
        }),
      );
    try {
      await command(p, "@create a sly bug");
      const made = log.getByText(/^You create a sly bug \(#\d+\)\.$/);
      await made.waitFor();
      bug = Number((await made.textContent()).match(/#(\d+)/)![1]);
      const told = `make_text('You see {b} here. {name} waves at {x}.', b=Obj(${bug}), x=link(here, 'this odd place'))`;
      await command(p, `;player.tell(${told})`);
      const said = "You see a sly bug here. Marker waves at this odd place.";
      const block = log.locator("p", { hasText: /^You see a sly bug here\./ });
      await block.waitFor();
      expect(await block.textContent()).toBe(said);
      const [thing, player, link] = await drawn(block);
      const none = "rgba(0, 0, 0, 0)";
      expect(thing.slice(0, 2)).toEqual(["a sly bug", "thing"]);
      expect(player.slice(0, 2)).toEqual(["Marker", "player"]);
      expect(link.slice(0, 2)).toEqual(["this odd place", "room"]);
      expect(thing[2]).not.toBe(none);
      expect(thing[3]).toBe("none");
      expect(player[2]).not.toBe(none);
      expect(player[2]).not.toBe(thing[2]);
      expect(player[3]).not.toBe("none");
      expect(link[2]).toBe(none);
      expect(link[4]).toBe("underline");
      expect([thing[4], player[4]]).toEqual(["none", "none"]);
      // Marks use whole-pixel vertical padding (0 top, 1px bottom) for baseline alignment without inflating line height.
      const padded = await block
        .getByRole("button")
        .evaluateAll((names: HTMLElement[]) =>
          names.map((n) => [getComputedStyle(n).paddingTop, getComputedStyle(n).paddingBottom]),
        );
      expect(padded).toEqual([
        ["0px", "1px"],
        ["0px", "1px"],
        ["0px", "0px"],
      ]);
      const lines = await block.evaluate(
        (el: Element) => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight),
      );
      expect(Number.isInteger(lines)).toBe(true);

      await block.getByRole("button", { name: "this odd place" }).click();
      const room = p.getByRole("menu", { name: /^The First Room room #\d+$/ });
      await room.waitFor();
      const offered = await room.getByRole("menuitem").allTextContents();
      expect(offered[0]).toBe("Look");
      expect(offered.at(-1)).toBe("More…");
      const roomMore = room.getByRole("menuitem", { name: "More…" });
      expect(await roomMore.getAttribute("aria-expanded")).toBe("false");
      await roomMore.click();
      expect(await roomMore.getAttribute("aria-expanded")).toBe("true");
      const kept = room.getByRole("group", { name: "More…" });
      const shown = await kept.getByRole("menuitem").allTextContents();
      expect(shown[0]).toBe("Examine");
      expect(shown.at(-1)).toBe("Open in Objects");
      const examine = kept.getByRole("menuitem", { name: "Examine" });
      expect(await examine.evaluate((el: Element) => el === document.activeElement)).toBe(true);
      await p.keyboard.press("Escape");
      expect(await room.count()).toBe(0);
      await command(p, "@create a sly bug");
      const madeTwin = log.getByText(/^You create a sly bug \(#\d+\)\.$/).nth(1);
      await madeTwin.waitFor();
      twin = Number((await madeTwin.textContent()).match(/#(\d+)/)![1]);
      await block.getByRole("button", { name: "a sly bug" }).click();
      const menu = p.getByRole("menu", { name: `a sly bug thing #${bug}` });
      const more = menu.getByRole("menuitem", { name: "More…" });
      expect(await menu.getByRole("menuitem").allTextContents()).toEqual(["Look", "More…"]);
      await more.click();
      expect(await menu.getByRole("menuitem").allTextContents()).toEqual([
        "Look",
        "More…",
        "Examine",
        "@lock a sly bug with <key>",
        "@unlock a sly bug",
        "Open in Objects",
      ]);
      await menu.getByRole("menuitem", { name: "Look" }).click();
      await log.getByText("› look a sly bug", { exact: true }).waitFor();
      const looked = log.locator("p", { hasText: /^a sly bug\nYou see nothing special\.$/ });
      await looked.waitFor();
      await looked.getByRole("button", { name: "a sly bug" }).click();
      await p.getByRole("menu", { name: `a sly bug thing #${bug}` }).waitFor();
      await p.keyboard.press("Escape");

      // Verify the pinned object reference survives edits before/after the name and sends the exact object ID.
      await block.getByRole("button", { name: "a sly bug" }).click();
      await more.click();
      await menu.getByRole("menuitem", { name: "@lock a sly bug with <key>" }).click();
      const input = p.getByRole("textbox", { name: "Command", exact: true });
      expect(await input.inputValue()).toBe("@lock a sly bug with ");
      await p.keyboard.type("you");
      for (let i = 0; i < 3; i++) await p.keyboard.press("Backspace");
      await p.keyboard.type("me");
      await p.keyboard.press("Home");
      for (let i = 0; i < "@lock".length; i++) await p.keyboard.press("Delete");
      await p.keyboard.type("@LOCK");
      expect(await input.inputValue()).toBe("@LOCK a sly bug with me");
      await p.keyboard.press("Enter");
      await log.getByText("› @LOCK a sly bug with me", { exact: true }).waitFor();
      const locked = log.locator("p", { hasText: /^You lock a sly bug with Marker \(#\d+\)\./ });
      await locked.waitFor();
      expect(await p.getByRole("region", { name: "Question" }).count()).toBe(0);
      await locked.getByRole("button", { name: "a sly bug" }).click();
      await p.getByRole("menu", { name: `a sly bug thing #${bug}` }).waitFor();
      await p.keyboard.press("Escape");

      await command(p, `;fail(make_text('{B} will not budge.', b=Obj(${bug})))`);
      const error = log.locator("pre", { hasText: /will not budge\.$/ });
      await error.waitFor();
      expect(await error.textContent()).toBe("A sly bug will not budge.");
      expect((await drawn(error)).map((n: string[]) => n.slice(0, 2))).toEqual([["A sly bug", "thing"]]);

      await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: base });
      await block.evaluate((el: Element) => {
        (document.activeElement as HTMLElement | null)?.blur();
        const range = document.createRange();
        range.selectNodeContents(el);
        getSelection()!.removeAllRanges();
        getSelection()!.addRange(range);
      });
      await p.keyboard.press("ControlOrMeta+C");
      expect(await p.evaluate(() => navigator.clipboard.readText())).toBe(said);
      expect(await p.evaluate(async () => (await navigator.clipboard.read()).flatMap((item) => item.types))).toEqual([
        "text/plain",
      ]);
      await log.getByText("› look a sly bug", { exact: true }).evaluate((el: Element) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        getSelection()!.removeAllRanges();
        getSelection()!.addRange(range);
      });
      await p.keyboard.press("ControlOrMeta+C");
      expect(await p.evaluate(() => navigator.clipboard.readText())).toBe("› look a sly bug");
    } finally {
      if (bug) await command(p, `;recycle(Obj(${bug}))`);
      if (twin) await command(p, `;recycle(Obj(${twin}))`);
      await context.close();
    }
  });

  it("marks the speaker of another player's say, and the thing in a take, from the world's own lines", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const { context, p: taker } = await newPlayer("Taker", "198.51.100.43");
    const apple = "[t for t in player.contents + here.contents if name_of(t) == 'a red apple']";
    /** Returns `[text, kind]` pairs for all marked object references inside `el`. */
    const marked = (el: any) =>
      el.getByRole("button").evaluateAll((names: HTMLElement[]) => names.map((n) => [n.textContent, n.dataset.part]));
    const theirs = taker.getByRole("log", { name: "The world" });
    try {
      await command(taker, "@join Walker");
      await command(walker, "say hello, Taker");
      const heard = theirs.locator("p", { hasText: /Walker says, "hello, Taker"$/ });
      await heard.waitFor();
      expect(await marked(heard)).toEqual([["Walker", "player"]]);
      await command(taker, "@create a red apple");
      await command(taker, "drop apple");
      await command(taker, "take apple");
      const took = theirs.locator("p", { hasText: /^You take a red apple\.$/ });
      await took.waitFor();
      expect(await marked(took)).toEqual([["a red apple", "thing"]]);
      const mine = walker.getByRole("log", { name: "The world" });
      const seen = mine.locator("p", { hasText: /Taker takes a red apple\.$/ });
      await seen.waitFor();
      expect(await marked(seen)).toEqual([
        ["Taker", "player"],
        ["a red apple", "thing"],
      ]);
    } finally {
      await command(taker, `;[recycle(t) for t in ${apple}]`);
      await context.close();
    }
  });

  it("waits for changed terms to be accepted, sending only help, @abort and @quit, until Accept", async (ctx) => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const admin = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.41" } });
    let changed = false;
    try {
      const login = await admin.request.post(`${base}/api/login`, { data: { login: "merlin", password: PASSWORD } });
      expect(login.status(), "the wizard logs in").toBe(200);
      const terms = "# The terms\n\nBe kinder still, from the smoke.";
      const set = await admin.request.put(`${base}/api/admin/settings`, { data: { terms } });
      expect(set.status(), "PUT /api/admin/settings").toBe(200);
      changed = true;

      const gate = walker.getByRole("region", { name: "Accept the terms" });
      const log = walker.getByRole("log", { name: "The world" });
      const input = walker.getByRole("textbox", { name: "Command" });
      let shown = true;
      try {
        await gate.waitFor({ timeout: 5000 });
      } catch {
        shown = false;
      }
      if (!shown) {
        await command(walker, "look");
        try {
          await gate.waitFor({ timeout: 5000 });
        } catch {
          ctx.skip("the server does not wait for changed terms to be accepted (an accept_terms event) yet");
        }
      }
      const said = "The terms have changed. Read and accept them to go on.";
      expect(await gate.getByText(said).count()).toBe(1);
      expect(await gate.getByRole("link", { name: "Read them" }).getAttribute("href")).toBe("/terms");
      expect(await log.getByText(said, { exact: true }).count()).toBe(1);

      // "Read them" opens `/terms` in the shared guide tab with `window.opener` set so Open Moot stays hidden.
      if ((await fetch(`${base}/guide/guide.js`)).ok) {
        const read = gate.getByRole("link", { name: "Read them" });
        expect([await read.getAttribute("target"), await read.getAttribute("rel")]).toEqual(["moot-guides", "opener"]);
        const undisturbed = await worldAsItIs(walker, "Walker");
        const opened = opening(walkerContext);
        const [tab] = await Promise.all([walkerContext.waitForEvent("page"), read.click()]);
        try {
          await tab.getByRole("heading", { level: 1, name: "The terms" }).waitFor();
          await tab.getByText("Be kinder still, from the smoke.").waitFor();
          expect(new URL(tab.url()).pathname).toBe("/terms");
          expect(await tab.evaluate(() => window.opener?.location.pathname)).toBe("/");
          expect(await navLinks(tab)).toEqual(["All guides"]);
          expect(await siteNav(tab).locator("a.world").isHidden()).toBe(true);
          await new Promise((r) => setTimeout(r, 1000)); // allow any unexpected socket churn to surface
          expect(opened.pages.length === 1 && opened.pages[0] === tab).toBe(true);
          expect(opened.sockets).toEqual([]);
          await undisturbed();
          expect(await gate.count()).toBe(1);
        } finally {
          opened.stop();
          await tab.close();
        }
      }
      expect(await walker.getByRole("navigation", { name: "Exits" }).count()).toBe(0);

      const looks = () => log.getByText("› look", { exact: true }).count();
      const looked = await looks();
      await command(walker, "look");
      await gate.getByText(/^Not sent\./).waitFor();
      expect(await input.inputValue()).toBe("look");
      expect(await looks()).toBe(looked);
      await input.fill("");
      const mentions = () => log.getByText(/@exits/).count();
      const before = await mentions();
      await command(walker, "help @exits");
      await log.getByText("› help @exits", { exact: true }).waitFor();
      await until(async () => (await mentions()) > before + 1, "help to answer");
      expect(await log.getByText(said, { exact: true }).count()).toBe(1);

      await gate.getByRole("button", { name: "Accept" }).click();
      await gate.waitFor({ state: "detached" });
      const account = await (await walker.request.get(`${base}/api/me`)).json();
      expect(account.consent.terms_changed).toBe(false);
      const rooms = () => log.getByRole("region", { name: "The First Room" }).count();
      const shownRooms = await rooms();
      await command(walker, "look");
      await until(async () => (await rooms()) > shownRooms, "the room, looked at");
    } finally {
      if (changed) await admin.request.put(`${base}/api/admin/settings`, { data: { terms: "" } });
      await admin.close();
    }
  });

  it("keeps a player whose socket drops in the world, and shows what was said as it comes back", async (ctx) => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.42" } });
    let motd = false; // tracks whether MOTD needs cleanup in finally
    try {
      // Capture WebSocket instances on `window.mootSockets` so the test can force an unclean drop.
      await context.addInitScript(() => {
        const Native = window.WebSocket;
        const opened: WebSocket[] = [];
        (window as any).mootSockets = opened;
        class Kept extends Native {
          constructor(url: string | URL, protocols?: string | string[]) {
            super(url, protocols);
            opened.push(this);
          }
        }
        window.WebSocket = Kept;
      });
      const wizard = await context.newPage();
      watch(wizard);
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      const log = wizard.getByRole("log", { name: "The world" });
      const hello = log.getByText(/^Connected as .+ \(#\d+\)\.$/);
      await hello.waitFor();
      const name = (await hello.textContent()).match(/^Connected as (.+) \(#/)![1];
      const probe = (await (await wizard.request.get(`${base}/api/me`)).json()) as any;
      if (probe.status === undefined) ctx.skip("the server keeps no one for a grace (no status) yet");

      // Pause `/api/me` so reconnect waits while Walker sends pages during the grace period.
      let release = () => {};
      const held = new Promise<void>((done) => (release = done));
      await wizard.route("**/api/me", async (route: any) => {
        await held;
        await route.continue();
      });
      await wizard.evaluate(() => (window as any).mootSockets.at(-1).close()); // unclean drop (no CLOSE_LEAVING)
      const status = wizard.getByRole("banner").first().getByRole("status");
      await until(async () => /^Disconnected/.test((await status.textContent()) ?? ""), "the header to say so");

      const heard = walker.getByRole("log", { name: "The world" });
      await command(walker, "@who");
      await heard.getByText(new RegExp(`^${name}: on \\d+[smhd], away \\d+[smhd]`)).first().waitFor();
      await command(walker, `page ${name} Are you still there?`);
      await heard.getByText(`You page ${name}: Are you still there?`).waitFor();
      await command(walker, `page ${name} I will wait.`);
      await heard.getByText(`You page ${name}: I will wait.`).waitFor();

      release();
      const away = /^Away for \d+ (seconds?|minutes?)\.$/;
      const marker = log.getByText(away);
      await marker.waitFor({ timeout: 15_000 });
      await log.getByText("Walker pages you: I will wait.").waitFor();
      const lines = await log.locator("p").allTextContents();
      const at = lines.findIndex((l: string) => away.test(l));
      const paged = ["Walker pages you: Are you still there?", "Walker pages you: I will wait."];
      expect(lines.slice(at + 1)).toEqual(paged.map((said) => `via Walker: ${said}`));
      expect(lines.filter((l: string) => l.startsWith("Connected as"))).toHaveLength(1);
      expect(lines.filter((l: string) => l === "Disconnected.")).toEqual([]);
      expect(await marker.getAttribute("class")).toMatch(/marker/);

      // Simulate iOS background suspension where the socket drops before `onclose` fires.
      const settings = `${base}/api/admin/settings`;
      expect((await wizard.request.put(settings, { data: { motd: "The maze is open." } })).status()).toBe(200);
      motd = true;
      await wizard.evaluate(() => {
        (window as any).mootHidden = (hidden: boolean) => {
          Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
          const state = hidden ? "hidden" : "visible";
          Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
          document.dispatchEvent(new Event("visibilitychange"));
        };
        (window as any).mootHidden(true);
      });
      await new Promise((r) => setTimeout(r, 1500));
      await wizard.evaluate(() => {
        const gone = (window as any).mootSockets.at(-1);
        (window as any).mootGone = gone;
        (window as any).mootBefore = (window as any).mootSockets.length;
        Object.defineProperty(gone, "readyState", { configurable: true, get: () => WebSocket.CLOSED });
        (window as any).mootHidden(false);
      });
      await until(async () => (await log.getByText(away).count()) === 2, "a second marker");
      await wizard.evaluate(() => (window as any).mootGone.close()); // late close on replaced socket is ignored
      await new Promise((r) => setTimeout(r, 500));
      const back = await log.locator("p").allTextContents();
      expect(back.filter((l: string) => away.test(l))).toHaveLength(2);
      expect(back.filter((l: string) => l.startsWith("Connected as"))).toHaveLength(1);
      expect(back.filter((l: string) => l === "Disconnected.")).toEqual([]);
      expect(await log.getByLabel("Message of the day").count()).toBe(0);
      const made = await wizard.evaluate(() => (window as any).mootSockets.length - (window as any).mootBefore);
      expect(made).toBe(1);
    } finally {
      if (motd) await context.request.put(`${base}/api/admin/settings`, { data: { motd: "" } });
      await context.close();
    }
  });

  it("gives the player's one connection to a tab that opens, and takes it back with Use here", async () => {
    const { context, p: first, id } = await newPlayer("Tabby", "198.51.100.45");
    try {
      const greeting = `Connected as Tabby (#${id}).`;
      const room = (log: any) => log.getByRole("region", { name: "The First Room", exact: true });
      const elsewhere = (log: any) => log.locator("p", { hasText: "You are playing in another window." });
      const status = (p: any) => p.getByRole("banner").first().getByRole("status");
      const firstLog = first.getByRole("log", { name: "The world" });
      await room(firstLog).waitFor();
      await command(first, "say first");
      await firstLog.getByText('You say, "first"').waitFor();

      const second = await context.newPage();
      watch(second);
      await second.goto(base);
      const secondLog = second.getByRole("log", { name: "The world" });
      await secondLog.getByText(greeting).waitFor();
      await room(secondLog).waitFor();
      await elsewhere(firstLog).waitFor();
      await until(async () => (await status(first).textContent()) === "In another window", "the first tab's header");
      const useHere = firstLog.getByRole("button", { name: "Use here" });
      expect(await useHere.isVisible()).toBe(true);
      await command(second, "say second");
      await secondLog.getByText('You say, "second"').waitFor();
      await new Promise((r) => setTimeout(r, 1500)); // ensure replaced tab does not auto-reconnect
      expect(await firstLog.getByText('You say, "second"').count()).toBe(0);
      expect(await firstLog.getByText(greeting).count()).toBe(1);
      expect(await status(first).textContent()).toBe("In another window");

      await useHere.click();
      await until(async () => (await firstLog.getByText(greeting).count()) === 2, "the first tab's fresh greeting");
      await until(async () => (await room(firstLog).count()) === 2, "the room, shown again");
      await until(async () => (await status(first).textContent()) === "Connected", "the first tab connected");
      expect(await firstLog.getByText('You say, "first"').count()).toBe(1);
      expect(await firstLog.getByText(/^Away for/).count()).toBe(0);
      expect(await useHere.count()).toBe(0);
      await elsewhere(secondLog).waitFor();
      await secondLog.getByRole("button", { name: "Use here" }).waitFor();
      await until(async () => (await status(second).textContent()) === "In another window", "the second's header");
      await command(first, "say first again");
      await firstLog.getByText('You say, "first again"').waitFor();
      expect(await secondLog.getByText('You say, "first again"').count()).toBe(0);
    } finally {
      await context.close();
    }
  });

  it("keeps the header's height on a phone as the socket drops, and lets a tap through the strip at the top", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.43" },
    });
    try {
      // Capture WebSocket instances on `window.mootSockets` so the test can force an unclean drop.
      await context.addInitScript(() => {
        const Native = window.WebSocket;
        const opened: WebSocket[] = [];
        (window as any).mootSockets = opened;
        class Kept extends Native {
          constructor(url: string | URL, protocols?: string | string[]) {
            super(url, protocols);
            opened.push(this);
          }
        }
        window.WebSocket = Kept;
      });
      const phone = await context.newPage();
      watch(phone);
      await phone.goto(base);
      await phone.getByLabel("Login", { exact: true }).fill("Walker");
      await phone.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await phone.getByRole("button", { name: "Log in", exact: true }).click();
      await phone.getByRole("log", { name: "The world" }).getByText(/^Connected as Walker \(#\d+\)\.$/).waitFor();
      const header = phone.locator("header").first();
      const status = header.getByRole("status");
      await until(async () => (await status.textContent()) === "Connected", "Connected in the header");

      // Copy standalone-mode CSS rules (Chromium cannot emulate `display-mode: standalone`) to test the top strip.
      const top = { x: 0, y: 0, width: 390, height: 11 };
      const before = await phone.screenshot({ clip: top });
      const applied = await phone.evaluate(() => {
        const rules: string[] = [];
        for (const sheet of Array.from(document.styleSheets)) {
          for (const rule of Array.from(sheet.cssRules)) {
            if (rule instanceof CSSMediaRule && rule.conditionText === "(display-mode: standalone)") {
              rules.push(...Array.from(rule.cssRules).map((r) => r.cssText));
            }
          }
        }
        const sheet = document.styleSheets[0];
        for (const rule of rules) sheet.insertRule(rule, sheet.cssRules.length);
        return rules.length;
      });
      expect(applied).toBeGreaterThan(0);
      const strip = await phone.evaluate(() => {
        const el = document.querySelector(".remove-blur") as HTMLElement;
        const { x, y, width, height } = el.getBoundingClientRect();
        return {
          box: [x, y, width, height],
          position: getComputedStyle(el).position,
          first: el === document.body.firstElementChild,
          colour: getComputedStyle(el).backgroundColor === getComputedStyle(document.body).backgroundColor,
        };
      });
      expect(strip).toEqual({ box: [0, 0, 390, 11], position: "fixed", first: true, colour: true });
      expect((await header.boundingBox()).y).toBe(0);
      expect((await phone.screenshot({ clip: top })).equals(before)).toBe(true);
      const name = header.getByRole("button", { name: /^Walker \(#\d+\)$/ });
      const at = await name.boundingBox();
      const point = { x: at.x + at.width / 2, y: Math.min(10, at.y + at.height - 1) };
      expect(point.y).toBeGreaterThanOrEqual(at.y);
      const onTop = await phone.evaluate(({ x, y }: { x: number; y: number }) => {
        const el = document.querySelector(".remove-blur") as HTMLElement;
        el.style.pointerEvents = "auto";
        const hit = document.elementFromPoint(x, y) === el;
        el.style.pointerEvents = "";
        return hit;
      }, point);
      expect(onTop).toBe(true);
      await phone.mouse.click(point.x, point.y);
      const menu = phone.getByRole("group", { name: "Account" });
      const logOut = menu.getByRole("button", { name: "Log out" });
      await logOut.waitFor();
      await menu.getByText(/^Your quota: \d+ (of \d+ )?objects, \d+ (of \d+ )?tasks/).waitFor();
      expect(await header.getByText(/^\d+ (of \d+ )?objects$/).isVisible()).toBe(false);

      const how = await (await fetch(`${base}/api/auth`)).json();
      if (typeof how.version === "string") {
        const version = await menu.getByText(/^Moot /).boundingBox();
        const button = await logOut.boundingBox();
        expect(version.x + version.width).toBeLessThan(button.x);
        expect(version.y).toBeLessThan(button.y + button.height);
        expect(version.y + version.height).toBeGreaterThan(button.y);
      }
      await phone.keyboard.press("Escape");

      await phone.evaluate(() => {
        const bar = document.querySelector("header") as HTMLElement;
        const said = bar.querySelector('[role="status"]') as HTMLElement;
        const seen: [string, string, number, number, number][] = [];
        (window as any).mootStatuses = seen;
        const em = parseFloat(getComputedStyle(said).fontSize);
        const note = () =>
          seen.push([said.textContent ?? "", said.title, bar.offsetHeight, said.offsetHeight, said.offsetWidth / em]);
        note();
        new MutationObserver(note).observe(said, { subtree: true, childList: true, characterData: true });
      });
      await phone.evaluate(() => (window as any).mootSockets.at(-1).close());
      const seen = async () =>
        (await phone.evaluate(() => (window as any).mootStatuses)) as [string, string, number, number, number][];
      await until(async () => (await seen()).some(([text]) => text.startsWith("Reconnecting in")), "Reconnecting");
      await until(async () => (await seen()).at(-1)![0] === "Connected", "Connected again", 15_000);
      const statuses = await seen();
      const waiting = statuses.find(([text]) => text.startsWith("Reconnecting in"))!;
      expect(waiting[0]).toMatch(/^Reconnecting in \d+s…$/);
      expect(waiting[1]).toMatch(/^Disconnected\. Trying again in \d+s…$/);
      expect(new Set(statuses.map(([, , bar]) => bar)).size).toBe(1);
      expect(new Set(statuses.map(([, , , line]) => line)).size).toBe(1);
      expect(Math.min(...statuses.map(([, , , , width]) => width))).toBeGreaterThanOrEqual(6);
      const [bar, said, build] = [
        await header.boundingBox(),
        await header.getByRole("status").boundingBox(),
        await header.getByRole("button", { name: "Build", exact: true }).boundingBox(),
      ];
      expect(bar.height).toBeLessThan(2 * 32);
      expect(Math.abs(said.y + said.height / 2 - (build.y + build.height / 2))).toBeLessThanOrEqual(2);
    } finally {
      await context.close();
    }
  });

  // Manually toggle `data-keyboard`/`data-short` (desktop Chromium lacks a touch keyboard) to test mobile chrome hiding.
  it("gives the header and the tabs' room to what is typed in while a phone's keyboard is up", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.44" },
    });
    try {
      const phone = await context.newPage();
      watch(phone);
      await phone.goto(base);
      await phone.getByLabel("Login", { exact: true }).fill("Walker");
      await phone.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await phone.getByRole("button", { name: "Log in", exact: true }).click();
      await phone.getByRole("log", { name: "The world" }).getByText(/^Connected as Walker \(#\d+\)\.$/).waitFor();
      const toggle = phone.getByRole("button", { name: "Build", exact: true });
      if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
      const columnTabs = phone.getByRole("tablist", { name: "Panes" });
      await columnTabs.getByRole("tab", { name: "Objects" }).click();
      await phone.locator("#pane-objects article:not([hidden])").first().waitFor();
      const keyboard = (up: boolean) =>
        phone.evaluate((on: boolean) => {
          const root = document.documentElement;
          if (on) Object.assign(root.dataset, { keyboard: "open", short: "" });
          else for (const flag of ["keyboard", "short"]) delete root.dataset[flag];
        }, up);
      /** Measures visible chrome, objects pane top, and article scroll state. */
      const seen = () =>
        phone.evaluate(() => {
          const pane = document.getElementById("pane-objects")!;
          const article = pane.querySelector("article:not([hidden])")!;
          const view = article.parentElement!;
          const shown = (el: Element | null) => el !== null && el.getClientRects().length > 0;
          return {
            header: shown(document.querySelector("header")),
            columnTabs: shown(document.querySelector('[role="tablist"][aria-label="Panes"]')),
            paneTabs: shown(pane.querySelector('[role="tablist"]')),
            paneTabsHeight: pane.querySelector('[role="tablist"]')?.getBoundingClientRect().height ?? 0,
            search: shown(pane.querySelector('[role="combobox"]')),
            scrolls: getComputedStyle(view).overflowY,
            height: view.clientHeight,
            scrolled: view.scrollTop,
            viewHead: getComputedStyle(article.querySelector("header")!).position,
            paneTop: pane.getBoundingClientRect().top,
          };
        });
      await phone.locator("#pane-objects").getByRole("button", { name: /^Inherited / }).click();
      const controls = await phone.evaluate(() => {
        const pane = document.getElementById("pane-objects")!;
        pane.querySelector("article:not([hidden])")!.parentElement!.scrollTop = 0;
        const found = [...pane.querySelectorAll("button, a[href], input, select, textarea, [role=tab]")]
          .filter((el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden")
          .map((el) => {
            const r = el.getBoundingClientRect();
            const name = el.getAttribute("aria-label") || el.textContent?.trim() || el.tagName;
            return { name, tab: el.getAttribute("role") === "tab", r: [r.left, r.top, r.right, r.bottom] };
          });
        const overlap = (a: number[], b: number[]) =>
          Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > 0.5 && Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > 0.5;
        const overlapping = found.flatMap((c, i) =>
          found.slice(i + 1).flatMap((d) => (overlap(c.r, d.r) ? [[c.name, d.name]] : [])),
        );
        return {
          count: found.length,
          small: found.filter((c) => Math.min(c.r[2] - c.r[0], c.r[3] - c.r[1]) < 23.5).map((c) => c.name),
          tabs: found.filter((c) => c.tab).map((c) => Math.round(c.r[3] - c.r[1])),
          overlapping,
        };
      });
      expect(controls.count).toBeGreaterThan(20);
      expect(controls.small).toEqual([]);
      expect(controls.tabs.every((h: number) => h >= 44)).toBe(true);
      expect(controls.overlapping).toEqual([]);

      const sections = phone.locator("#pane-objects").getByRole("navigation", { name: "Sections" });
      await sections.getByRole("button", { name: "Verbs" }).click();
      const verbsHeading = phone.locator('#pane-objects article:not([hidden]) [data-section="verbs"] h3');
      await until(
        () => verbsHeading.evaluate((el: Element) => el === document.activeElement),
        "the Verbs heading focused",
      );
      await until(async () => {
        const [head, heading] = await phone.evaluate(() => {
          const article = document.querySelector("#pane-objects article:not([hidden])")!;
          return [
            article.querySelector("header")!.getBoundingClientRect().bottom,
            article.querySelector('[data-section="verbs"] h3')!.getBoundingClientRect().top,
          ];
        });
        return heading - head >= 0 && heading - head <= 16;
      }, "the Verbs heading just under the header");
      // Wait for smooth scroll to finish completely so Chromium does not carry residual delta into the next scrollTop set.
      await until(
        () =>
          phone.evaluate(
            () =>
              new Promise<boolean>((done) => {
                const view = document.querySelector("#pane-objects article:not([hidden])")!.parentElement!;
                const at = view.scrollTop;
                requestAnimationFrame(() => requestAnimationFrame(() => done(view.scrollTop === at)));
              }),
          ),
        "the scroll to Verbs done",
      );
      await phone.evaluate(() => {
        document.querySelector("#pane-objects article:not([hidden])")!.parentElement!.scrollTop = 0;
      });

      const room = await phone.evaluate(() => {
        const view = document.querySelector("#pane-objects article:not([hidden])")!.parentElement!;
        view.scrollTop = 40;
        return view.scrollHeight - view.clientHeight;
      });
      expect(room, "the room's view is longer than the pane").toBeGreaterThan(40);
      const before = await seen();
      expect(before).toMatchObject({ header: true, columnTabs: true, paneTabs: true, search: true, scrolled: 40 });
      expect([before.scrolls, before.viewHead]).toEqual(["auto", "sticky"]);

      await keyboard(true);
      const up = await seen();
      expect(up).toMatchObject({ header: false, columnTabs: false, paneTabs: false, search: true, scrolled: 40 });
      expect([up.scrolls, up.viewHead]).toEqual(["auto", "static"]);
      expect(up.paneTop).toBe(0);
      expect(up.height).toBeGreaterThan(before.height + 60);
      expect(Math.abs(up.height - before.height - (before.paneTop + before.paneTabsHeight))).toBeLessThanOrEqual(1);
      await keyboard(false);
      expect(await seen()).toEqual(before);

      const header = phone.locator("header").first();
      const name = header.getByRole("button", { name: /^Walker \(#\d+\)$/ });
      await name.click();
      const menu = phone.getByRole("group", { name: "Account" });
      await menu.getByRole("button", { name: "Change password" }).click();
      const current = menu.getByLabel("Current password");
      await until(() => current.evaluate((el: Element) => el === document.activeElement), "the field focused");
      await keyboard(true);
      expect([await header.isVisible(), await current.isVisible(), await columnTabs.isVisible()]).toEqual([
        true,
        true,
        false,
      ]);
      await phone.locator("#pane-objects").getByRole("combobox", { name: "Search objects" }).focus();
      expect(await header.isVisible()).toBe(false);
      await keyboard(false);
      expect(await header.isVisible()).toBe(true);
      if (await menu.isVisible()) await name.click();
      await menu.waitFor({ state: "hidden" });

      await columnTabs.getByRole("tab", { name: "Console" }).click();
      const line = phone.getByRole("textbox", { name: "Command" });
      const exits = phone.getByRole("navigation", { name: "Exits" });
      const exitsShown = await exits.isVisible();
      await line.focus();
      await keyboard(true);
      expect([await header.isVisible(), await columnTabs.isVisible()]).toEqual([false, false]);
      expect([await line.isVisible(), await exits.isVisible()]).toEqual([true, exitsShown]);
      const box = await line.boundingBox();
      expect(box.y + box.height).toBeLessThanOrEqual(844);
      await keyboard(false);
      expect([await header.isVisible(), await columnTabs.isVisible()]).toEqual([true, true]);
    } finally {
      await context.close();
    }
  });

  // Inject a 34px `--home-bar` override to verify safe-area bottom padding (and its removal when the keyboard opens).
  it("keeps the command line and the panes' feet above a phone's home bar, but with the keyboard up", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.47" },
    });
    try {
      const phone = await context.newPage();
      watch(phone);
      await phone.goto(base);
      await phone.getByLabel("Login", { exact: true }).fill("Walker");
      await phone.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await phone.getByRole("button", { name: "Log in", exact: true }).click();
      await phone.getByRole("log", { name: "The world" }).getByText(/^Connected as Walker \(#\d+\)\.$/).waitFor();
      const toggle = phone.getByRole("button", { name: "Build", exact: true });
      if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
      const columnTabs = phone.getByRole("tablist", { name: "Panes" });
      await columnTabs.getByRole("tab", { name: "Objects" }).click();
      await phone.locator("#pane-objects article:not([hidden])").first().waitFor();
      await phone.getByRole("tablist", { name: "Objects pane" }).getByRole("tab", { name: "Guide" }).click();
      await phone.locator("#panel-guide article").first().waitFor();
      /** Returns computed `paddingBottom` in pixels for the command line and each pane scroller. */
      const feet = (): Promise<number[]> =>
        phone.evaluate(() => {
          const bottom = (el: Element | null | undefined) => (el ? parseFloat(getComputedStyle(el).paddingBottom) : -1);
          return [
            bottom(document.getElementById("command")?.closest("form")),
            bottom(document.querySelector("#pane-objects article")?.parentElement),
            bottom(document.querySelector("#panel-guide article")?.parentElement),
            bottom(document.querySelector("#panel-tasks")?.firstElementChild),
          ];
        });
      const keyboard = (up: boolean) =>
        phone.evaluate((on: boolean) => {
          if (on) document.documentElement.dataset.keyboard = "open";
          else delete document.documentElement.dataset.keyboard;
        }, up);
      const without = await feet();
      for (const own of without) expect(own).toBeGreaterThan(0);
      await phone.evaluate(() => {
        const sheet = document.styleSheets[0];
        sheet.insertRule("[data-mode][data-count] { --home-bar: 34px; }", sheet.cssRules.length); // simulate iPhone home bar
      });
      expect(await feet()).toEqual(without.map((own) => own + 34));
      await keyboard(true);
      expect(await feet()).toEqual(without);
      await keyboard(false);
      expect(await feet()).toEqual(without.map((own) => own + 34));
    } finally {
      await context.close();
    }
  });

  it("keeps each kind of a row's icons in its column, and each definer's chip alike, on a phone's width", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.48" },
    });
    try {
      const phone = await context.newPage();
      watch(phone);
      await phone.goto(base);
      await phone.getByLabel("Login", { exact: true }).fill("Walker");
      await phone.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await phone.getByRole("button", { name: "Log in", exact: true }).click();
      await phone.getByRole("log", { name: "The world" }).getByText(/^Connected as Walker \(#\d+\)\.$/).waitFor();
      const toggle = phone.getByRole("button", { name: "Build", exact: true });
      if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
      await phone.getByRole("tablist", { name: "Panes" }).getByRole("tab", { name: "Objects" }).click();
      const pane = phone.locator("#pane-objects");
      await pane.locator("article:not([hidden])").first().waitFor();
      await pane.getByRole("combobox", { name: "Search objects" }).fill("Walker");
      await pane.getByRole("option", { name: `Walker #${walkerId}`, exact: true }).click();
      const article = pane.getByRole("article", { name: `Walker (#${walkerId})` });
      await article.waitFor();
      await article.getByRole("button", { name: /^Inherited / }).click();
      /** Measures action-icon column alignment and defining-object chip geometry per property row. */
      const rows: {
        name: string;
        icons: Record<string, number>;
        chip: { title: string; text: string; width: number; whole: boolean } | null;
      }[] = await article.evaluate((el: Element) =>
        [...el.querySelectorAll("table tbody tr")].flatMap((tr) => {
          const name = tr.querySelector("th code")?.textContent;
          if (!name) return [];
          const icons: Record<string, number> = {};
          for (const button of tr.querySelectorAll("td button")) {
            const icon = button.querySelector("svg")?.dataset.icon;
            if (icon) icons[icon] = Math.round(button.getBoundingClientRect().left * 2) / 2;
          }
          const cell = tr.querySelector("th")!.getBoundingClientRect();
          const chip = tr.querySelector("th button");
          const box = chip?.getBoundingClientRect();
          const number = chip?.firstElementChild?.getBoundingClientRect();
          return [
            {
              name,
              icons,
              chip:
                chip && box && number
                  ? {
                      title: chip.getAttribute("title")!,
                      text: chip.textContent!,
                      width: Math.round(box.width * 2) / 2,
                      whole: number.width > 0 && number.right <= box.right && box.right <= cell.right + 0.5,
                    }
                  : null,
            },
          ];
        }),
      );
      expect(rows.some((r) => "edit" in r.icons && "open" in r.icons), JSON.stringify(rows)).toBe(true);
      expect(rows.some((r) => "edit" in r.icons && !("open" in r.icons)), JSON.stringify(rows)).toBe(true);
      const kinds = ["edit", "open", "more"].filter((icon) => rows.some((r) => icon in r.icons));
      const columns = kinds.map((icon) => [...new Set(rows.flatMap((r) => (icon in r.icons ? [r.icons[icon]] : [])))]);
      for (const [i, lefts] of columns.entries()) expect(lefts, kinds[i]).toHaveLength(1);
      expect(columns[0][0]).toBeLessThan(columns[1][0]);
      const chips = rows.flatMap((r) => (r.chip ? [r.chip] : []));
      expect(chips.length).toBeGreaterThan(3);
      for (const chip of chips) expect(chip.whole, chip.text).toBe(true);
      const widths = new Map<string, Set<number>>();
      for (const chip of chips) widths.set(chip.title, (widths.get(chip.title) ?? new Set()).add(chip.width));
      for (const [title, each] of widths) expect([...each], title).toHaveLength(1);
    } finally {
      await context.close();
    }
  });

  it("gives the chrome's room to what is typed in on an iPad on its side too, but not upright", async () => {
    if (!walker) throw new Error("no Walker: the exits row's test did not sign up");
    const context = await browser.newContext({
      viewport: { width: 1194, height: 420 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.45" },
    });
    try {
      const tablet = await context.newPage();
      watch(tablet);
      await tablet.goto(base);
      await tablet.getByLabel("Login", { exact: true }).fill("Walker");
      await tablet.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await tablet.getByRole("button", { name: "Log in", exact: true }).click();
      await tablet.getByRole("log", { name: "The world" }).getByText(/^Connected as Walker \(#\d+\)\.$/).waitFor();
      await build(tablet);
      expect(await tablet.locator("[data-mode]").getAttribute("data-count")).toBe("2");
      const flags = () => tablet.evaluate(() => ({ ...document.documentElement.dataset }));
      const keyboard = (up: boolean) =>
        tablet.evaluate((on: boolean) => {
          if (on) document.documentElement.dataset.keyboard = "open";
          else delete document.documentElement.dataset.keyboard;
        }, up);
      const header = tablet.locator("header").first();
      const sideTabs = tablet.getByRole("tablist", { name: "Side column" });
      const line = tablet.getByRole("textbox", { name: "Command" });
      expect(await flags()).toEqual({ short: "" });
      expect([await header.isVisible(), await sideTabs.isVisible()]).toEqual([true, true]);
      const panel = tablet.locator("#panel-objects");
      const before = await panel.boundingBox();
      expect(before.y).toBeGreaterThan(60);

      await line.focus();
      await keyboard(true);
      expect([await header.isVisible(), await sideTabs.isVisible(), await line.isVisible()]).toEqual([
        false,
        false,
        true,
      ]);
      const up = await panel.boundingBox();
      expect([up.y, up.height]).toEqual([0, 420]);
      expect(up.height).toBe(before.height + before.y);
      const box = await line.boundingBox();
      expect(box.y + box.height).toBeLessThanOrEqual(420);
      await keyboard(false);
      expect([await header.isVisible(), await sideTabs.isVisible()]).toEqual([true, true]);

      await tablet.setViewportSize({ width: 820, height: 780 });
      await until(async () => (await flags()).short === undefined, "the app no longer short");
      expect(await tablet.locator("[data-mode]").getAttribute("data-count")).toBe("1");
      const columnTabs = tablet.getByRole("tablist", { name: "Panes" });
      await keyboard(true);
      expect([await header.isVisible(), await columnTabs.isVisible()]).toEqual([true, true]);
      await keyboard(false);
    } finally {
      await context.close();
    }
  });

  it("fits the text editor and the verb editor to the height above an iPad's keyboard", async () => {
    const context = await browser.newContext({
      viewport: { width: 1194, height: 360 },
      extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.46" },
    });
    try {
      const tablet = await context.newPage();
      watch(tablet);
      await tablet.goto(base);
      await tablet.getByLabel("Login", { exact: true }).fill("merlin");
      await tablet.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await tablet.getByRole("button", { name: "Log in", exact: true }).click();
      await tablet.getByRole("log", { name: "The world" }).getByText(/^Connected as /).waitFor();
      await build(tablet);
      expect(await tablet.locator("[data-mode]").getAttribute("data-count")).toBe("2");
      const keyboard = (up: boolean) =>
        tablet.evaluate((on: boolean) => {
          if (on) document.documentElement.dataset.keyboard = "open";
          else delete document.documentElement.dataset.keyboard;
        }, up);
      /** Measures editor pane bounds, code viewport bounds, and scroll reachability of Save with keyboard open. */
      const seen = () =>
        tablet.evaluate(() => {
          const panel = document.getElementById("panel-verb")!;
          const shown = panel.querySelector<HTMLElement>(':scope > [role="tabpanel"]:not([hidden])')!;
          const editor = shown.firstElementChild as HTMLElement;
          const code = shown.querySelector('[data-testid="code-editor"]')!.parentElement!;
          const save = [...editor.querySelectorAll("button")].find((b) => /^Save (verb|property)\b/.test(b.textContent ?? ""))!;
          const cursor = shown.querySelector(".cm-cursor");
          const span = (el: Element) => [el.getBoundingClientRect().top, el.getBoundingClientRect().bottom];
          const at = { cursor: cursor && span(cursor), code: span(code) };
          save.scrollIntoView({ block: "nearest" });
          return {
            ...at,
            flags: { ...document.documentElement.dataset },
            panel: span(panel),
            editor: span(editor),
            scrolls: getComputedStyle(editor).overflowY,
            save: save.getBoundingClientRect().bottom,
            panelScrolled: panel.scrollTop,
          };
        });
      const fits = (what: string, it: Awaited<ReturnType<typeof seen>>) => {
        expect(it.flags, what).toEqual({ keyboard: "open", short: "" });
        expect([it.panel, it.editor], what).toEqual([
          [0, 360],
          [0, 360],
        ]);
        expect(it.code[1], what).toBeLessThanOrEqual(360);
        expect(it.code[1] - it.code[0], what).toBeGreaterThanOrEqual(0.4 * 360 - 1);
        expect([it.scrolls, it.panelScrolled], what).toEqual(["auto", 0]);
        expect(it.save, what).toBeLessThanOrEqual(360);
      };
      const sideTabs = tablet.getByRole("tablist", { name: "Side column" });
      const room = tablet.locator("#pane-objects article").first();
      await room.locator('button[title="Open it in the editor"]').first().click();
      await tablet.getByRole("textbox", { name: /^Text of / }).waitFor();
      await keyboard(true);
      fits("the text editor", await seen());
      await keyboard(false);

      await sideTabs.getByRole("tab", { name: "Objects" }).click();
      await room.locator('button[title^="Open #"]:not([disabled])').first().click();
      const source = tablet.getByRole("textbox", { name: /^Source of / });
      await source.waitFor();
      await keyboard(true);
      const verb = await seen();
      fits("the verb editor", verb);
      await source.click();
      await tablet.keyboard.press("ControlOrMeta+End");
      for (let i = 0; i < 20; i++) await tablet.keyboard.press("Enter");
      await tablet.keyboard.type("# the line typed");
      const typed = await seen();
      fits("the verb editor, typed in", typed);
      expect(typed.cursor, "the cursor").not.toBeNull();
      expect(typed.cursor![1]).toBeLessThanOrEqual(typed.code[1]);
      expect(typed.cursor![0]).toBeGreaterThanOrEqual(typed.code[0]);
      await keyboard(false);
    } finally {
      await context.close();
    }
  });

  // WebAuthn requires a hostname (not 127.0.0.1), so temporarily switch `public_url` to `localhost` for passkey tests.
  it("adds a passkey, does without the password a while, signs in with the passkey, and removes it", async (ctx) => {
    const local = base.replace("127.0.0.1", "localhost");
    const admin = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.76" } });
    const address = (url: string) => admin.request.put(`${base}/api/admin/settings`, { data: { public_url: url } });
    const login = await admin.request.post(`${base}/api/login`, { data: { login: "merlin", password: PASSWORD } });
    expect(login.status(), "the wizard logs in").toBe(200);
    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.77" } });
    try {
      expect((await address(local)).status(), "the world's address, localhost's").toBe(200);
      const how = await (await fetch(`${local}/api/auth`)).json();
      if (how.passkeys !== true) ctx.skip("the server has no passkeys (passkeys in GET /api/auth) yet");

      const p = await context.newPage();
      watch(p);
      const cdp = await context.newCDPSession(p);
      await cdp.send("WebAuthn.enable");
      await cdp.send("WebAuthn.addVirtualAuthenticator", {
        options: {
          protocol: "ctap2",
          transport: "internal",
          hasResidentKey: true,
          hasUserVerification: true,
          isUserVerified: true,
          automaticPresenceSimulation: true,
        },
      });
      await p.goto(local);
      expect(await p.getByLabel("Login").getAttribute("autocomplete")).toBe("username webauthn");
      await p.getByLabel("Login", { exact: true }).fill("alice");
      await p.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await p.getByRole("button", { name: "Log in", exact: true }).click();
      const log = p.getByRole("log", { name: "The world" });
      await log.getByText(/^Connected as Alice/).waitFor();

      const openMenu = async () => {
        const name = p.getByRole("banner").first().getByRole("button", { name: /^Alice \(#\d+\)$/ });
        if ((await name.getAttribute("aria-expanded")) !== "true") await name.click();
        return p.getByRole("group", { name: "Account" });
      };
      const keys = (await openMenu()).getByRole("region", { name: "Passkeys" });
      await keys.getByRole("button", { name: "Add a passkey" }).click();
      await keys.getByLabel("Passkey name", { exact: true }).fill("Smoke key");
      await keys.getByRole("button", { name: "Add", exact: true }).click();
      await keys.getByText("Smoke key", { exact: true }).waitFor();
      await keys.getByText(/never used$/).waitFor();
      const listed = (await (await p.request.get(`${local}/api/passkeys`)).json()) as any[];
      expect(listed.map((k) => k.name)).toEqual(["Smoke key"]);

      const menu = await openMenu();
      await menu.getByRole("button", { name: "Remove password" }).click();
      const removing = menu.getByRole("form", { name: "Remove password" });
      await removing.getByText("After this, you log in with your passkey.").waitFor();
      await removing.getByLabel("Current password").fill(PASSWORD);
      await removing.getByRole("button", { name: "Remove", exact: true }).click();
      await menu.getByText(/^Password removed\. You log in with your passkey now\./).waitFor();
      expect((await (await p.request.get(`${local}/api/me`)).json()).has_password).toBe(false);
      await menu.getByRole("button", { name: "Set a password" }).click();
      const setting = menu.getByRole("form", { name: "Set a password" });
      await setting.getByLabel("New password", { exact: true }).fill(PASSWORD);
      await setting.getByLabel("New password again").fill(PASSWORD);
      await setting.getByRole("button", { name: "Save password" }).click();
      await menu.getByText(/^Password set\. You can log in with it too\./).waitFor();
      expect((await (await p.request.get(`${local}/api/me`)).json()).has_password).toBe(true);

      // Sign in via conditional-UI autofill if triggered, otherwise click the passkey login button.
      await command(p, "look");
      await log.getByText("› look").waitFor();
      await (await openMenu()).getByRole("button", { name: "Log out" }).click();
      const button = p.getByRole("button", { name: "Log in with a passkey" });
      const fresh = async () => (await log.isVisible()) && (await log.getByText("› look").count()) === 0;
      let pressed = false;
      const since = Date.now();
      await until(async () => {
        if (await fresh()) return true;
        if (!pressed && Date.now() - since > 2000 && (await button.isVisible())) {
          await p.getByLabel("Login", { exact: true }).fill("alice");
          await button.click();
          pressed = true;
        }
        return false;
      }, "signing in with the passkey");
      await log.getByText(/^Connected as Alice/).waitFor();
      const me = await (await p.request.get(`${local}/api/me`)).json();
      expect(me.passkeys).toBe(1);

      const again = (await openMenu()).getByRole("region", { name: "Passkeys" });
      await again.getByText(/last used/).waitFor();
      p.once("dialog", (dialog: any) => dialog.accept());
      await again.getByRole("button", { name: "Delete the passkey Smoke key" }).click();
      await again.getByText("Smoke key", { exact: true }).waitFor({ state: "detached" });
      expect(await (await p.request.get(`${local}/api/passkeys`)).json()).toEqual([]);
    } finally {
      await context.close();
      await address(base);
      await admin.close();
    }
  });

  it("signs up a new player with a passkey alone, who has no password", async (ctx) => {
    const local = base.replace("127.0.0.1", "localhost");
    const admin = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.78" } });
    const address = (url: string) => admin.request.put(`${base}/api/admin/settings`, { data: { public_url: url } });
    const login = await admin.request.post(`${base}/api/login`, { data: { login: "merlin", password: PASSWORD } });
    expect(login.status(), "the wizard logs in").toBe(200);
    const context = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.79" } });
    try {
      expect((await address(local)).status(), "the world's address, localhost's").toBe(200);
      const how = await (await fetch(`${local}/api/auth`)).json();
      if (how.passkeys !== true) ctx.skip("the server has no passkeys (passkeys in GET /api/auth) yet");
      const probe = await context.request.post(`${local}/api/passkeys/signup/options`, { data: {} });
      if (noSuchRoute(probe) || probe.status() === 405) {
        ctx.skip("the server has no sign-up with a passkey (POST /api/passkeys/signup/options) yet");
      }
      const made = await admin.request.post(`${base}/api/admin/invites`, { data: { uses: 1, note: "For Pip." } });
      expect(made.status(), "POST /api/admin/invites").toBe(201);
      const code = (await made.json()).code as string;

      const p = await context.newPage();
      watch(p);
      const cdp = await context.newCDPSession(p);
      await cdp.send("WebAuthn.enable");
      await cdp.send("WebAuthn.addVirtualAuthenticator", {
        options: {
          protocol: "ctap2",
          transport: "internal",
          hasResidentKey: true,
          hasUserVerification: true,
          isUserVerified: true,
          automaticPresenceSimulation: true,
        },
      });
      await p.goto(`${local}/?invite=${encodeURIComponent(code)}`);
      await p.getByRole("region", { name: "Invite" }).getByText("For Pip.").waitFor();
      const form = p.getByRole("form", { name: "Sign up" });
      await form.getByLabel("Login", { exact: true }).fill("Pip");
      await form.getByRole("button", { name: "Sign up with a passkey", exact: true }).click();
      await p
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Pip \(#\d+\)\.$/)
        .waitFor();
      const me = await (await p.request.get(`${local}/api/me`)).json();
      expect([me.has_password, me.passkeys]).toEqual([false, 1]);
      const keys = (await (await p.request.get(`${local}/api/passkeys`)).json()) as any[];
      expect(keys).toHaveLength(1);
    } finally {
      await context.close();
      await address(base);
      await admin.close();
    }
  });

  it("says the player left after @quit, connects again with no password, and logs out from there", async () => {
    const { context, p } = await newPlayer("Quitter", "198.51.100.50");
    try {
      await command(p, "@quit");
      await p.getByRole("heading", { level: 1, name: "You left the world." }).waitFor();
      await p.getByText("You are still logged in.").waitFor();
      expect((await p.request.get(`${base}/api/me`)).status(), "the session, kept").toBe(200);
      let through = false;
      const failed: string[] = [];
      await p.route("**/api/me", async (route: any) => {
        if (through) return route.continue();
        failed.push(route.request().url());
        await route.abort("internetdisconnected");
      });
      await p.getByRole("button", { name: "Connect again" }).click();
      await p
        .getByText("Moot can't be reached yet. This page keeps trying to connect again, so you can wait here.")
        .waitFor();
      expect(await p.getByRole("heading", { level: 1, name: "You left the world." }).count()).toBe(1);
      expect(await p.getByLabel("Password", { exact: true }).count()).toBe(0);
      through = true;
      // `Connect again` is aria-disabled while in flight, so Playwright waits until it is clickable.
      await p.getByRole("button", { name: "Connect again" }).click();
      await p
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Quitter \(#\d+\)\.$/)
        .waitFor({ timeout: 15_000 });
      await p.unroute("**/api/me");
      expect(failed.length, "the tries that found no network").toBeGreaterThanOrEqual(1);
      expect(await p.getByText(/This page keeps trying to connect again/).count()).toBe(0);
      expect(await p.getByLabel("Password", { exact: true }).count()).toBe(0);
      await command(p, "@quit");
      await p.getByRole("heading", { level: 1, name: "You left the world." }).waitFor();
      // Fail the first logout attempt, hold the retry for 2s to test the in-flight UI, then fail it too.
      let loggingOut = false;
      let logouts = 0;
      await p.route("**/api/logout", async (route: any) => {
        if (loggingOut) return route.continue();
        if (logouts++ > 0) await new Promise((held) => setTimeout(held, 2000));
        await route.abort("internetdisconnected");
      });
      await p.getByRole("button", { name: "Log out" }).click();
      const stillLoggedIn = p.getByRole("heading", { level: 1, name: "You are still logged in." });
      await stillLoggedIn.waitFor();
      expect((await p.request.get(`${base}/api/me`)).status(), "the session, kept").toBe(200);
      const stay = p.getByRole("button", { name: "Stay logged in" });
      await p.getByText("Trying to log you out now. Wait for this try to end before you stay logged in.").waitFor();
      expect(await stay.getAttribute("aria-disabled")).toBe("true");
      expect(await p.getByRole("button", { name: "Try now" }).getAttribute("aria-disabled")).toBe("true");
      expect(await p.getByRole("status").textContent()).toMatch(/^Trying to log you out now\./);
      await stay.click({ force: true }); // bypass Playwright's disabled check to confirm the click is ignored
      expect(await stillLoggedIn.count()).toBe(1);
      await p.getByText("Moot can't be reached yet, so this page keeps trying to log you out.").waitFor();
      expect(await stay.getAttribute("aria-disabled")).toBeNull();
      expect(logouts, "the logouts asked").toBe(2);
      await stay.click();
      await p.getByRole("heading", { level: 1, name: "You left the world." }).waitFor();
      loggingOut = true;
      await p.getByRole("button", { name: "Log out" }).click();
      await p.getByRole("button", { name: "Log in", exact: true }).waitFor();
      await p.unroute("**/api/logout");
      expect((await p.request.get(`${base}/api/me`)).status(), "the session, ended").toBe(401);
    } finally {
      await context.close();
    }
  });

  it("says the player is still logged in while a logout can't reach the server, then logs out", async () => {
    const { context, p } = await newPlayer("Leaver", "198.51.100.52", "198.51.100.53");
    try {
      let through = false;
      const failed: string[] = [];
      await p.route("**/api/logout", async (route: any) => {
        if (through) return route.continue();
        failed.push(route.request().url());
        await route.abort("internetdisconnected");
      });
      await p.getByRole("button", { name: /^Leaver \(#\d+\)$/ }).click();
      await p.getByRole("group", { name: "Account" }).getByRole("button", { name: "Log out" }).click();
      await p.getByRole("heading", { level: 1, name: "You are still logged in." }).waitFor();
      await p.getByText("Moot can't be reached yet, so this page keeps trying to log you out.").waitFor();
      expect(await p.getByRole("button", { name: "Log in", exact: true }).count()).toBe(0);
      expect((await p.request.get(`${base}/api/me`)).status(), "the session, kept").toBe(200);
      through = true;
      await p.getByRole("button", { name: "Try now", exact: true }).click();
      await p.getByRole("button", { name: "Log in", exact: true }).waitFor({ timeout: 15_000 });
      await p.unroute("**/api/logout");
      expect(failed.length, "the tries that found no network").toBeGreaterThanOrEqual(1);
      expect(await p.getByRole("heading", { name: "You are still logged in." }).count()).toBe(0);
      expect((await p.request.get(`${base}/api/me`)).status(), "the session, ended").toBe(401);
    } finally {
      await context.close();
    }
  });

  it("tries again while the server can't be reached as the page opens, then goes into the world", async () => {
    const { context, p } = await newPlayer("Patient", "198.51.100.51");
    try {
      // Watch DOM mutations to verify the login form is never rendered while `/api/me` retries.
      await p.addInitScript(() => {
        const login = 'main[aria-busy="true"], form[aria-label="Log in"]';
        new MutationObserver((records) => {
          for (const record of records)
            for (const node of Array.from(record.addedNodes))
              if (node instanceof Element && (node.matches(login) || node.querySelector(login) !== null))
                (window as any).loginShown = true;
        }).observe(document, { childList: true, subtree: true });
      });
      const checks: string[] = [];
      await p.route("**/api/me", async (route: any) => {
        const n = checks.length;
        checks.push(["no network", "503"][n] ?? "through");
        if (n === 0) await route.abort("internetdisconnected");
        else if (n === 1)
          await route.fulfill({ status: 503, contentType: "text/html", body: "<h1>Service Unavailable</h1>" });
        else await route.continue();
      });
      await p.reload();
      await p.getByRole("heading", { level: 1, name: "Moot can't be reached yet." }).waitFor();
      await p.getByText("This page keeps trying by itself, so you can wait here.").waitFor();
      await p.getByRole("button", { name: "Try now", exact: true }).click();
      await p
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as Patient \(#\d+\)\.$/)
        .waitFor({ timeout: 15_000 });
      // Workspace performs an extra `/api/me` on mount to refresh quota, so only check the first 3 attempts.
      expect(checks.slice(0, 3)).toEqual(["no network", "503", "through"]);
      expect(await p.getByRole("heading", { name: "Moot can't be reached yet." }).count()).toBe(0);
      expect(await p.evaluate(() => (window as any).loginShown === true), "the login page, shown").toBe(false);
      expect(await p.getByLabel("Password", { exact: true }).count()).toBe(0);
    } finally {
      await context.close();
    }
  });

  it("writes a message from a player's name, which the other reads on a card and answers by Reply", async () => {
    const { context: senderContext, p: sender } = await newPlayer("Sender", "198.51.100.80");
    const { context: readerContext, p: reader } = await newPlayer("Reader", "198.51.100.81");
    const wizardContext = await browser.newContext({ extraHTTPHeaders: { "X-Forwarded-For": "198.51.100.82" } });
    try {
      const badge = (p: any) => p.getByRole("button", { name: /^Messages(, \d+ new)?$/ });
      const label = (p: any) => badge(p).getAttribute("aria-label");
      const focused = (el: any) => async () => await el.evaluate((node: Element) => node === document.activeElement);
      expect(await label(reader)).toBe("Messages");
      await command(reader, "say Hello, anyone?");
      const log = sender.getByRole("log", { name: "The world" });
      const said = log.locator("p", { hasText: 'Reader says, "Hello, anyone?"' });
      await said.waitFor();
      await said.getByRole("button", { name: "Reader", exact: true }).click();
      const menu = sender.getByRole("menu", { name: /^Reader player #\d+$/ });
      await menu.getByRole("menuitem", { name: "Send a message" }).click();
      const box = sender.getByRole("textbox", { name: "Message to Reader" });
      await box.waitFor();
      await until(focused(box), "the writing box's focus");
      expect(await sender.getByRole("textbox", { name: "Command", exact: true }).isVisible()).toBe(false);
      const above = await log.boundingBox();
      expect(above.y + above.height).toBeLessThanOrEqual((await box.boundingBox()).y);
      await box.type("Meet me at the docks.");
      await box.press("Shift+Enter");
      await box.type("Bring a lamp.");
      const lines = await log.locator("p").count();
      await box.press("Enter");
      await box.waitFor({ state: "detached" });
      await sender.getByRole("textbox", { name: "Command", exact: true }).waitFor();
      await until(async () => (await log.locator("p").count()) > lines, "the server's line of the message sent");
      expect(await log.locator("p").last().getByRole("button", { name: "Reader", exact: true }).count()).toBe(1);

      const readerLog = reader.getByRole("log", { name: "The world" });
      await readerLog
        .getByText(/Sender sends you a message/)
        .first()
        .waitFor();
      await until(async () => (await label(reader)) === "Messages, 1 new", "Reader's count");
      expect(await badge(reader).textContent()).toBe("Messages1");
      await badge(reader).click();
      await readerLog.getByText("› @read", { exact: true }).waitFor();
      const card = readerLog.getByRole("region", { name: "New messages" });
      await card.waitFor();
      const item = card.getByRole("listitem").first();
      expect(await item.locator("p").nth(1).textContent()).toBe("Meet me at the docks.\nBring a lamp.");
      expect(await item.getByText("new", { exact: true }).count()).toBe(1);
      await until(async () => (await label(reader)) === "Messages", "Reader's count, read");
      const more = item.getByRole("button", { name: /^More for message \d+$/ });
      const number = Number(((await more.getAttribute("aria-label")) as string).match(/\d+/)![0]);
      await more.click();
      await reader
        .getByRole("menu", { name: `Message ${number}` })
        .getByRole("menuitem", { name: "Reply" })
        .click();
      const reply = reader.getByRole("textbox", { name: "Message to Sender" });
      await reply.waitFor();
      await until(focused(reply), "the reply's focus");
      await reply.type("On my way.");
      await reply.press("Enter");
      await reply.waitFor({ state: "detached" });

      await log
        .getByText(/On my way\./)
        .first()
        .waitFor();
      await until(async () => (await label(sender)) === "Messages, 1 new", "Sender's count");
      await badge(sender).click();
      const theirs = log.getByRole("region", { name: "New messages" }).last();
      await theirs.getByText("On my way.", { exact: true }).waitFor();
      await until(async () => (await label(sender)) === "Messages", "Sender's count, read");

      // Room-card object menus show ownership ("Reader's" vs "yours"); normal transcript mentions omit ownership.
      await command(reader, "@create a notice");
      const created = readerLog.getByText(/^You create a notice \(#\d+\)\.$/);
      await created.waitFor();
      const notice = Number(((await created.textContent()) as string).match(/#(\d+)/)![1]);
      await command(reader, `drop #${notice}`);
      await readerLog.getByText(/^You drop a notice\.$/).waitFor();
      for (const [p, whose] of [
        [sender, "Reader's"],
        [reader, "yours"],
      ] as const) {
        await command(p, "look");
        const room = p
          .getByRole("log", { name: "The world" })
          .getByRole("region")
          .filter({ has: p.getByRole("button", { name: "a notice", exact: true }) })
          .last();
        await room.waitFor();
        await room.getByRole("button", { name: "a notice", exact: true }).click();
        await p.getByRole("menu", { name: `a notice thing #${notice}, ${whose}` }).waitFor();
        await p.keyboard.press("Escape");
      }
      await readerLog
        .locator("p", { hasText: /^You drop a notice\.$/ })
        .getByRole("button", { name: "a notice" })
        .click();
      await reader.getByRole("menu", { name: `a notice thing #${notice}` }).waitFor();
      await reader.keyboard.press("Escape");

      await more.click();
      await reader
        .getByRole("menu", { name: `Message ${number}` })
        .getByRole("menuitem", { name: "Report" })
        .click();
      const commandLine = reader.getByRole("textbox", { name: "Command", exact: true });
      expect(await commandLine.inputValue()).toBe(`@report message ${number} `);
      await until(focused(commandLine), "the command line's focus, to give a reason");
      await reader.keyboard.type("He wants me alone at the docks.");
      await reader.keyboard.press("Enter");
      await readerLog.getByText(new RegExp(`report of message ${number}`)).waitFor();

      const wizard = await wizardContext.newPage();
      watch(wizard);
      await wizard.goto(base);
      await wizard.getByLabel("Login", { exact: true }).fill("merlin");
      await wizard.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await wizard.getByRole("button", { name: "Log in", exact: true }).click();
      await wizard
        .getByRole("log", { name: "The world" })
        .getByText(/^Connected as /)
        .waitFor();
      await build(wizard);
      await wizard.getByRole("tab", { name: "Admin" }).click();
      const report = wizard
        .getByRole("list", { name: "Reports waiting" })
        .getByRole("listitem", { name: /^Report \d+ from Reader$/ });
      await report.getByRole("figure", { name: "Message from Sender" }).waitFor();
      await report.getByRole("button", { name: "Resolve" }).click();
      await report.getByLabel("Note", { exact: true }).fill("Talked to Sender. It was a game.");
      await report.getByRole("button", { name: "Resolve" }).click();
      await report.waitFor({ state: "detached" });
      await wizard.getByRole("checkbox", { name: /^Show resolved/ }).check();
      const resolved = wizard
        .getByRole("list", { name: "Reports resolved" })
        .getByRole("listitem", { name: /^Report \d+ from Reader$/ });
      expect(await resolved.getByRole("figure", { name: "Note" }).textContent()).toBe(
        "NoteTalked to Sender. It was a game.",
      );
      const who = (await (await wizard.request.get(`${base}/api/me`)).json()).name as string;
      expect(await resolved.locator("p").first().textContent()).toMatch(new RegExp(`resolved by ${who} \\S`));
      expect(await resolved.getByRole("button", { name: who, exact: true }).getAttribute("data-part")).toBe("player");
    } finally {
      await senderContext.close();
      await readerContext.close();
      await wizardContext.close();
    }
  });

  it("logged no errors in the browser's console, but those it should", () => {
    const expected = [
      /status of 401/, // expected initial unauthenticated GET /api/me
      /inline style/, // CodeMirror's tab-size inline style blocked by CSP (overridden via theme)
      // Optional newer-server routes that return 404 on older servers.
      /status of 404 .*\[[^\]]*\/(api\/admin\/[^\]]*|api\/invite\/[^\]]*|schedule)\]$/,
      /status of 403 .*\[[^\]]*\/api\/signup\]$/, // expected closed sign-up refusal
      /status of 40[13] .*\[[^\]]*\/api\/login\]$/, // expected disabled-account login refusal
      // Intentionally aborted `/api/me` and `/api/logout` calls from offline/retry tests.
      /(ERR_INTERNET_DISCONNECTED|status of 503) .*\[[^\]]*\/api\/(me|logout)\]$/,
    ];
    expect(problems.filter((p) => !expected.some((e) => e.test(p)))).toEqual([]);
  });
});
