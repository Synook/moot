"""Validate relative file and heading-anchor links across developer documentation."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import REPO_ROOT

ROOT = REPO_ROOT
DESIGN = ROOT / "docs" / "design.md"
ARCH_DIR = ROOT / "docs" / "architecture"

LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.S | re.M)
SITE = re.compile(r"[a-z][a-z0-9+.-]*:")  # external link with a URL scheme


def links(text: str) -> list[str]:
    """Return relative Markdown links outside fenced code blocks."""
    return [target for target in LINK.findall(FENCE.sub("", text)) if not SITE.match(target)]


def anchors(text: str) -> set[str]:
    """Return GitHub-style heading anchors for a Markdown document."""
    headings = re.findall(r"^#+ +(.+?) *$", FENCE.sub("", text), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}


def developer_docs() -> list[Path]:
    """All top-level and architecture developer Markdown docs (excluding player guides)."""
    docs = [
        ROOT / "README.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "AGENTS.md",
        ROOT / "SECURITY.md",
        ROOT / "docs" / "design.md",
        ROOT / "docs" / "host-functions.md",
        ROOT / "docs" / "deploy.md",
    ]
    docs.extend(sorted(ARCH_DIR.glob("*.md")))
    return [doc for doc in docs if doc.exists()]


def test_every_developer_doc_link_resolves():
    docs = developer_docs()
    assert len(docs) >= 10
    missing: list[str] = []
    for doc in docs:
        for target in links(doc.read_text()):
            file, _, anchor = target.partition("#")
            path = (doc.parent / file) if file else doc
            if not path.exists():
                missing.append(f"{doc.relative_to(ROOT)} -> {target}")
            elif anchor and path.suffix == ".md" and anchor not in anchors(path.read_text()):
                missing.append(f"{doc.relative_to(ROOT)} -> {target} (missing anchor #{anchor})")
    assert not missing, missing


def test_design_index_links_all_architecture_docs():
    found = set(links(DESIGN.read_text()))
    arch_files = {f"architecture/{p.name}" for p in ARCH_DIR.glob("*.md")}
    assert arch_files and arch_files <= found


def test_the_anchors_are_githubs():
    assert anchors("# Moot's design\n## What was left, and why\n### @commands, help and Tab\n") == {
        "moots-design",
        "what-was-left-and-why",
        "commands-help-and-tab",
    }
    assert links("[a](b.md#c) [d](https://e.org) [f](#g)\n```\n[h](i.md)\n```\n") == ["b.md#c", "#g"]


def test_the_readme_and_agents_md_name_the_design():
    assert "docs/design.md" in links((ROOT / "README.md").read_text())
    assert "docs/design.md" in (ROOT / "AGENTS.md").read_text()
