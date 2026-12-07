// Parses guide HTML with DOMParser into sanitized React elements for the Guide pane.
// Extracts navigation blocks (crumbs, table of contents, pager), prefixes heading IDs with
// `guide-` to avoid collisions, and splits `main` at `<h2>` boundaries into filterable entries.

import { createElement, type MouseEvent, type ReactNode } from "react";
import { addressHref, linkAddress, type GuideAddress } from "./guides";

/** Allowed guide tags; other tags are unwrapped, or stripped with their subtree if in `DROPPED`. */
const ALLOWED = new Set([
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "p",
  "ul",
  "ol",
  "li",
  "dl",
  "dt",
  "dd",
  "blockquote",
  "pre",
  "code",
  "kbd",
  "samp",
  "em",
  "strong",
  "b",
  "i",
  "del",
  "s",
  "sub",
  "sup",
  "hr",
  "br",
  "table",
  "thead",
  "tbody",
  "tfoot",
  "tr",
  "th",
  "td",
  "a",
]);
const DROPPED = new Set([
  "script",
  "style",
  "link",
  "meta",
  "iframe",
  "frame",
  "frameset",
  "object",
  "embed",
  "template",
  "noscript",
  "form",
  "input",
  "button",
  "select",
  "textarea",
  "svg",
  "math",
  "audio",
  "video",
  "canvas",
  "head",
  "title",
  "base",
]);
const EMPTY = new Set(["hr", "br"]);
/** Inline formatting tags whose text flows continuously without word boundaries. */
const INLINE = new Set(["code", "kbd", "samp", "em", "strong", "b", "i", "del", "s", "sub", "sup", "a"]);
const HEADING = /^h[1-6]$/;
/** Valid heading ID format (slugs and builtin names). */
const ID = /^[A-Za-z0-9_-]{1,100}$/;

/** Prefix a guide heading ID to avoid collisions with app element IDs. */
export const headingId = (id: string) => `guide-${id}`;

/** Navigation link extracted from guide breadcrumbs or pager elements. */
export interface GuideLink {
  address: GuideAddress;
  text: string;
}

/** Section of a guide page from one top-level `<h2>` to the next, used for reference filtering. */
export interface GuideEntry {
  heading: string;
  text: string;
  nodes: ReactNode[];
}

/** Sanitized guide page decomposed into header, body, filterable entries, and extracted navigation. */
export interface DrawnGuide {
  title: string | null;
  /** Leading `<h1>` and optional intro `<p>` rendered above the table of contents and filter bar. */
  head: ReactNode[];
  body: ReactNode[];
  /** Body content appearing before the first top-level `<h2>` (always shown when filtering). */
  intro: ReactNode[];
  entries: GuideEntry[];
  crumbs: GuideLink[];
  /** Extracted table-of-contents lists from `nav.toc`, or null if absent. */
  toc: ReactNode | null;
  prev: GuideLink | null;
  next: GuideLink | null;
}

/** Block-level tags separated by spaces when extracting plain text for filtering. */
const BLOCKS = new Set([...ALLOWED].filter((tag) => !INLINE.has(tag)));

/** Extract normalized plain text from a DOM node, skipping dropped subtrees. */
function words(node: Node): string {
  return wordsOf(node).replace(/\s+/g, " ").trim();
}

function wordsOf(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? "";
  if (node.nodeType !== Node.ELEMENT_NODE) return "";
  const el = node as Element;
  if (DROPPED.has(el.localName)) return "";
  if (el.localName === "img") return el.getAttribute("alt") ?? "";
  const inner = Array.from(el.childNodes, wordsOf).join("");
  return BLOCKS.has(el.localName) ? ` ${inner} ` : inner;
}

/** Return true for modified or non-primary clicks that the browser should handle natively. */
const newTab = (e: MouseEvent) => e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey;

/** Render an internal guide link that calls `follow` on plain primary clicks. */
export function guideLink(
  address: GuideAddress,
  follow: (to: GuideAddress) => void,
  children: ReactNode,
  props: { key?: number | string; rel?: string; className?: string } = {},
): ReactNode {
  const onClick = (e: MouseEvent) => {
    if (newTab(e)) return;
    e.preventDefault();
    follow(address);
  };
  return createElement("a", { ...props, href: addressHref(address), onClick }, children);
}

/** Parse and sanitize guide HTML at `path` into React nodes, entries, and navigation links. */
export function renderGuide(html: string, path: string, follow: (to: GuideAddress) => void): DrawnGuide {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const nav = (kind: string) => doc.querySelector(`nav.${kind}`);
  const [crumbsNav, tocNav, pagerNav] = [nav("crumbs"), nav("toc"), nav("pager")];
  for (const drawnApart of [crumbsNav, tocNav, pagerNav]) drawnApart?.remove();
  const main = doc.querySelector("main") ?? doc.body;

  function link(el: Element, children: ReactNode[], key: number): ReactNode {
    const href = el.getAttribute("href");
    const guide = linkAddress(href, path);
    if (guide) return guideLink(guide, follow, children, { key });
    let url: URL | null = null;
    try {
      url = href === null ? null : new URL(href, new URL(path, location.origin));
    } catch {
      // Ignore malformed URLs.
    }
    if (!url || (url.protocol !== "http:" && url.protocol !== "https:")) {
      return <span key={key}>{children}</span>; // Render non-HTTP(S) links as plain text.
    }
    return (
      <a key={key} href={url.href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  }

  function draw(node: Node, key: number): ReactNode {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent;
    if (node.nodeType !== Node.ELEMENT_NODE) return null; // Skip comments and other non-element nodes.
    const el = node as Element;
    const tag = el.localName;
    if (DROPPED.has(tag)) return null;
    const children = Array.from(el.childNodes, draw);
    if (tag === "img") return <span key={key}>{el.getAttribute("alt") ?? ""}</span>;
    if (!ALLOWED.has(tag)) return <span key={key}>{children}</span>;
    if (tag === "a") return link(el, children, key);
    if (EMPTY.has(tag)) return createElement(tag, { key });
    const props: Record<string, unknown> = { key };
    if (HEADING.test(tag)) {
      const id = el.getAttribute("id");
      if (id && ID.test(id)) props.id = headingId(id);
    }
    if (tag === "td" || tag === "th") {
      for (const span of ["colspan", "rowspan"] as const) {
        const n = Number(el.getAttribute(span));
        if (Number.isInteger(n) && n > 1 && n < 100) props[span === "colspan" ? "colSpan" : "rowSpan"] = n;
      }
    }
    if (tag === "ol") {
      const start = Number(el.getAttribute("start"));
      if (Number.isInteger(start) && el.hasAttribute("start")) props.start = start;
    }
    return createElement(tag, props, ...children);
  }

  /** Extract internal guide links from a navigation element. */
  const links = (from: Element | null, selector = "a"): GuideLink[] =>
    Array.from(from?.querySelectorAll(selector) ?? []).flatMap((a): GuideLink[] => {
      const address = linkAddress(a.getAttribute("href"), path);
      const text = a.textContent?.trim();
      return address && text ? [{ address, text }] : [];
    });

  const lists = Array.from(tocNav?.children ?? []).filter((el) => el.localName === "ul" || el.localName === "ol");
  const toc = lists.length ? lists.map(draw) : null;

  const nodes = Array.from(main.childNodes);
  const first = main.querySelector("h1");
  const title = first?.textContent?.trim() || doc.title.replace(/\s*·\s*Moot$/, "") || null;
  // Split header (leading <h1> and optional summary <p>) from body so TOC and filter sit between them.
  let split = first?.parentNode === main ? nodes.indexOf(first) + 1 : 0;
  if (split > 0) {
    let next = split;
    while (next < nodes.length && nodes[next].nodeType === Node.TEXT_NODE && !nodes[next].textContent?.trim()) next++;
    if (nodes[next] instanceof Element && (nodes[next] as Element).localName === "p") split = next + 1;
  }
  const drawn = nodes.map(draw);

  // Group body nodes after the header into top-level <h2> entries for reference filtering.
  const intro: ReactNode[] = [];
  const entries: GuideEntry[] = [];
  nodes.slice(split).forEach((node, i) => {
    const at = drawn[split + i];
    if (node instanceof Element && node.localName === "h2") {
      entries.push({ heading: words(node), text: "", nodes: [] });
    }
    const entry = entries.at(-1);
    if (!entry) intro.push(at);
    else {
      entry.nodes.push(at);
      entry.text = `${entry.text} ${words(node)}`.trim();
    }
  });

  return {
    title,
    head: drawn.slice(0, split),
    body: drawn.slice(split),
    intro,
    entries,
    crumbs: links(crumbsNav),
    toc,
    prev: links(pagerNav, 'a[rel~="prev"]')[0] ?? null,
    next: links(pagerNav, 'a[rel~="next"]')[0] ?? null,
  };
}
