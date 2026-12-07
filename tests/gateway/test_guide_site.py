"""Tests for the guide site structure, navigation, links, search index, and reference filtering."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser

import pytest
from conftest import REPO_ROOT
from starlette.applications import Starlette
from starlette.testclient import TestClient
from writing_helpers import problems

from moot.gateway import reference
from moot.gateway.guide import FILTER_SCRIPT, SEARCH_SCRIPT, Guides, guide_dir, routes, slug

GUIDES = REPO_ROOT / "docs" / "guide"
SECTIONS = ["playing", "building", "programming", "reference", "moderating", "lambdamoo"]
TITLES = ["Playing", "Building", "Programming", "Reference", "Running a world", "For LambdaMOO players"]


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(Starlette(routes=routes(Guides(GUIDES))))


@pytest.fixture(scope="module")
def index(client: TestClient) -> dict:
    reply = client.get("/guide/index.json")
    assert reply.status_code == 200 and reply.headers["content-type"].startswith("application/json")
    return reply.json()


def every_path(index: dict) -> list[str]:
    """Return URL paths for every section index and guide page in reading order."""
    return [path for s in index["sections"] for path in [s["path"], *(p["path"] for p in s["pages"])]]


class Parts(HTMLParser):
    """Lightweight HTML parser recording elements, attributes, text, and headings on a guide page."""

    def __init__(self, text: str):
        super().__init__()
        self.elements: list[dict] = []
        self.open: list[dict] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        element = {"tag": tag, "attrs": dict(attrs), "text": "", "in": [e["tag"] for e in self.open]}
        element["classes"] = [e["attrs"].get("class") for e in self.open]
        self.elements.append(element)
        if tag not in ("meta", "link", "br", "hr", "input", "img"):
            self.open.append(element)

    def handle_endtag(self, tag: str) -> None:
        while self.open:
            if self.open.pop()["tag"] == tag:
                break

    def handle_data(self, data: str) -> None:
        for element in self.open:
            element["text"] += data

    def nav(self, kind: str) -> dict | None:
        found = [e for e in self.elements if e["tag"] == "nav" and e["attrs"].get("class") == kind]
        assert len(found) <= 1, kind
        return found[0] if found else None

    def links_in(self, kind: str) -> list[dict]:
        return [e for e in self.elements if e["tag"] == "a" and kind in e["classes"]]


def test_the_sections_are_the_contracts_in_order_each_with_its_pages(index):
    assert [s["slug"] for s in index["sections"]] == SECTIONS
    assert [s["title"] for s in index["sections"]] == TITLES
    pages = {s["slug"]: [p["slug"] for p in s["pages"]] for s in index["sections"]}
    assert pages == {
        "playing": ["getting-started", "talking", "messages", "getting-about", "yourself", "unkind"],
        "building": ["rooms", "things", "sharing"],
        "programming": [
            "first-steps", "objects", "commands", "events", "display", "texts", "changing-rooms",
            "permissions", "time",
        ],
        "reference": ["builtins", "commands", "slot-types", "events", "messages", "objects", "limits"],
        "moderating": [],
        "lambdamoo": [],
    }  # fmt: skip
    # Every markdown file in a section appears exactly once in that section's index.
    for s in index["sections"]:
        files = sorted(p.stem for p in (GUIDES / s["slug"]).glob("*.md") if p.stem != "index")
        assert sorted(p["slug"] for p in s["pages"]) == files, s["slug"]
        landing = (GUIDES / s["slug"] / "index.md").read_text()
        listed = re.findall(rf"^- \[([^\]]+)\]\(/guide/{s['slug']}/([a-z-]+)\): \S", landing, re.M)
        assert listed == [(p["title"], p["slug"]) for p in s["pages"]], s["slug"]
    assert not list(GUIDES.glob("*.md"))  # no stray top-level legacy guide markdown files


def test_each_page_says_first_what_it_covers_and_the_hand_written_ones_are_shortish(client, index):
    # Every page opens with an intro paragraph below its title and stays within target length bounds.
    for path in every_path(index):
        parts = Parts(client.get(path).text)
        main = [e for e in parts.elements if "main" in e["in"] and e["in"][-1] == "main"]
        tags = [e["tag"] for e in main if e["tag"] != "nav"]
        assert tags[:2] == ["h1", "p"], path
    generated = {f"reference/{name}.md" for name in reference.PAGES}
    for page in GUIDES.glob("*/*.md"):
        name = f"{page.parent.name}/{page.name}"
        if name not in generated and page.stem != "index":
            assert len(page.read_text().splitlines()) <= 360, name


def test_every_page_renders_and_every_link_between_guides_and_each_id_it_names_resolves(client, index):
    pages = {"/guide/": Parts(client.get("/guide/").text)}
    for path in every_path(index):
        reply = client.get(path)
        assert reply.status_code == 200, path
        pages[path] = Parts(reply.text)
    ids = {
        path: {e["attrs"]["id"] for e in parts.elements if "id" in e["attrs"]}
        for path, parts in pages.items()
    }
    checked = 0
    for path, parts in pages.items():
        for link in [e for e in parts.elements if e["tag"] == "a" and "main" in e["in"]]:
            href = link["attrs"]["href"]
            assert not re.search(r"\.md(#|$)", href), (path, href)  # use route paths, never .md links
            if re.match(r"(https?:)?//", href):
                continue
            target, _, anchor = href.partition("#")
            target = target or path
            assert target.startswith("/guide/"), (path, href)
            assert target in pages, (path, href)
            if anchor:
                assert anchor in ids[target], (path, href)
            checked += 1
    assert checked > 600  # sanity floor on total verified internal links


def test_the_old_addresses_reach_their_sections_landing_page(client):
    for name, title in zip(SECTIONS, TITLES, strict=True):
        moved = client.get(f"/guide/{name}", follow_redirects=False)
        assert (moved.status_code, moved.headers["location"]) == (308, f"/guide/{name}/"), name
        page = client.get(f"/guide/{name}")
        assert page.status_code == 200 and f"<h1>{html.escape(title)}</h1>" in page.text, name
    for name in ("playing", "building", "programming", "moderating", "lambdamoo"):  # legacy top-level routes
        moved = client.get(f"/guide/{name}.md", follow_redirects=False)
        assert (moved.status_code, moved.headers["location"]) == (308, f"/guide/{name}/"), name
    for page in ("/guide/programming/commands", "/guide/programming/commands.md"):
        assert "<h1>Commands</h1>" in client.get(page).text, page


def test_every_heading_of_level_2_and_3_has_its_id_and_each_builtin_its_name(client, index):
    for path in every_path(index):
        parts = Parts(client.get(path).text)
        headings = [e for e in parts.elements if e["tag"] in ("h2", "h3") and "main" in e["in"]]
        seen: list[str] = []
        for h in headings:
            got = h["attrs"].get("id")
            assert got, (path, h["text"])
            if path == "/guide/reference/builtins" and h["tag"] == "h2":
                assert got == h["text"].strip(), (path, got)  # exact heading text match
            else:
                base = slug(" ".join(h["text"].split()))
                count = seen.count(base)
                assert got == (base if not count else f"{base}-{count + 1}"), (path, h["text"], got)
            seen.append(slug(" ".join(h["text"].split())))
        assert len({h["attrs"]["id"] for h in headings}) == len(headings), path
    assert (
        slug("Python's modules") == "python-s-modules"
        and slug("@commands, help and Tab") == "commands-help-and-tab"
    )
    assert slug("  --A  b--  ") == "a-b" and slug("Été") == "t"
    # Verify headings on the top-level /guide/ index page as well.
    parts = Parts(client.get("/guide/").text)
    assert [e["attrs"]["id"] for e in parts.elements if e["tag"] == "h2"] == [slug(t) for t in TITLES]
    page = client.get("/guide/reference/builtins").text
    assert '<h2 id="name_of"><code>name_of</code></h2>' in page and "{#" not in page


def test_a_pages_crumbs_link_the_index_and_its_section(client, index):
    for section in index["sections"]:
        for page in [None, *section["pages"]]:
            path = page["path"] if page else section["path"]
            parts = Parts(client.get(path).text)
            crumbs = parts.nav("crumbs")
            assert crumbs and crumbs["attrs"]["aria-label"] == "Where you are" and crumbs["in"][-1] == "main"
            links = parts.links_in("crumbs")
            assert [(a["attrs"]["href"], a["text"]) for a in links] == [
                ("/guide/", "The guides"),
                (section["path"], section["title"]),
            ], path
            current = [a["attrs"].get("aria-current") for a in links]
            assert current == [None, "page" if page is None else None], path
            first = next(e for e in parts.elements if e["tag"] in ("nav", "h1") and "main" in e["in"])
            assert first["attrs"].get("class") == "crumbs", path  # breadcrumbs precede h1
    assert Parts(client.get("/guide/").text).nav("crumbs") is None  # root guide index has no breadcrumbs


def test_a_pages_contents_link_its_headings_of_level_2_and_under_each_its_level_3(client, index):
    pages = [(p["path"], p["headings"]) for s in index["sections"] for p in s["pages"]]
    pages += [(s["path"], s["headings"]) for s in index["sections"]]
    with_toc = 0
    for path, headings in pages:
        text = client.get(path).text
        toc = re.search(r'<nav class="toc" aria-label="On this page">(.*?)</nav>', text)
        if len(headings) < 2:
            assert toc is None and 'class="toc"' not in text, path
            continue
        with_toc += 1
        expected = ""
        for i, h in enumerate(headings):
            nxt = headings[i + 1]["level"] if i + 1 < len(headings) else 2
            link = f'<a href="#{h["id"]}">{html.escape(h["title"], quote=False)}</a>'
            if h["level"] == 2 or i == 0:
                expected += f"<li>{link}" + ("<ul>" if nxt == 3 else "</li>")
            else:
                expected += f"<li>{link}</li>" + ("</ul></li>" if nxt == 2 else "")
        assert toc and toc.group(1) == f"<ul>{expected}</ul>", path
        # TOC appears inside <main> immediately after the h1 and intro paragraph.
        assert re.search(r"</h1>\n<p>.*?</p>\n<nav class=\"toc\"", text, re.S), path
    assert with_toc > 20
    builtins = [h for h in next(p for p in pages if p[0] == "/guide/reference/builtins")[1]]
    assert [h["title"] for h in builtins] == [b["name"] for b in index["builtins"]]  # one link per builtin


def test_a_pages_pager_links_the_pages_before_and_after_it_in_its_section(client, index):
    for section in index["sections"]:
        order = [section["path"], *(p["path"] for p in section["pages"])]
        titles = [section["title"], *(p["title"] for p in section["pages"])]
        for at, path in enumerate(order):
            parts = Parts(client.get(path).text)
            pager = parts.nav("pager")
            links = [(a["attrs"]["rel"], a["attrs"]["href"], a["text"]) for a in parts.links_in("pager")]
            expected = []
            if at > 0:
                expected.append(("prev", order[at - 1], titles[at - 1]))
            if at + 1 < len(order):
                expected.append(("next", order[at + 1], titles[at + 1]))
            assert links == expected, path
            if expected:
                assert pager and pager["attrs"]["aria-label"] == "Pages" and pager["in"][-1] == "main", path
                last = [e for e in parts.elements if "main" in e["in"] and e["in"][-1] == "main"][-1]
                assert last is pager, path  # pager is last element in main
            else:
                assert pager is None, path  # single-page sections omit prev/next pager


def test_index_json_gives_every_section_page_heading_and_builtin_field_by_field(client, index):
    assert set(index) == {"sections", "builtins"}
    assert client.get("/guide/index.json").headers["cache-control"] == "no-cache"  # matches page cache header
    for section in index["sections"]:
        assert set(section) == {"slug", "title", "path", "pages", "headings"}
        assert section["path"] == f"/guide/{section['slug']}/"
        for page in section["pages"]:
            assert set(page) == {"slug", "title", "path", "headings"}
            assert page["path"] == f"/guide/{section['slug']}/{page['slug']}"
            assert f"<h1>{html.escape(page['title'], quote=False)}</h1>" in client.get(page["path"]).text
        for page in [section, *section["pages"]]:
            text = client.get(page["path"]).text
            found = re.findall(r'<h([23]) id="([^"]+)">(.*?)</h\1>', text.partition('class="toc"')[2] or text)
            shown = [
                {"id": i, "title": html.unescape(re.sub("<[^>]+>", "", t)), "level": int(n)}
                for n, i, t in found
            ]
            assert page["headings"] == shown, page["path"]
            for heading in page["headings"]:
                assert set(heading) == {"id", "title", "level"} and heading["level"] in (2, 3)
    names = [b["name"] for b in index["builtins"]]
    assert names == sorted(names, key=lambda n: (n.lower(), n)) and "name_of" in names and "Failure" in names
    assert {b.name for b in reference.builtins()} == set(names)
    for builtin in index["builtins"]:
        assert set(builtin) == {"name", "path"}
        assert builtin["path"] == f"/guide/reference/builtins#{builtin['name']}"
    commands = next(
        p for s in index["sections"] for p in s["pages"] if p["path"] == "/guide/programming/commands"
    )
    assert {"id": "orders", "title": "Orders", "level": 2} in commands["headings"]
    moderating = next(s for s in index["sections"] if s["slug"] == "moderating")
    assert {"id": "boot", "title": "Boot", "level": 2} in moderating["headings"]  # heading on section index


def test_the_index_lists_every_section_and_its_pages_with_a_search_box(client, index):
    text = client.get("/guide/").text
    parts = Parts(text)
    listed = [
        (a["attrs"]["href"], a["text"])
        for a in parts.elements
        if a["tag"] == "a" and "section" in a["in"] and ("h2" in a["in"] or "li" in a["in"])
    ]
    expected = []
    for section in index["sections"]:
        expected.append((section["path"], section["title"]))
        expected += [(p["path"], p["title"]) for p in section["pages"]]
    assert listed == expected
    # Landing page lists each section's opening summary paragraph.
    assert "This section is about getting about." in text
    form = next(e for e in parts.elements if e["tag"] == "form")
    assert form["attrs"] == {"class": "search", "role": "search", "hidden": None}  # unhidden by guide.js
    box = next(e for e in parts.elements if e["tag"] == "input")
    label = next(e for e in parts.elements if e["tag"] == "label")
    assert box["attrs"]["type"] == "search" and label["attrs"]["for"] == box["attrs"]["id"]
    assert label["text"] == "Search the guides"


def search(entries_of: dict, query: str) -> list[dict]:
    """Run the ``guide.js`` search algorithm in Node against ``index`` for ``query``."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("the search runs in Node, which is not here")
    harness = (
        SEARCH_SCRIPT
        + "\nconst index = JSON.parse(process.argv[1]);\n"
        + "process.stdout.write(JSON.stringify(guideSearch(guideEntries(index), process.argv[2])));\n"
    )
    done = subprocess.run(
        [node, "-e", harness, json.dumps(entries_of), query], capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout)


def test_the_search_finds_headings_page_titles_and_builtins_as_they_are_typed(index):
    found = search(index, "name_of")
    assert found[0] == {
        "title": "name_of",
        "where": "Builtin",
        "path": "/guide/reference/builtins#name_of",
        "kind": 1,
    }
    # Search matches word prefixes for every query token.
    assert search(index, "name_")[0]["title"] == "name_of"
    assert [f["title"] for f in search(index, "NAME_O")] == ["name_of"]
    titles = [f["title"] for f in search(index, "python mod")]
    assert titles == ["Python's modules"] and search(index, "python mod")[0]["path"].endswith(
        "#python-s-modules"
    )
    assert search(index, "odules") == []  # substring mid-word does not match
    # Page title matches rank ahead of sub-headings.
    orders = search(index, "orders")
    assert [(f["title"], f["where"]) for f in orders] == [
        ("Orders", "Talking · Playing"),
        ("Orders", "Commands · Programming"),
    ]
    assert search(index, "commands")[0] == {
        "title": "Commands",
        "where": "Programming",
        "path": "/guide/programming/commands",
        "kind": 0,
    }
    assert search(index, "Boot")[0]["path"] == "/guide/moderating/#boot"  # anchor on section index
    assert search(index, "@dig")[0]["title"] == "@dig" and "@dig" in [
        f["title"] for f in search(index, "dig")
    ]
    assert search(index, "") == [] and search(index, "   ") == []
    assert len(search(index, "a")) == 20  # results capped at 20
    assert search(index, "zzzz") == []


def entries_of(text: str) -> list[dict]:
    """Extract ``(heading, body)`` entries for each ``h2`` section in a reference page's ``<main>``."""
    body = text.partition("<main")[2].partition('<nav class="pager"')[0]
    out = []
    for part in re.split(r"(?=<h2 )", body)[1:]:
        heading, _, rest = part.partition("</h2>")
        out.append({"heading": words_of(heading + "</h2>").strip(), "text": words_of(rest)})
    return out


def words_of(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def filtered(entries: list[dict], query: str, descriptions: bool = False) -> list[str]:
    """Run the ``guide.js`` reference-page filter in Node and return matching entry headings."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("the filter runs in Node, which is not here")
    harness = (
        FILTER_SCRIPT
        + "\nconst [entries, query, wide] = JSON.parse(process.argv[1]);\n"
        + "const kept = entries.filter((e) => guideMatches(e.heading, e.text, query, wide));\n"
        + "process.stdout.write(JSON.stringify(kept.map((e) => e.heading)));\n"
    )
    given = json.dumps([entries, query, descriptions])
    done = subprocess.run([node, "-e", harness, given], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_every_page_of_the_reference_is_entries_each_a_level_2_heading_which_the_script_filters(
    client, index
):
    for section in index["sections"]:
        for path in [section["path"], *(p["path"] for p in section["pages"])]:
            text = client.get(path).text
            marked = '<main data-filter="entries">' in text
            assert marked == (section["slug"] == "reference"), path
            assert marked or "<main>\n" in text, path
            main = text.partition("<main")[2].partition("</main>")[0]
            assert not re.search(r"<[^>]*\shidden\b", main), path  # full content visible when JS is disabled
    # Every reference page has filterable h2 entries.
    pages = next(s for s in index["sections"] if s["slug"] == "reference")["pages"]
    entries = {p["slug"]: [h["title"] for h in p["headings"] if h["level"] == 2] for p in pages}
    assert len(entries["builtins"]) == len(reference.builtins())
    assert len(entries["commands"]) == len(reference._commands(reference._entries()))
    assert len(entries["objects"]) == len(reference._entries())
    assert len(entries["limits"]) >= 9 and len(entries["events"]) >= 20 and len(entries["messages"]) >= 24
    assert "People, Person" in entries["slot-types"] and "Regular expressions, Re" in entries["slot-types"]
    assert {"move", "say", "{name}", "take_msg, otake_msg", "Memory"} <= {
        e for each in entries.values() for e in each
    }


def test_the_filter_keeps_the_entries_whose_heading_has_every_word_typed_and_their_text_too_if_asked(client):
    builtins = entries_of(client.get("/guide/reference/builtins").text)
    assert len(builtins) == len(reference.builtins()) and builtins[0]["heading"] == "add_property"
    names = [e["heading"] for e in builtins]
    # Default filter matches all query tokens case-insensitively anywhere in headings.
    assert filtered(builtins, "name") == [n for n in names if "name" in n] == ["name_of"]
    assert filtered(builtins, "NAME of") == ["name_of"]
    assert filtered(builtins, "connected") == ["connected", "connected_players", "connected_seconds"]
    assert filtered(builtins, "  ") == names  # whitespace query keeps all entries
    assert filtered(builtins, "zzz") == []
    # With descriptions enabled, filtering also searches entry body text.
    wide = filtered(builtins, "get_display_name", descriptions=True)
    assert "name_of" in wide and filtered(builtins, "get_display_name") == []
    assert wide == [
        e["heading"] for e in builtins if "get_display_name" in (e["heading"] + e["text"]).lower()
    ]
    # Commands and events reference pages use the same filter.
    commands = entries_of(client.get("/guide/reference/commands").text)
    assert filtered(commands, "@dig") == ["@dig"]
    building = filtered(commands, "one of the building commands", descriptions=True)
    sets = [
        ", ".join(reference._words(v["commands"])) for k, v, _ in reference._commands(reference._entries())
    ]
    keys = [k for k, _v, _said in reference._commands(reference._entries())]
    assert {s for s, k in zip(sets, keys, strict=True) if k == "building"} <= set(building)  # all matched
    events = entries_of(client.get("/guide/reference/events").text)
    assert filtered(events, "move") == ["move", "add_exit(way), remove_exit(way)"]  # substring in heading


def test_the_filter_is_the_sites_own_script_and_says_what_it_does():
    # Filter script injects the input on data-filter pages, updates counts, and resets on Escape, clear,
    # or hash navigation to a hidden entry.
    for part in (
        "document.querySelector('main[data-filter=\"entries\"]')",
        'label.textContent = "Filter";',
        '" Search descriptions too"',
        'count.textContent = shown + " of " + entries.length;',
        'event.key === "Escape"',
        'window.addEventListener("hashchange"',
        "for (const part of entry.parts) part.hidden = !keep;",
        "if (entry.item) entry.item.hidden = !keep;",  # also hides matching TOC link
        'count.setAttribute("aria-live", "polite");',
        "if (entries.length < 2) return;",
    ):
        assert part in FILTER_SCRIPT, part
    for gone in ("innerHTML", "fetch(", "localStorage"):
        assert gone not in FILTER_SCRIPT, gone
    for words in ("Filter", "Search descriptions too"):
        assert problems(words) == [], words


def test_installed_from_a_wheel_the_guides_are_the_packages_own_sections(tmp_path):
    package = tmp_path / "site-packages" / "moot"
    package.mkdir(parents=True)
    assert guide_dir(package) == tmp_path / "site-packages" / "docs" / "guide"  # fallback when unpackaged
    (package / "guide" / "playing").mkdir(parents=True)
    (package / "guide" / "playing" / "index.md").write_text("# Playing\n")
    assert guide_dir(package) == package / "guide"
