// Mock built-in reference and HTML guide pages served at /guide/.

import { PlainText } from "./types";

/**
 * Render an HTML guide page matching the gateway layout: navigation bar, optional `above` markup, and `<main>`.
 */
export function guidePage(title: string, body: string, above = "", entries = false): PlainText {
  const main = entries ? '<main data-filter="entries">' : "<main>";
  const page =
    `<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>${title} · Moot</title>\n` +
    '<link rel="stylesheet" href="/guide/guide.css">\n<script src="/guide/guide.js" defer></script>\n' +
    "</head>\n<body>\n" +
    '<nav><a href="/guide/">All guides</a><a class="world" href="/">Open Moot</a></nav>\n' +
    `${above}${main}\n${body}</main>\n</body>\n</html>\n`;
  return new PlainText(page, "text/html; charset=utf-8");
}

/** A mock guide page with slug, title, and HTML body content (headings carry IDs). */
export interface MockGuidePage {
  slug: string;
  title: string;
  body: string;
}

/**
 * A guide section. Its landing page shows `about` and lists its `pages`; sections without pages can include extra
 * `landing` HTML with their own headings (as Running a world does).
 */
export interface MockGuideSection {
  slug: string;
  title: string;
  about: string;
  landing?: string;
  pages: MockGuidePage[];
}

/** A builtin entry as returned by `GET /api/commands`: signature and first docstring paragraph. */
export interface MockBuiltin {
  name: string;
  signature: string;
  doc: string;
}

/**
 * Subset of sandbox builtins matching `BUILTIN_STUBS` order (excluding `;`-eval locals `player`, `me`, and `here`).
 */
export const MOCK_BUILTINS: MockBuiltin[] = [
  { name: "PermissionError", signature: "class PermissionError(OSError)", doc: "Raised where a task may not act." },
  {
    name: "Failure",
    signature: "class Failure(SystemExit)",
    doc: "What fail() raises. Catch it with except Failure, which except Exception does not.",
  },
  { name: "notify", signature: "notify(who: Obj, text: object) -> None", doc: "Tells a player a line." },
  {
    name: "create",
    signature: "create(parent: Obj | None, owner: Obj | None = None, location: Obj | None = None) -> Obj",
    doc: "Makes a new object from a prototype, and returns it.",
  },
  { name: "move", signature: "move(what: Obj, where: Obj | None) -> None", doc: "Moves an object into another." },
  { name: "valid", signature: "valid(obj: object) -> bool", doc: "Whether an object exists." },
  { name: "parent", signature: "parent(obj: Obj) -> Obj | None", doc: "The prototype an object is made from." },
  { name: "children", signature: "children(obj: Obj) -> list[Obj]", doc: "The objects made from an object." },
  { name: "owner", signature: "owner(obj: Obj) -> Obj", doc: "Who owns an object." },
  { name: "is_wizard", signature: "is_wizard(obj: Obj) -> bool", doc: "Whether a player is a wizard." },
  {
    name: "set_task_perms",
    signature: "set_task_perms(who: Obj) -> None",
    doc: "Runs the rest of the task with a player's permissions.",
  },
  { name: "caller_perms", signature: "caller_perms() -> Obj", doc: "Whose permissions the calling verb has." },
  { name: "fail", signature: "fail(message: object) -> NoReturn", doc: "Stops the command, and tells the player why." },
  { name: "getprop", signature: "getprop(obj: Obj, name: str) -> Any", doc: "Reads a property a variable names." },
  {
    name: "setprop",
    signature: "setprop(obj: Obj, name: str, value: Any) -> None",
    doc: "Writes a property a variable names.",
  },
  {
    name: "fork",
    signature: "fork(delay: float, obj: Obj, verb: str, /, *args: Any, **kwargs: Any) -> str",
    doc: "Runs a verb later, in a new task. fork(300, this, 'cool') runs this.cool() in five minutes.",
  },
  { name: "suspend", signature: "suspend(seconds: float = 0) -> None", doc: "Waits, then goes on." },
  {
    name: "name_of",
    signature: "name_of(obj: Obj) -> str",
    doc:
      "Returns what the object's get_display_name returns, or its name if that verb raises an error or doesn't " +
      "return a string.",
  },
  {
    name: "make_text",
    signature: "make_text(template: str, /, **fields: Any) -> Text",
    doc: "Makes a line whose names each player sees as they should.",
  },
  {
    name: "ask",
    signature: "ask(prompt: object, who: Obj | None = None) -> str | None",
    doc: "Asks the player a question, waits, and returns their next line as the answer.",
  },
  {
    name: "confirm",
    signature: "confirm(prompt: object, who: Obj | None = None) -> bool",
    doc: "Asks the player yes or no.",
  },
  { name: "recycle", signature: "recycle(obj: Obj) -> None", doc: "Destroys an object for good." },
  {
    name: "chparent",
    signature: "chparent(obj: Obj, parent: Obj | None) -> list[str]",
    doc: "Makes an object a child of another prototype.",
  },
  { name: "connected_players", signature: "connected_players() -> list[Obj]", doc: "The players connected now." },
  { name: "players", signature: "players() -> list[Obj]", doc: "Every player." },
];

/** Build the served URL path for a guide section or page. */
const guideAt = (section: string, page?: string) => (page ? `/guide/${section}/${page}` : `/guide/${section}/`);

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** Render alphabetical HTML entries for the reference builtins page from `MOCK_BUILTINS`. */
function builtinEntries(): string {
  return [...MOCK_BUILTINS]
    .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()))
    .map(
      (b) =>
        `<h2 id="${b.name}"><code>${b.name}</code></h2>\n` +
        `<pre><code>${escapeHtml(b.signature)}</code></pre>\n<p>${escapeHtml(b.doc)}</p>\n`,
    )
    .join("");
}

/**
 * Mock guide sections and pages rendered like the gateway. Headings carry IDs, internal links include legacy
 * section URLs (such as `/guide/building`), and the reference builtins page appends `MOCK_BUILTINS`.
 */
export const MOCK_GUIDE_SECTIONS: MockGuideSection[] = [
  {
    slug: "playing",
    title: "Playing",
    about: "How to find your way about the world, and talk to the people in it.",
    pages: [
      {
        slug: "getting-started",
        title: "Getting started",
        body:
          `<p>Moot is a world made of words. <a href="${guideAt("building", "rooms-and-exits")}">Building</a> is ` +
          'about making rooms and things, and <a href="/guide/programming">Programming</a> about giving them ' +
          "behaviour of your own.</p>\n" +
          '<h2 id="your-first-minutes">Your first minutes</h2>\n<p>Two words are worth knowing from the start:</p>\n' +
          "<ul>\n<li><code>help</code> lists everything you can type where you are.</li>\n" +
          "<li><code>look</code> (or <code>l</code>) shows the room again.</li>\n</ul>\n" +
          "<pre><code>look\nsay hello\n</code></pre>\n" +
          '<h2 id="the-window">The window</h2>\n' +
          "<p>The console is in the middle. Build shows the panes beside it.</p>\n" +
          '<h3 id="on-a-phone">On a phone</h3>\n<p>One pane at a time, with tabs to choose one.</p>\n' +
          '<h2 id="leaving">Leaving</h2>\n<p>Log out from the account menu. Your things stay where they are.</p>\n',
      },
      {
        slug: "talking",
        title: "Talking",
        body:
          "<p>Everyone in the room hears what you say.</p>\n" +
          '<h2 id="saying">Saying</h2>\n<pre><code>say hello\n"hello\n</code></pre>\n' +
          '<h2 id="whispering">Whispering</h2>\n<p>Only the person you whisper to hears it.</p>\n' +
          '<h2 id="paging">Paging</h2>\n<p>A page reaches a player anywhere in the world.</p>\n',
      },
      {
        slug: "getting-about",
        title: "Getting about",
        body:
          "<p>A room's exits take you to other rooms.</p>\n" +
          '<h2 id="exits">Exits</h2>\n<p>Type a direction, such as <code>north</code>, to go through an exit.</p>\n' +
          '<h2 id="home">Home</h2>\n<p><code>home</code> takes you to your home room.</p>\n',
      },
    ],
  },
  {
    slug: "building",
    title: "Building",
    about: "How to make rooms, exits and things, and share them.",
    pages: [
      {
        slug: "rooms-and-exits",
        title: "Rooms and exits",
        body:
          "<p>Everything here was made by a player. To give it behaviour, see " +
          `<a href="${guideAt("programming", "first-steps")}">Programming</a>.</p>\n` +
          '<h2 id="digging">Digging</h2>\n' +
          "<table>\n<thead>\n<tr>\n<th>Command</th>\n<th>What it does</th>\n</tr>\n</thead>\n<tbody>\n" +
          "<tr>\n<td><code>@dig north to The Garden</code></td>\n<td>Makes a room, and a way to it.</td>\n</tr>\n" +
          "</tbody>\n</table>\n" +
          '<h2 id="describing">Describing</h2>\n<p>A description is what someone sees when they look.</p>\n',
      },
      {
        slug: "things",
        title: "Things",
        body:
          "<p>A thing is an object you can carry.</p>\n" +
          '<h2 id="making-things">Making things</h2>\n<pre><code>@create thing named lamp\n</code></pre>\n' +
          '<h2 id="containers">Containers</h2>\n<p>A container holds other things while it is open.</p>\n',
      },
    ],
  },
  {
    slug: "programming",
    title: "Programming",
    about: "How to give objects behaviour of your own, with verbs written in Python.",
    pages: [
      {
        slug: "first-steps",
        title: "First steps",
        body:
          "<p>A verb is a Python function. " +
          'This guide assumes you have read <a href="/guide/building">Building</a>.</p>\n' +
          '<h2 id="a-first-verb">A first verb</h2>\n' +
          '<pre><code class="language-python">def wave():\n    player.tell("You wave.")\n</code></pre>\n' +
          '<h2 id="where-code-runs">Where code runs</h2>\n' +
          "<p>A verb runs in a sandbox, never in the server itself.</p>\n",
      },
      {
        slug: "objects",
        title: "Objects",
        body:
          "<p>Everything in the world is an object, with a number.</p>\n" +
          '<h2 id="properties">Properties</h2>\n' +
          "<p>A property is a value on an object, such as its <code>name</code>.</p>\n" +
          '<h3 id="reading-a-property">Reading a property</h3>\n<pre><code>this.name\n</code></pre>\n' +
          '<h3 id="a-property-a-variable-names">A property a variable names</h3>\n' +
          `<p>Use <a href="${guideAt("reference", "builtins")}#getprop"><code>getprop</code></a> and ` +
          `<a href="${guideAt("reference", "builtins")}#setprop"><code>setprop</code></a>.</p>\n` +
          '<h2 id="names">Names</h2>\n' +
          `<p><a href="${guideAt("reference", "builtins")}#name_of"><code>name_of</code></a> ` +
          "returns what an object's <code>get_display_name</code> returns.</p>\n",
      },
      {
        slug: "commands",
        title: "Commands",
        body:
          "<p>A command is what a player types. A verb's patterns say which lines it takes.</p>\n" +
          '<h2 id="patterns">Patterns</h2>\n<pre><code>rub &lt;this&gt;\n</code></pre>\n' +
          '<h2 id="slots">Slots</h2>\n<p>A slot is a part of a pattern that a player fills in.</p>\n' +
          '<h3 id="slot-types">Slot types</h3>\n<p>A slot takes a thing, a person, a player or text.</p>\n' +
          "<h2 id=\"help\">Help</h2>\n<p>A verb's docstring is what <code>help</code> prints. " +
          `See <a href="${guideAt("programming", "objects")}#properties">Properties</a> too.</p>\n`,
      },
    ],
  },
  {
    slug: "reference",
    title: "Reference",
    about: "What to look up: every builtin, and the limits on a task.",
    pages: [
      { slug: "builtins", title: "Builtins", body: "<p>Every builtin, A to Z.</p>\n" },
      {
        slug: "limits",
        title: "Limits",
        body:
          "<p>What a task may use before it stops.</p>\n" +
          '<h2 id="time">Time</h2>\n<p>A task runs for a few seconds at most.</p>\n' +
          '<h2 id="memory">Memory</h2>\n<p>A task holds a few megabytes at most.</p>\n',
      },
    ],
  },
  {
    slug: "moderating",
    title: "Running a world",
    about:
      'This guide is for the wizards and admins of a world. <a href="/guide/playing">Playing</a> tells players how ' +
      "to gag and how to report.",
    landing:
      '<h2 id="wizards-admins-and-programmers">Wizards, admins and programmers</h2>\n<ul>\n' +
      "<li>A <em>wizard</em> can do anything.</li>\n" +
      "<li>An <em>admin</em> runs the world's players, quotas, invites and reports.</li>\n</ul>\n" +
      '<h2 id="quota">Quota</h2>\n<p>A quota is how many objects a player may have.</p>\n',
    pages: [],
  },
  {
    slug: "lambdamoo",
    title: "For LambdaMOO players",
    about: 'What you know, beside what Moot calls it. <a href="/guide/playing">Playing</a> says the rest.',
    pages: [],
  },
];

/** Return the HTML body for a guide page, appending `MOCK_BUILTINS` on the reference builtins page. */
const pageBody = (section: MockGuideSection, page: MockGuidePage) =>
  section.slug === "reference" && page.slug === "builtins" ? page.body + builtinEntries() : page.body;

/** Extract level-2 and level-3 headings with their IDs from page HTML for the guide index. */
function headingsOf(body: string): { id: string; title: string; level: number }[] {
  return [...body.matchAll(/<h([23]) id="([^"]+)">(.*?)<\/h\1>/g)].map((m) => ({
    id: m[2],
    title: m[3].replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&"),
    level: Number(m[1]),
  }));
}

/** Build the `GET /guide/index.json` payload: sections, pages, headings, and builtin anchors. */
export function mockGuideIndex() {
  return {
    sections: MOCK_GUIDE_SECTIONS.map((s) => ({
      slug: s.slug,
      title: s.title,
      path: guideAt(s.slug),
      headings: headingsOf(s.landing ?? ""),
      pages: s.pages.map((p) => ({
        slug: p.slug,
        title: p.title,
        path: guideAt(s.slug, p.slug),
        headings: headingsOf(pageBody(s, p)),
      })),
    })),
    builtins: [...MOCK_BUILTINS]
      .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()))
      .map((b) => ({ name: b.name, path: `${guideAt("reference", "builtins")}#${b.name}` })),
  };
}

/** Build the "On this page" table of contents nesting level-3 headings under their level-2 parent. */
function tocOf(headings: { id: string; title: string; level: number }[]): string {
  if (headings.length < 2) return "";
  let list = "";
  headings.forEach((h, i) => {
    const next = headings[i + 1]?.level ?? 2;
    list += `<li><a href="#${h.id}">${escapeHtml(h.title)}</a>`;
    if (h.level === 2 && next === 3) list += "\n<ul>\n";
    else list += "</li>\n";
    if (h.level === 3 && next === 2) list += "</ul>\n</li>\n";
  });
  return `<nav class="toc" aria-label="On this page">\n<ul>\n${list}</ul>\n</nav>\n`;
}

/** Split page markup into the `<h1>` title plus lead paragraph, and the remaining body. */
function headOf(title: string, body: string): [string, string] {
  const first = body.match(/^<p>[\s\S]*?<\/p>\n/)?.[0] ?? "";
  return [`<h1>${title}</h1>\n${first}`, body.slice(first.length)];
}

/**
 * Render the mock guide page at `path` matching the gateway layout (breadcrumbs, title and lead paragraph, table of
 * contents when two or more headings exist, remaining body, and prev/next pager). Also accepts legacy landing paths
 * like `/guide/building` and `/guide/building.md`. Returns `null` if no page matches.
 */
export function mockGuide(path: string): PlainText | null {
  const m = path.match(/^\/guide\/([a-z][a-z0-9-]*)(?:\/([a-z][a-z0-9-]*))?(?:\.md|\/)?$/);
  const section = m ? MOCK_GUIDE_SECTIONS.find((s) => s.slug === m[1]) : undefined;
  if (!m || !section) return null;
  const landing = !m[2];
  const crumbs =
    '<nav class="crumbs" aria-label="Where you are"><a href="/guide/">The guides</a>' +
    `<a href="${guideAt(section.slug)}"${landing ? ' aria-current="page"' : ""}>${section.title}</a></nav>\n`;
  const order = [{ title: section.title, path: guideAt(section.slug) }].concat(
    section.pages.map((p) => ({ title: p.title, path: guideAt(section.slug, p.slug) })),
  );
  const at = landing ? 0 : section.pages.findIndex((p) => p.slug === m[2]) + 1;
  if (at < 0 || (!landing && at === 0)) return null;
  const [before, after] = [order[at - 1], order[at + 1]];
  const links =
    (before ? `<a rel="prev" href="${before.path}">${before.title}</a>` : "") +
    (after ? `<a rel="next" href="${after.path}">${after.title}</a>` : "");
  const pager = links ? `<nav class="pager" aria-label="Pages">${links}</nav>\n` : "";
  let title: string;
  let body: string;
  if (landing) {
    const pages = section.pages.map((p) => `<li><a href="${guideAt(section.slug, p.slug)}">${p.title}</a></li>\n`);
    title = section.title;
    body = `<p>${section.about}</p>\n${pages.length ? `<ul>\n${pages.join("")}</ul>\n` : ""}${section.landing ?? ""}`;
  } else {
    const page = section.pages[at - 1];
    title = page.title;
    body = pageBody(section, page);
  }
  const [head, rest] = headOf(title, body);
  const main = `${crumbs}${head}${tocOf(headingsOf(body))}${rest}${pager}`;
  return guidePage(title, main, "", section.slug === "reference"); // Enable the entry filter on reference pages.
}
