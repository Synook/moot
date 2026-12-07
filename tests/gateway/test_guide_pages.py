"""Guide HTTP serving, navigation, styling, scripts, icons, and web manifest."""

from __future__ import annotations

import json
import os
import re
import struct
import zlib
from pathlib import Path

from conftest import REPO_ROOT
from guide_helpers import (
    GUIDES,
    SECTIONS,
    guide_files,
    guide_text,
)
from starlette.applications import Starlette
from starlette.testclient import TestClient
from writing_helpers import problems

from moot.gateway import reference
from moot.gateway.guide import (
    CSS,
    FILTER_SCRIPT,
    GUIDE_DIR,
    SCRIPT,
    SEARCH_SCRIPT,
    WORLD_SCRIPT,
    Guides,
    _page,
    guide_dir,
    routes,
)


def test_the_guides_are_served_to_anyone_as_pages_with_a_stylesheet(site):
    client = TestClient(site.app)  # unauthenticated client
    index = client.get("/guide/")
    assert index.status_code == 200 and index.headers["content-type"].startswith("text/html")
    links = re.findall(r'<h2 id="[\w-]+"><a href="/guide/(\w+)/">([^<]+)</a></h2>', index.text)
    assert links == SECTIONS
    page = client.get("/guide/playing/talking")
    assert page.status_code == 200 and "<h1>Talking</h1>" in page.text
    assert '<link rel="stylesheet" href="/guide/guide.css">' in page.text
    assert "<code>say to Bob hello</code>" in page.text and "<table>" in page.text
    assert client.get("/guide/playing/talking.md").text == page.text  # .md suffix also resolves
    css = client.get("/guide/guide.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert "Content-Security-Policy" in page.headers  # served with site CSP header
    moved = client.get("/guide", follow_redirects=False)
    assert (moved.status_code, moved.headers["location"]) == (308, "/guide/")
    for missing in (
        "/guide/nothing",
        "/guide/..%2Fpyproject",
        "/guide/Playing",
        "/guide/a.b",
        "/guide/playing/nothing",
        "/guide/playing/index",
        "/guide/playing/Talking",
        "/guide/nothing/talking",
        "/guide/nothing/",
    ):
        assert client.get(missing).status_code == 404, missing
    assert GUIDE_DIR == GUIDES == guide_dir()  # resolves repo docs/guide in source checkout


def test_the_page_for_lambdamoo_players_is_served_last_and_the_guides_say_what_moot_does(site):
    client = TestClient(site.app)
    page = client.get("/guide/lambdamoo/")
    assert page.status_code == 200 and "<h1>For LambdaMOO players</h1>" in page.text
    assert "<title>For LambdaMOO players · Moot</title>" in page.text
    assert re.findall(r'href="/guide/(\w+)/">', client.get("/guide/").text)[-1] == "lambdamoo"
    # LambdaMOO comparison guide is a reference table without runnable code examples.
    text = (GUIDES / "lambdamoo" / "index.md").read_text()
    assert page.text.count("<table>") == 1 and "```" not in text
    rows = [
        line for line in text.splitlines() if line.startswith("| ") and not line.startswith("| In LambdaMOO")
    ]
    known = " ".join(row.split(" | ")[0] for row in rows)
    for word in (
        "@dig", "@create", "@recycle", "@describe", "@rename", "@name", "@exits", "@add-exit", "@remove-exit",
        "$room:add_exit", "@lock", "@messages", "@add-feature", "@gender", "@program", "@edit", "@verb",
        "@property", ";", "read()", "fork", "suspend", "$string_utils", "pass()", "move()", "recycle()",
        "chparent()", "callers()", "@who", "page", "@quit", "@toad", "@chown", "@gag", "@mail", "news",
        "$container.opened", "random()", "ctime()", "match()",
        ".r", ".w", ".c", ".f", "#0", "$sys", "E_PERM",
    ):  # fmt: skip
        assert word in known, word
    # Non-LambdaMOO guides avoid LambdaMOO terminology, leaving comparisons to lambdamoo/index.md.
    for path in [
        p for name in ("playing", "building", "programming", "reference") for p in guide_files(name)
    ]:
        if path.parent.name == "reference" and path.stem in reference.PAGES:
            continue
        lines = path.read_text().splitlines()
        mentions = [line for line in lines if re.search(r"Lambda(MOO|Core)|MOOs? of old", line)]
        assert all("/guide/lambdamoo/" in line or "[For LambdaMOO" in line for line in mentions), (
            path,
            mentions,
        )


def test_the_guide_to_running_a_world_is_served_and_linked_from_the_guides_wizards_read(site):
    # Moderating guide documents admin/wizard operations in a dedicated section.
    client = TestClient(site.app)
    page = client.get("/guide/moderating/")
    assert page.status_code == 200 and "<h1>Running a world</h1>" in page.text
    for name in ("playing", "building"):
        assert "[Running a world](/guide/moderating/)" in guide_text(name), name
    text = " ".join((GUIDES / "moderating" / "index.md").read_text().split())
    for heading in ("Wizards, admins and programmers", "Gag, and the tools of wizards and admins", "Quota"):
        assert f"## {heading} " in text, heading
    for heading in ("Boot", "Disable and enable", "Sign-up and invites", "Toad", "Reports"):
        assert f"## {heading} " in text, heading
    # Verify moderating guide explains boot vs disable vs closing signup and gag scope.
    for said in (
        "It does not keep anyone out.",
        "So a gag keeps Bob from one player, and from no one else.",
        "While sign-up is open, Bob can sign up again with another login.",
        "This is the lever when someone keeps coming back with new accounts.",
        "His waiting tasks and his schedules still run.",
        # Documents task visibility differences between admins and wizards.
        "An admin's lists those of every player who is neither a wizard nor an admin.",
    ):
        assert said in text, said


def test_a_guides_html_is_escaped_and_a_changed_file_is_rendered_anew(tmp_path):
    (tmp_path / "playing").mkdir()
    (tmp_path / "playing" / "index.md").write_text("# Play\n\nSome <script>alert(1)</script> and *more*\n")
    (tmp_path / "extra").mkdir()
    (tmp_path / "extra" / "index.md").write_text("No heading here.\n")
    client = TestClient(Starlette(routes=routes(Guides(tmp_path))))
    page = client.get("/guide/playing/").text
    assert "<script>" not in page and "&lt;script&gt;" in page and "<em>more</em>" in page
    assert "<title>Play · Moot</title>" in page
    assert re.findall(r'<h2 id="[\w-]+"><a href="/guide/(\w+)/">([^<]+)<', client.get("/guide/").text) == [
        ("playing", "Play"),
        ("extra", "Index"),  # unlisted section falls back to directory name for title
    ]
    path = tmp_path / "playing" / "index.md"
    path.write_text("# Played\n")
    os.utime(path, (1, 1))  # change mtime to invalidate guide cache
    assert "<h1>Played</h1>" in client.get("/guide/playing/").text
    # Newly added markdown files are served immediately and appended if unlisted in index.md.
    (tmp_path / "playing" / "later.md").write_text("# Later\n")
    assert "<h1>Later</h1>" in client.get("/guide/playing/later").text
    assert '<a rel="next" href="/guide/playing/later">Later</a>' in client.get("/guide/playing/").text


def test_a_guides_nav_lists_all_guides_and_links_to_moot_apart_from_them(site):
    # Navigation lists guide sections on the left (marking the current section) and an 'Open Moot' link on
    # the right, which guide.js hides when the tab was opened from the Moot client.
    client = TestClient(site.app)
    nav = '<nav><a href="/guide/"{}>All guides</a><a class="world" href="/">Open Moot</a></nav>'
    assert nav.format(' aria-current="page"') in client.get("/guide/").text
    for path in ("/guide/playing/talking", "/guide/nothing"):
        page = client.get(path).text
        assert nav.format("") in page and 'aria-current="page">All guides' not in page, path
        assert "The world" not in page.partition("<main>")[0], path
        assert "Back to Moot" not in page and "stayed" not in page, path
    for words in (
        "All guides",
        "Open Moot",
        "The guides",
        "Search the guides",
        "A heading, a page or a builtin",
    ):
        assert problems(words) == [], words
    # Standalone chrome stays outside <main>, since the in-app Guide pane extracts only <main>.
    assert "</nav>\n<main>" in client.get("/guide/playing/talking").text


def test_the_guides_script_is_a_file_of_the_sites_own_as_the_policy_allows(site):
    client = TestClient(site.app)
    page = client.get("/guide/playing/talking")
    assert '<script src="/guide/guide.js" defer></script>' in page.text
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", page.text, re.S)
    assert scripts == [(' src="/guide/guide.js" defer', "")]  # single deferred external script, none inline
    script = client.get("/guide/guide.js")
    assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
    assert script.headers["cache-control"] == "no-cache"
    assert script.headers["x-content-type-options"] == "nosniff"  # nosniff enforces JS content-type
    assert script.text == SCRIPT == WORLD_SCRIPT + "\n" + SEARCH_SCRIPT + "\n" + FILTER_SCRIPT
    # CSP relies on default-src 'self' with no script-src override, blocking inline scripts.
    policy = dict(d.strip().split(" ", 1) for d in page.headers["content-security-policy"].split(";"))
    assert policy["default-src"] == "'self'" and "script-src" not in policy
    assert "unsafe" not in page.headers["content-security-policy"]
    assert script.headers["content-security-policy"] == page.headers["content-security-policy"]
    # Script selector matches the nav link class rendered in HTML.
    assert 'document.querySelector("nav a.world")' in SCRIPT and '<a class="world" href="/">' in page.text
    # Script only hides the 'Open Moot' link when window.opener is on the same origin's root page,
    # re-checking on visibility changes without navigating or closing tabs.
    for step in (
        "window.opener",
        "!opener.closed",
        "opener.location.origin === location.origin",
        'opener.location.pathname === "/"',
        "link.hidden = fromWorld();",
        'document.addEventListener("visibilitychange", update);',
        'window.addEventListener("focus", update);',
        'window.addEventListener("pageshow", update);',
    ):
        assert step in WORLD_SCRIPT, step
    for gone in (
        "focus()",
        "window.close",
        "preventDefault",
        '"click"',
        "location.assign",
        "location.href =",
    ):
        assert gone not in WORLD_SCRIPT, gone
    # Search script loads /guide/index.json and renders results via textContent (no innerHTML).
    assert 'fetch("/guide/index.json")' in SEARCH_SCRIPT
    for gone in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "location.assign",
    ):
        assert gone not in SCRIPT, gone


def css_tokens(css: str) -> tuple[dict[str, str], dict[str, str]]:
    """Extract ``:root`` CSS custom properties for light and dark (``prefers-color-scheme: dark``) modes."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    light = re.search(r"^:root \{(.*?)\}", css, re.S | re.M)
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}", css, re.S)
    assert light and dark

    def props(block: str) -> dict[str, str]:
        return {name: " ".join(value.split()) for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)}

    return props(light.group(1)), props(dark.group(1))


def css_rule(css: str, selector: str) -> str:
    """Return the CSS declaration body for a top-level ``selector`` rule in ``css``."""
    found = re.search(rf"^{re.escape(selector)} \{{(.*?)\}}", css, re.S | re.M)
    assert found, selector
    return found.group(1)


def test_the_guides_look_like_the_game_its_fonts_and_its_colours(site):
    # Guide pages share the client's font stack and light/dark color tokens so standalone tabs match the
    # embedded Guide pane.
    root = REPO_ROOT
    css = TestClient(site.app).get("/guide/guide.css").text
    assert css == CSS
    light, dark = css_tokens(css)
    game_light, game_dark = css_tokens((root / "web" / "src" / "styles" / "global.css").read_text())
    colours = {"--bg", "--bg-raised", "--bg-sunken", "--fg", "--muted", "--rule", "--accent"}
    assert set(light) == colours | {"--sans", "--mono", "--radius"} and set(dark) == colours
    assert light == {name: game_light[name] for name in light}
    assert dark == {name: game_dark[name] for name in dark}
    assert "var(--sans)" in css_rule(css, "body")
    assert "max-width: 46rem" in css_rule(css, "body")  # preserves 46rem reading width
    assert "font-family: var(--mono)" in css_rule(css, "code, pre")
    assert "Georgia" not in css and "serif" not in css.replace("sans-serif", "")
    assert "font-family" not in css_rule(css, "h1, h2, h3")  # headings inherit body font
    assert "var(--bg)" in css_rule(css, "html") and "var(--fg)" in css_rule(css, "html")
    # Every CSS custom property used by GuidePane.module.css is defined in the guide stylesheet.
    pane = (root / "web" / "src" / "components" / "guide" / "GuidePane.module.css").read_text()
    drawn = set(re.findall(r"var\((--[\w-]+)\)", pane.partition(".guide {")[2]))
    assert drawn and drawn <= set(light)
    # All colors outside :root use CSS tokens so dark mode stays consistent.
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", css[css.index("\nhtml {") :])
    # Nav separates guide links from 'Open Moot', and [hidden] overrides its display rule cleanly.
    assert "justify-content: space-between" in css_rule(css, "body > nav")
    world = css_rule(css, "nav a.world")
    assert "border: 1px solid var(--rule)" in world and "border-radius: var(--radius)" in world
    assert "display: inline-flex" in world
    assert css_rule(css, "nav a.world[hidden]").strip() == "display: none;"
    assert "a.back" not in css and "stayed" not in css
    assert "text-decoration: none" in css_rule(css, 'nav a[aria-current="page"]')


def test_a_link_to_another_site_opens_in_a_tab_of_its_own_with_no_opener(tmp_path):
    # External links add rel='noopener noreferrer' so third-party sites never receive window.opener.
    (tmp_path / "playing").mkdir()
    (tmp_path / "playing" / "index.md").write_text(
        "# Play\n\n[Monty](https://github.com/pydantic/monty), [elsewhere](//example.com/x), "
        "[building](/guide/building/rooms#digging-rooms), [top](/guide/) and <https://example.org>\n"
    )
    page = TestClient(Starlette(routes=routes(Guides(tmp_path)))).get("/guide/playing/").text
    out = ' target="_blank" rel="noopener noreferrer"'
    assert f'<a{out} href="https://github.com/pydantic/monty">Monty</a>' in page
    assert f'<a{out} href="//example.com/x">elsewhere</a>' in page
    assert f'<a{out} href="https://example.org">https://example.org</a>' in page
    assert '<a href="/guide/building/rooms#digging-rooms">building</a>' in page
    assert '<a href="/guide/">top</a>' in page


def test_the_image_copies_the_guides_beside_the_package():
    # Docker image must copy docs/guide (and .dockerignore must allow it) so guide_dir() finds pages.
    root = REPO_ROOT
    assert "COPY docs/guide/ docs/guide/" in (root / "Dockerfile").read_text()
    assert "!docs/guide" in (root / ".dockerignore").read_text().splitlines()  # only docs/guide is unignored


def test_the_pages_link_the_icon_the_client_ships():
    # Guide HTML and web/index.html both reference /favicon.svg, PNG icons, and manifest from web/public.
    root = REPO_ROOT
    public = root / "web" / "public"
    for name in ("favicon.svg", "icon-32.png", "apple-touch-icon.png"):
        assert (public / name).is_file(), name
    manifest = json.loads((public / "site.webmanifest").read_text())
    # Icon URLs carry cache-busting query versions so browsers and PWAs fetch updated artwork.
    assert [i["src"] for i in manifest["icons"]] == [
        "/icon-192.png?v=3",
        "/icon-512.png?v=3",
        "/icon-maskable-192.png?v=2",
        "/icon-maskable-512.png?v=2",
    ]
    index = (root / "web" / "index.html").read_text()
    for name in ("favicon.svg?v=3", "icon-32.png?v=3", "apple-touch-icon.png?v=2", "site.webmanifest"):
        assert f'href="/{name}"' in index, name
    assert '<link rel="icon" href="/favicon.svg?v=3" type="image/svg+xml">' in _page("A guide", "")
    # Favicon uses a linearGradient (preventing Safari dark-mode white backing). Touch/maskable/tab PNGs are
    # opaque RGB (color type 2) to avoid black iOS corners; 'any' manifest icons are RGBA (color type 6).
    assert "<linearGradient" in (public / "favicon.svg").read_text()
    for name in ("icon-32.png", "apple-touch-icon.png", "icon-maskable-192.png", "icon-maskable-512.png"):
        assert (public / name).read_bytes()[25] == 2, name
    for name in ("icon-192.png", "icon-512.png"):
        assert (public / name).read_bytes()[25] == 6, name


def png(path: Path) -> tuple[int, int, list[bytes]]:
    """Minimal zlib PNG decoder returning ``(width, height, rows)`` for 8-bit RGB/RGBA icons."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    chunks: dict[bytes, bytes] = {}
    at = 8
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at : at + 8])
        chunks[kind] = chunks.get(kind, b"") + data[at + 8 : at + 8 + length]
        at += 12 + length
    width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert (depth, colour in (2, 6), interlace) == (8, True, 0), path
    channels = 3 if colour == 2 else 4
    stride = width * channels
    raw = zlib.decompress(chunks[b"IDAT"])
    rows: list[bytes] = []
    above = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, row = raw[start], bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride if kind else 0):  # filter type 0 (None) leaves scanline unchanged
            a = row[i - channels] if i >= channels else 0
            b, c = above[i], above[i - channels] if i >= channels else 0
            if kind == 1:
                row[i] = (row[i] + a) & 0xFF
            elif kind == 2:
                row[i] = (row[i] + b) & 0xFF
            elif kind == 3:
                row[i] = (row[i] + (a + b) // 2) & 0xFF
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        rows.append(bytes(row))
        above = row
    return width, height, rows


def test_the_manifest_has_icons_for_any_purpose_and_maskable_ones_each_its_size():
    # Manifest uses separate 'any' and 'maskable' 192/512 PNGs (generated by web/scripts/icons.ts) matching
    # their declared dimensions.
    web = REPO_ROOT / "web"
    manifest = json.loads((web / "public" / "site.webmanifest").read_text())
    said = {(i["purpose"], i["sizes"]) for i in manifest["icons"]}
    assert said == {(p, s) for p in ("any", "maskable") for s in ("192x192", "512x512")}
    assert len(manifest["icons"]) == len(said)
    script = (web / "scripts" / "icons.ts").read_text()
    rendered = dict(re.findall(r'\["([\w-]+\.png)", (\d+), "\w+"\]', script))
    assert set(rendered) == {p.name for p in (web / "public").glob("*.png")}
    for icon in manifest["icons"]:
        name = icon["src"].removeprefix("/").split("?")[0]
        assert icon["type"] == "image/png", name
        width, height = struct.unpack(">II", (web / "public" / name).read_bytes()[16:24])
        assert f"{width}x{height}" == icon["sizes"] == f"{rendered[name]}x{rendered[name]}", name


def test_a_maskable_icons_ring_sits_well_inside_the_safe_zone_and_an_icon_for_any_is_the_rounded_tile():
    # Maskable icons must be opaque RGB with foreground artwork inside the 0.40-radius safe circle.
    public = REPO_ROOT / "web" / "public"
    for name in ("icon-maskable-192.png", "icon-maskable-512.png"):
        width, height, rows = png(public / name)
        assert len(rows[0]) == 3 * width, name  # opaque RGB (3 bytes/pixel)
        reach = max(
            ((x + 0.5 - width / 2) ** 2 + (y + 0.5 - height / 2) ** 2) ** 0.5
            for y, row in enumerate(rows)
            for x in range(width)
            if row[3 * x] >= 128  # foreground pixels (R >= 128) vs dark tile
        )
        assert 0.28 < reach / width < 0.35, (name, reach / width)
    # 'any' manifest icons are RGBA with transparent rounded corners and an opaque center.
    for name in ("icon-192.png", "icon-512.png"):
        width, height, rows = png(public / name)
        assert len(rows[0]) == 4 * width, name
        alpha = [[row[4 * x + 3] for x in range(width)] for row in rows]
        assert [alpha[y][x] for y in (0, height - 1) for x in (0, width - 1)] == [0, 0, 0, 0], name
        assert alpha[0][width // 2] == alpha[height // 2][0] == alpha[height // 2][width // 2] == 255, name
