"""In-app and standalone Markdown documentation server (`/guide/`).

Renders Markdown guides from `docs/guide/` into HTML pages and serves
`/guide/index.json` combining guide sections, headings, and generated builtin
reference entries (`moot.gateway.reference`) for the browser Guide pane.
"""

from __future__ import annotations

import functools
import html
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mistune
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

_PACKAGE = Path(__file__).resolve().parents[1]  # moot/
# Canonical section order on the index page; any extra sections appear alphabetically afterward.
SECTIONS = ("playing", "building", "programming", "reference", "moderating", "lambdamoo")
LANDING = "index"  # Section landing page stem (index.md).
REFERENCE = "reference"  # Section whose pages enable client-side entry filtering.
BUILTINS = (REFERENCE, "builtins")  # Page whose H2 headings define the builtin index.
_NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")


def guide_dir(package: Path = _PACKAGE) -> Path:
    """Locate the guide Markdown directory (bundled ``moot/guide`` in wheels, else ``docs/guide``)."""
    packaged = package / "guide"
    return packaged if any(packaged.glob(f"*/{LANDING}.md")) else package.parent / "docs" / "guide"


GUIDE_DIR = guide_dir()

# Design tokens mirror web/src/styles/global.css (verified by tests/gateway/test_guide_pages.py).
CSS = """\
:root { color-scheme: light dark; --bg: #faf9f6; --bg-raised: #ffffff; --bg-sunken: #f2f0eb; --fg: #1f1e1c;
  --muted: #6d6961; --rule: #e3e0d8; --accent: #2b5bb0;
  --sans: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  --radius: 6px; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #171716; --bg-raised: #1f1f1d; --bg-sunken: #121211; --fg: #e7e5e0; --muted: #9b968d;
    --rule: #2d2c29; --accent: #8db1ff; }
}
html { background: var(--bg); color: var(--fg); }
body { margin: 0 auto; max-width: 46rem; padding: 1.5rem 1rem 4rem; font: 16px/1.6 var(--sans);
  overflow-wrap: break-word; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
body > nav { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: .5rem 1rem; font-size: .875rem; line-height: 1.4; color: var(--muted);
  border-bottom: 1px solid var(--rule); padding-bottom: .75rem; margin-bottom: 1.5rem; }
nav a[aria-current="page"] { color: var(--fg); font-weight: 600; text-decoration: none; }
nav a.world { display: inline-flex; align-items: center; min-height: 2rem; padding: .3rem .75rem;
  border: 1px solid var(--rule); border-radius: var(--radius); background: var(--bg-raised); color: var(--fg);
  text-decoration: none; white-space: nowrap; }
nav a.world[hidden] { display: none; }
@media (hover: hover) { nav a.world:hover { border-color: var(--accent); } }
a { color: var(--accent); }
h1, h2, h3 { line-height: 1.25; }
h1 { font-size: 2rem; margin: .5rem 0 1rem; }
h2 { font-size: 1.35rem; margin-top: 2.25rem; border-bottom: 1px solid var(--rule); padding-bottom: .25rem; }
h3 { font-size: 1.1rem; margin-top: 1.75rem; }
h2[id], h3[id] { scroll-margin-top: 1rem; }
h2:target, h3:target { background: var(--bg-sunken); border-radius: 4px; }
code, pre { font-family: var(--mono); background: var(--bg-sunken); }
code { font-size: .875em; padding: .1em .3em; border-radius: 4px; }
pre { padding: .75rem 1rem; overflow-x: auto; line-height: 1.5; border-radius: var(--radius); }
pre code { padding: 0; background: none; }
table { border-collapse: collapse; margin: 1rem 0; font-size: .9375rem; display: block; overflow-x: auto; }
th, td { border: 1px solid var(--rule); padding: .35rem .6rem; text-align: left; vertical-align: top; }
blockquote { margin: 1rem 0; padding: .25rem 1rem; border-left: 3px solid var(--rule); color: var(--muted); }
ul.guides { padding-left: 1.2rem; }
ul.guides li { margin: .35rem 0; }
main > nav.crumbs { display: flex; flex-wrap: wrap; gap: .25rem .4rem; font-size: .875rem; line-height: 1.4;
  color: var(--muted); }
nav.crumbs a { color: var(--muted); }
nav.crumbs a + a::before { content: "/"; display: inline-block; margin-right: .4rem; color: var(--rule); }
nav.toc { margin: 1.25rem 0 1.75rem; padding: .75rem 1rem; border: 1px solid var(--rule);
  border-radius: var(--radius); background: var(--bg-raised); font-size: .9rem; line-height: 1.45; }
nav.toc::before { content: "On this page"; display: block; margin-bottom: .4rem; font-weight: 600;
  color: var(--fg); }
nav.toc ul { list-style: none; margin: 0; padding: 0; }
nav.toc li { margin: .2rem 0; }
nav.toc li > ul { display: flex; flex-wrap: wrap; gap: 0 .9rem; padding: 0 0 .15rem 1rem; }
nav.toc > ul:has(> li:nth-child(13)) { display: flex; flex-wrap: wrap; gap: 0 .9rem; }
nav.toc li li { margin: .1rem 0; }
nav.toc a { text-decoration: none; }
@media (hover: hover) { nav.toc a:hover { text-decoration: underline; } }
main > nav.pager { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .75rem;
  margin-top: 3rem; padding-top: 1.25rem; border-top: 1px solid var(--rule); }
nav.pager a { display: flex; flex-direction: column; gap: .1rem; max-width: 100%; padding: .5rem .85rem;
  border: 1px solid var(--rule); border-radius: var(--radius); background: var(--bg-raised);
  text-decoration: none; line-height: 1.35; }
nav.pager a::before { font-size: .8rem; color: var(--muted); }
nav.pager a[rel="prev"]::before { content: "Previous"; }
nav.pager a[rel="next"] { margin-left: auto; text-align: right; }
nav.pager a[rel="next"]::before { content: "Next"; }
@media (hover: hover) { nav.pager a:hover { border-color: var(--accent); } }
form.search { margin: 1.5rem 0 2rem; }
form.search label { display: block; margin-bottom: .35rem; font-weight: 600; }
form.search input { box-sizing: border-box; width: 100%; min-height: 2.5rem; padding: .5rem .75rem;
  border: 1px solid var(--rule); border-radius: var(--radius); background: var(--bg-raised); color: var(--fg);
  font: inherit; }
form.search input:focus { border-color: var(--accent); }
.search-status { margin: .5rem 0 0; font-size: .875rem; color: var(--muted); }
.search-status:empty { display: none; }
ul.results { list-style: none; margin: .5rem 0 0; padding: 0; }
ul.results:empty { display: none; }
ul.results li { padding: .45rem 0; border-bottom: 1px solid var(--rule); }
ul.results a { font-weight: 600; text-decoration: none; }
@media (hover: hover) { ul.results a:hover { text-decoration: underline; } }
ul.results .where { display: block; font-size: .85rem; color: var(--muted); }
section.guide-section h2 a { color: var(--fg); text-decoration: none; }
section.guide-section > p { margin: .25rem 0 .5rem; color: var(--muted); }
main > [hidden] { display: none; }
form.filter { position: sticky; top: 0; z-index: 1; display: flex; flex-wrap: wrap; align-items: center;
  gap: .4rem .75rem; margin: 1rem 0 1.25rem; padding: .6rem 0; background: var(--bg);
  border-bottom: 1px solid var(--rule); }
form.filter > label:first-child { font-weight: 600; }
form.filter input[type="search"] { flex: 1 1 12rem; box-sizing: border-box; min-height: 2.25rem;
  padding: .4rem .7rem; border: 1px solid var(--rule); border-radius: var(--radius);
  background: var(--bg-raised);
  color: var(--fg); font: inherit; }
form.filter input[type="search"]:focus { border-color: var(--accent); }
.filter-descriptions { display: inline-flex; align-items: center; gap: .35rem; font-size: .9rem; }
.filter-descriptions input { width: 1rem; height: 1rem; margin: 0; accent-color: var(--accent); }
.filter-count { flex-basis: 100%; margin: 0; font-size: .85rem; color: var(--muted); }
@media (min-width: 66rem) {
  body:has(main > nav.toc) { margin-left: max(1rem, calc(50% - 32rem)); }
  main > nav.toc { position: fixed; top: 1.5rem; left: calc(50% + 17rem); width: 14rem;
    max-height: calc(100vh - 3rem); overflow-y: auto; box-sizing: border-box; margin: 0; }
  nav.toc li > ul, nav.toc > ul:has(> li:nth-child(13)) { display: block; padding-bottom: 0; }
}
"""

# Hides the "Open Moot" nav link when the guide was opened from the world tab.
WORLD_SCRIPT = """\
// The guides' script (moot.gateway.guide). In a tab the world opened, it hides Open Moot, the nav's link to
// the world's page: the player goes back to the world's tab themselves, and the link would open the world a
// second time, here, which would take the player's one connection from that tab.
"use strict";
(() => {
  const link = document.querySelector("nav a.world");
  if (!link) return;

  /** Whether the window that opened this tab is open on the world's page, on this site. */
  function fromWorld() {
    try {
      const opener = window.opener;
      const here = opener && !opener.closed && opener.location.origin === location.origin;
      return Boolean(here && opener.location.pathname === "/");
    } catch {
      return false; // on another site, whose address this page can't read
    }
  }

  // Asked again whenever the tab is shown: the world's tab may have closed meanwhile.
  const update = () => {
    link.hidden = fromWorld();
  };
  update();
  document.addEventListener("visibilitychange", update);
  window.addEventListener("focus", update);
  window.addEventListener("pageshow", update);
})();
"""

# Client-side search over /guide/index.json. guideEntries/guideSearch are top-level for Node tests.
SEARCH_SCRIPT = """\
// The index's search (moot.gateway.guide): headings, page titles and builtin names, from /guide/index.json,
// matched as they are typed. Each word typed must start a word of what it finds.

/** What the search looks through, from the index's data: each {title, where, path, kind}. */
function guideEntries(index) {
  const out = [];
  for (const section of index.sections || []) {
    out.push({ title: section.title, where: "Section", path: section.path, kind: 0 });
    for (const heading of section.headings || []) {
      const path = section.path + "#" + heading.id;
      out.push({ title: heading.title, where: section.title, path, kind: 2 });
    }
    for (const page of section.pages || []) {
      out.push({ title: page.title, where: section.title, path: page.path, kind: 0 });
      for (const heading of page.headings || []) {
        const where = page.title + " \\u00b7 " + section.title;
        out.push({ title: heading.title, where, path: page.path + "#" + heading.id, kind: 2 });
      }
    }
  }
  for (const builtin of index.builtins || []) {
    out.push({ title: builtin.name, where: "Builtin", path: builtin.path, kind: 1 });
  }
  return out;
}

/** Whether `word` starts `text` or starts a word of it: after anything but a letter, a digit or `_`. */
function guideStarts(text, word) {
  for (let at = text.indexOf(word); at >= 0; at = text.indexOf(word, at + 1)) {
    if (at === 0 || !/[a-z0-9_]/.test(text[at - 1])) return true;
  }
  return false;
}

/** The entries that `query` finds, the best first, at most `most`: a title that is the query, then one that
 * starts with it, then any whose words the query's words start; pages before builtins before headings. A
 * place found twice, as a builtin's heading is, is the first of them. */
function guideSearch(entries, query, most = 20) {
  const typed = query.toLowerCase().trim();
  const words = typed.split(/\\s+/).filter(Boolean);
  if (!words.length) return [];
  const found = [];
  entries.forEach((entry, order) => {
    const title = entry.title.toLowerCase();
    if (!words.every((word) => guideStarts(title, word))) return;
    const rank = title === typed ? 0 : title.startsWith(typed) ? 1 : 2;
    found.push({ entry, rank, order });
  });
  found.sort((a, b) => a.rank - b.rank || a.entry.kind - b.entry.kind || a.order - b.order);
  const paths = new Set();
  const once = found.filter((f) => !paths.has(f.entry.path) && paths.add(f.entry.path));
  return once.slice(0, most).map((f) => f.entry);
}

(() => {
  if (typeof document === "undefined") return;
  const form = document.querySelector("form.search");
  if (!form) return;
  const box = form.querySelector("input");
  const list = form.querySelector("ul.results");
  const status = form.querySelector(".search-status");
  let entries = null;

  async function load() {
    if (entries === null) {
      const reply = await fetch("/guide/index.json");
      entries = guideEntries(await reply.json());
    }
    return entries;
  }

  function show(found, typed) {
    list.replaceChildren();
    for (const entry of found) {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = entry.path;
      link.textContent = entry.title;
      if (entry.kind === 1) {
        const code = document.createElement("code");
        code.textContent = entry.title;
        link.replaceChildren(code);
      }
      const where = document.createElement("span");
      where.className = "where";
      where.textContent = entry.where;
      item.append(link, where);
      list.append(item);
    }
    status.textContent = !typed ? "" : found.length ? "" : "Nothing in the guides matches that.";
  }

  async function search() {
    const typed = box.value;
    let found = [];
    try {
      found = guideSearch(await load(), typed);
    } catch {
      status.textContent = "The search could not load. Try again.";
      return;
    }
    if (box.value === typed) show(found, typed.trim());
  }

  form.hidden = false;
  box.addEventListener("input", search);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const first = list.querySelector("a");
    if (first) first.click();
  });
  if (box.value) search();
})();
"""

# Client-side entry filter for reference pages. guideMatches is top-level for Node tests.
FILTER_SCRIPT = """\
// A reference page's filter (moot.gateway.guide): it keeps only the entries, each a level 2 heading and what
// follows it, whose heading has every word typed, or whose text too with "Search descriptions too". The
// page reads in full without it.

/** Whether every word of `query` is in an entry's `heading`, or in its `text` too with `descriptions`,
 * ignoring case. */
function guideMatches(heading, text, query, descriptions) {
  const words = query.toLowerCase().split(/\\s+/).filter(Boolean);
  const where = (descriptions ? heading + "\\n" + text : heading).toLowerCase();
  return words.every((word) => where.includes(word));
}

(() => {
  if (typeof document === "undefined") return;
  const main = document.querySelector('main[data-filter="entries"]');
  if (!main) return;
  const entries = [];
  let current = null;
  for (const element of Array.from(main.children)) {
    if (element.tagName === "H2") {
      current = { heading: element, parts: [element] };
      entries.push(current);
    } else if (element.matches("nav.pager")) {
      current = null;
    } else if (current) {
      current.parts.push(element);
    }
  }
  if (entries.length < 2) return;
  const toc = main.querySelector("nav.toc");
  for (const entry of entries) {
    entry.title = entry.heading.textContent;
    entry.text = entry.parts.slice(1).map((part) => part.textContent).join("\\n");
    const id = entry.heading.id;
    const link = toc && id ? toc.querySelector(`a[href="#${CSS.escape(id)}"]`) : null;
    entry.item = link ? link.closest("li") : null;
  }

  const form = document.createElement("form");
  form.className = "filter";
  form.setAttribute("role", "search");
  const label = document.createElement("label");
  label.htmlFor = "guide-filter";
  label.textContent = "Filter";
  const box = document.createElement("input");
  box.id = "guide-filter";
  box.type = "search";
  box.autocomplete = "off";
  box.spellcheck = false;
  const wide = document.createElement("input");
  wide.type = "checkbox";
  const widen = document.createElement("label");
  widen.className = "filter-descriptions";
  widen.append(wide, " Search descriptions too");
  const count = document.createElement("p");
  count.className = "filter-count";
  count.setAttribute("aria-live", "polite");
  form.append(label, box, widen, count);
  main.insertBefore(form, toc && toc.parentElement === main ? toc : entries[0].heading);

  function apply() {
    const query = box.value;
    let shown = 0;
    for (const entry of entries) {
      const keep = !query.trim() || guideMatches(entry.title, entry.text, query, wide.checked);
      for (const part of entry.parts) part.hidden = !keep;
      if (entry.item) entry.item.hidden = !keep;
      if (keep) shown += 1;
    }
    count.textContent = shown + " of " + entries.length;
  }

  function clear() {
    if (!box.value) return;
    box.value = "";
    apply();
  }

  box.addEventListener("input", apply);
  wide.addEventListener("change", apply);
  box.addEventListener("keydown", (event) => {
    if (event.key === "Escape") clear();
  });
  form.addEventListener("submit", (event) => event.preventDefault());
  // A link to an entry lands on it, though the filter hid it: following one shows them all.
  window.addEventListener("hashchange", () => {
    if (!box.value) return;
    clear();
    const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (target) target.scrollIntoView();
  });
  apply();
})();
"""

SCRIPT = WORLD_SCRIPT + "\n" + SEARCH_SCRIPT + "\n" + FILTER_SCRIPT


@dataclass(frozen=True)
class Heading:
    """An H2 or H3 heading extracted from a guide page."""

    id: str
    title: str
    level: int

    def entry(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "level": self.level}


@dataclass(frozen=True)
class Rendered:
    """Rendered Markdown output: page title, HTML body, H2/H3 headings, and outbound link URLs."""

    title: str
    body: str
    headings: tuple[Heading, ...]
    links: tuple[str, ...]


def slug(text: str) -> str:
    """Convert heading text into a lowercase ASCII hyphenated slug (defaulting to ``section``)."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


_TAG = re.compile(r"<[^>]*>")
_OWN_ID = re.compile(r"\s*\{#([A-Za-z_][A-Za-z0-9_-]{0,60})\}\s*$")  # Explicit anchor, e.g. {#name}.


def plain(markup: str) -> str:
    """Strip HTML tags, unescape entities, and collapse whitespace."""
    return " ".join(html.unescape(_TAG.sub("", markup)).split())


class _Renderer(mistune.HTMLRenderer):
    """Mistune HTML renderer with safe external links and automatic heading anchors.

    External links get ``target="_blank" rel="noopener noreferrer"`` so third-party pages
    cannot access ``window.opener``. Records the first H1 as the title and assigns unique
    IDs to H2/H3 headings (or any heading with an explicit ``{#id}`` suffix).
    """

    def __init__(self) -> None:
        super().__init__(escape=True)
        self.title: str | None = None
        self.headings: list[Heading] = []
        self.links: list[str] = []
        self._ids: set[str] = set()

    def link(self, text: str, url: str, title: str | None = None) -> str:
        self.links.append(url)
        out = super().link(text, url, title)
        if re.match(r"(https?:)?//", url, re.I):
            out = out.replace("<a ", '<a target="_blank" rel="noopener noreferrer" ', 1)
        return out

    def heading(self, text: str, level: int, **attrs: Any) -> str:
        own = _OWN_ID.search(text)
        if own:
            text = text[: own.start()]
        title = plain(text)
        if level == 1 and self.title is None:
            self.title = title
        if own is None and level not in (2, 3):
            return f"<h{level}>{text}</h{level}>\n"
        anchor = own.group(1) if own else self._unique(slug(title))
        self._ids.add(anchor)
        if level in (2, 3):
            self.headings.append(Heading(anchor, title, level))
        return f'<h{level} id="{anchor}">{text}</h{level}>\n'

    def _unique(self, anchor: str) -> str:
        if anchor not in self._ids:
            return anchor
        n = 2
        while f"{anchor}-{n}" in self._ids:
            n += 1
        return f"{anchor}-{n}"


def render(text: str, name: str = "") -> Rendered:
    """Render Markdown ``text`` to HTML, falling back to ``name`` if there is no H1 title."""
    renderer = _Renderer()
    body = mistune.create_markdown(renderer=renderer, plugins=["table", "strikethrough"])(text)
    assert isinstance(body, str)
    title = renderer.title or name.replace("-", " ").capitalize()
    return Rendered(title, body, tuple(renderer.headings), tuple(renderer.links))


@functools.lru_cache(maxsize=64)
def _render_file(path: Path, mtime: int) -> Rendered:
    """Cached ``render()`` for the file at ``path``, keyed by ``mtime``."""
    return render(path.read_text(encoding="utf-8"), path.stem)


def _page(title: str, body: str, *, index: bool = False, entries: bool = False) -> str:
    """Wrap ``body`` in the full guide HTML document shell.

    Set ``index=True`` for the top-level guide index and ``entries=True`` to enable
    client-side entry filtering on reference pages.
    """
    current = ' aria-current="page"' if index else ""
    filtered = ' data-filter="entries"' if entries else ""
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)} · Moot</title>\n"
        '<link rel="stylesheet" href="/guide/guide.css">\n'
        '<script src="/guide/guide.js" defer></script>\n'
        '<link rel="icon" href="/favicon.svg?v=3" type="image/svg+xml">\n</head>\n<body>\n'
        f'<nav><a href="/guide/"{current}>All guides</a><a class="world" href="/">Open Moot</a></nav>\n'
        f"<main{filtered}>\n{body}</main>\n</body>\n</html>\n"
    )


@functools.lru_cache(maxsize=4)
def page(title: str, text: str) -> str:
    """Render standalone Markdown ``text`` (such as world terms) into a styled HTML page."""
    body = render(text).body
    if re.search(r"^#\s+\S", text, re.M) is None:
        body = f"<h1>{html.escape(title)}</h1>\n{body}"
    return _page(title, body)


# -- site index and rendering ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """A rendered guide page (section landing pages have ``slug == ""``)."""

    section: str
    slug: str
    title: str
    path: str
    body: str
    headings: tuple[Heading, ...]

    def entry(self) -> dict[str, Any]:
        """Serialize the page for ``/guide/index.json``."""
        headings = [h.entry() for h in self.headings]
        return {"slug": self.slug, "title": self.title, "path": self.path, "headings": headings}

    def blurb(self) -> str:
        """Extract the first HTML paragraph immediately following ``</h1>`` as a section blurb."""
        found = re.search(r"</h1>\n<p>(.*?)</p>\n", self.body, re.S)
        return found.group(1) if found else ""


@dataclass(frozen=True)
class Section:
    """A guide section containing its landing page and ordered child pages."""

    slug: str
    title: str
    path: str
    landing: Page
    pages: tuple[Page, ...]

    def entry(self) -> dict[str, Any]:
        """Serialize the section for ``/guide/index.json``."""
        return {
            "slug": self.slug,
            "title": self.title,
            "path": self.path,
            "pages": [p.entry() for p in self.pages],
            "headings": [h.entry() for h in self.landing.headings],
        }


@dataclass(frozen=True)
class Site:
    """Complete guide site snapshot: ordered sections and sorted builtin anchor names."""

    sections: tuple[Section, ...]
    builtins: tuple[str, ...]

    def section(self, name: str) -> Section | None:
        return next((s for s in self.sections if s.slug == name), None)

    def index(self) -> dict[str, Any]:
        """Build the JSON payload served by ``GET /guide/index.json``."""
        path = f"/guide/{BUILTINS[0]}/{BUILTINS[1]}#"
        return {
            "sections": [s.entry() for s in self.sections],
            "builtins": [{"name": name, "path": path + name} for name in self.builtins],
        }


def _state(directory: Path) -> tuple[tuple[str, int], ...]:
    """Return a sorted cache key of ``(relative_path, mtime_ns)`` for all guide Markdown files."""
    out = []
    try:
        sections = list(os.scandir(directory))
    except FileNotFoundError:
        return ()
    for section in sections:
        if section.is_dir() and _NAME.fullmatch(section.name):
            for entry in os.scandir(section.path):
                if entry.name.endswith(".md") and entry.is_file():
                    out.append((f"{section.name}/{entry.name}", entry.stat().st_mtime_ns))
    return tuple(sorted(out))


@functools.lru_cache(maxsize=8)
def _site(directory: Path, state: tuple[tuple[str, int], ...]) -> Site:
    """Build and cache a ``Site`` from ``directory`` for the file snapshot ``state``."""
    files: dict[str, list[str]] = {}
    for name, _mtime in state:
        section, _, stem = name.removesuffix(".md").partition("/")
        if stem == LANDING or _NAME.fullmatch(stem):
            files.setdefault(section, []).append(stem)
    names = [s for s in SECTIONS if LANDING in files.get(s, ())]
    names += sorted(s for s in files if s not in SECTIONS and LANDING in files[s])
    mtimes = dict(state)
    sections = []
    for name in names:

        def made(stem: str, section: str = name) -> Page:
            file = directory / section / f"{stem}.md"
            done = _render_file(file, mtimes[f"{section}/{stem}.md"])
            slug_ = "" if stem == LANDING else stem
            return Page(section, slug_, done.title, f"/guide/{section}/{slug_}", done.body, done.headings)

        landing = made(LANDING)
        linked = re.compile(rf"/guide/{re.escape(name)}/([a-z][a-z0-9-]*?)(?:\.md)?(?:#.*)?$")
        stems = [s for s in files[name] if s != LANDING]
        order: list[str] = []
        for url in _render_file(directory / name / f"{LANDING}.md", mtimes[f"{name}/{LANDING}.md"]).links:
            found = linked.match(url)
            if found and found.group(1) in stems and found.group(1) not in order:
                order.append(found.group(1))
        order += sorted(s for s in stems if s not in order)
        sections.append(Section(name, landing.title, landing.path, landing, tuple(made(s) for s in order)))
    builtins: tuple[str, ...] = ()
    for section in sections:
        if section.slug == BUILTINS[0]:
            for p in section.pages:
                if p.slug == BUILTINS[1]:
                    names_ = [h.id for h in p.headings if h.level == 2]
                    builtins = tuple(sorted(names_, key=lambda n: (n.lower(), n)))
    return Site(tuple(sections), builtins)


def _crumbs(section: Section, landing: bool) -> str:
    current = ' aria-current="page"' if landing else ""
    return (
        '<nav class="crumbs" aria-label="Where you are"><a href="/guide/">The guides</a>'
        f'<a href="{section.path}"{current}>{html.escape(section.title)}</a></nav>\n'
    )


def _toc(headings: tuple[Heading, ...]) -> str:
    """Build a nested H2/H3 table of contents, or ``""`` if fewer than two headings exist."""
    if len(headings) < 2:
        return ""
    groups: list[tuple[Heading, list[Heading]]] = []
    for h in headings:
        if h.level == 2 or not groups:
            groups.append((h, []))
        else:
            groups[-1][1].append(h)

    def item(h: Heading, under: list[Heading]) -> str:
        nested = "".join(item(u, []) for u in under)
        inner = f"<ul>{nested}</ul>" if nested else ""
        return f'<li><a href="#{h.id}">{html.escape(h.title, quote=False)}</a>{inner}</li>'

    links = "".join(item(h, under) for h, under in groups)
    return f'<nav class="toc" aria-label="On this page"><ul>{links}</ul></nav>\n'


def _with_toc(body: str, toc: str) -> str:
    """Insert ``toc`` after the page H1 and optional lead paragraph."""
    if not toc:
        return body
    found = re.match(r"(.*?</h1>\n(?:<p>.*?</p>\n)?)", body, re.S)
    at = found.end() if found else 0
    return body[:at] + toc + body[at:]


def _pager(section: Section, current: Page) -> str:
    """Render previous/next navigation links for ``current`` within ``section``."""
    order = [section.landing, *section.pages]
    at = next(i for i, p in enumerate(order) if p.slug == current.slug)
    links = []
    if at > 0:
        links.append(f'<a rel="prev" href="{order[at - 1].path}">{html.escape(order[at - 1].title)}</a>')
    if at + 1 < len(order):
        links.append(f'<a rel="next" href="{order[at + 1].path}">{html.escape(order[at + 1].title)}</a>')
    return f'<nav class="pager" aria-label="Pages">{"".join(links)}</nav>\n' if links else ""


def guide_page(section: Section, current: Page) -> str:
    """Render a complete guide page with breadcrumbs, table of contents, and pager."""
    body = _with_toc(current.body, _toc(current.headings))
    main = _crumbs(section, current.slug == "") + body + _pager(section, current)
    return _page(current.title, main, entries=section.slug == REFERENCE)


INTRO = (
    "How to play Moot, build in it, program it and run it, in plain words. "
    "In the world, <code>help</code> says what you can type where you are."
)
SEARCH = (
    '<form class="search" role="search" hidden>\n'
    '<label for="guide-search">Search the guides</label>\n'
    '<input id="guide-search" type="search" autocomplete="off" spellcheck="false" '
    'placeholder="A heading, a page or a builtin">\n'
    '<p class="search-status" aria-live="polite"></p>\n'
    '<ul class="results"></ul>\n'
    "</form>\n"
)


def index_page(site: Site) -> str:
    """Render the ``/guide/`` index page listing all sections, pages, and the search box."""
    parts = [f"<h1>The guides</h1>\n<p>{INTRO}</p>\n", SEARCH]
    used: list[str] = []
    for section in site.sections:
        anchor = slug(section.title)
        anchor += f"-{used.count(anchor) + 1}" if anchor in used else ""
        used.append(slug(section.title))
        pages = "".join(f'<li><a href="{p.path}">{html.escape(p.title)}</a></li>' for p in section.pages)
        parts.append(
            f'<section class="guide-section">\n<h2 id="{anchor}"><a href="{section.path}">'
            f"{html.escape(section.title)}</a></h2>\n"
            + (f"<p>{section.landing.blurb()}</p>\n" if section.landing.blurb() else "")
            + (f'<ul class="guides">{pages}</ul>\n' if pages else "")
            + "</section>\n"
        )
    return _page("The guides", "".join(parts), index=True)


class Guides:
    """HTTP route handlers for serving Markdown guides from ``directory``."""

    def __init__(self, directory: str | Path = GUIDE_DIR):
        self.directory = Path(directory)

    def site(self) -> Site:
        return _site(self.directory, _state(self.directory))

    async def index(self, request: Request) -> Response:
        return _html(index_page(self.site()))

    async def index_json(self, request: Request) -> Response:
        body = json.dumps(self.site().index(), ensure_ascii=False, separators=(",", ":"))
        return Response(body, media_type="application/json", headers={"Cache-Control": "no-cache"})

    async def section(self, request: Request) -> Response:
        """Redirect ``/guide/<section>`` (with optional legacy ``.md`` suffix) to ``/guide/<section>/``."""
        name = request.path_params["section"].removesuffix(".md")
        if _NAME.fullmatch(name) and self.site().section(name) is not None:
            return RedirectResponse(f"/guide/{name}/", 308)
        return _missing()

    async def landing(self, request: Request) -> Response:
        section = self.site().section(request.path_params["section"])
        if section is None:
            return _missing()
        return _html(guide_page(section, section.landing))

    async def guide(self, request: Request) -> Response:
        section = self.site().section(request.path_params["section"])
        name = request.path_params["page"].removesuffix(".md")
        found = next((p for p in section.pages if p.slug == name), None) if section else None
        if section is None or found is None:
            return _missing()
        return _html(guide_page(section, found))

    async def css(self, request: Request) -> Response:
        return Response(CSS, media_type="text/css", headers={"Cache-Control": "no-cache"})

    async def script(self, request: Request) -> Response:
        return Response(SCRIPT, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


def _missing() -> HTMLResponse:
    return _html(_page("No such guide", "<h1>No such guide</h1>\n"), 404)


def _html(text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(text, status_code=status, headers={"Cache-Control": "no-cache"})


def routes(guides: Guides) -> list[Route]:
    return [
        Route("/guide", lambda request: RedirectResponse("/guide/", 308), methods=["GET"]),
        Route("/guide/", guides.index, methods=["GET"]),
        Route("/guide/index.json", guides.index_json, methods=["GET"]),
        Route("/guide/guide.css", guides.css, methods=["GET"]),
        Route("/guide/guide.js", guides.script, methods=["GET"]),
        Route("/guide/{section}", guides.section, methods=["GET"]),
        Route("/guide/{section}/", guides.landing, methods=["GET"]),
        Route("/guide/{section}/{page}", guides.guide, methods=["GET"]),
    ]
