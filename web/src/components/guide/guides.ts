// Guide index parsing (`/guide/index.json`), URL normalization, and instant search.
// Sections and pages come solely from the server index; no structure is hardcoded here.

import { GUIDE_PATH, isRecord } from "../../moot";

/** Level 2 or 3 heading within a guide page. */
export interface GuideHeading {
  id: string;
  title: string;
  level: number;
}

/** Individual page entry in a guide section. */
export interface GuidePage {
  slug: string;
  title: string;
  path: string;
  headings: GuideHeading[];
}

/** Guide section with its landing page path, landing-page headings, and child pages. */
export interface GuideSection {
  slug: string;
  title: string;
  path: string;
  headings: GuideHeading[];
  pages: GuidePage[];
}

/** Builtin reference entry pointing to an anchor such as `/guide/reference/builtins#name_of`. */
export interface GuideBuiltin {
  name: string;
  path: string;
}

export interface GuideIndex {
  sections: GuideSection[];
  builtins: GuideBuiltin[];
}

/** Normalized guide page path and optional heading fragment ID. */
export interface GuideAddress {
  path: string;
  id: string | null;
}

/** Path of the top-level "All guides" index view. */
export const INDEX_PATH = GUIDE_PATH;

const SLUG = "[a-z][a-z0-9-]{0,60}";
/** Matches `/guide/`, `/guide/<section>/`, or `/guide/<section>/<page>` (with optional `.md` or trailing slash). */
const PATH = new RegExp(`^/guide(?:/(?:(${SLUG})(?:/(${SLUG}))?(?:\\.md|/)?)?)?$`);
/** Valid heading anchor ID format (slugs and builtin names). */
const ID = /^[A-Za-z0-9_-]{1,100}$/;
/** Legacy bare section name stored in localStorage before section paths were introduced. */
const OLD_NAME = /^[a-z][a-z0-9-]{0,40}$/;

/**
 * Parse a same-origin guide URL into a normalized `GuideAddress`, or null for external or non-guide URLs.
 * Normalizes legacy paths (`/guide/building`, `/guide/building.md`) to `/guide/building/`.
 */
export function guideAddress(url: URL): GuideAddress | null {
  if (url.origin !== location.origin) return null;
  const m = url.pathname.match(PATH);
  if (!m) return null;
  const [, section, page] = m;
  const path = page ? `${GUIDE_PATH}${section}/${page}` : section ? `${GUIDE_PATH}${section}/` : INDEX_PATH;
  let id: string | null = null;
  try {
    id = decodeURIComponent(url.hash.slice(1));
  } catch {
    // Ignore malformed percent-encoding in the URL hash.
  }
  return { path, id: id && ID.test(id) ? id : null };
}

/** Format a `GuideAddress` as a relative URL (e.g. `/guide/programming/commands#slots`). */
export function addressHref({ path, id }: GuideAddress): string {
  return id ? `${path}#${id}` : path;
}

/** Resolve `href` relative to `base` and parse it as a `GuideAddress`, or null if not a guide link. */
export function linkAddress(href: string | null, base: string): GuideAddress | null {
  if (href === null) return null;
  try {
    return guideAddress(new URL(href, new URL(base, location.origin)));
  } catch {
    return null;
  }
}

/** Parse a path or legacy bare section name read from `localStorage` into a `GuideAddress`. */
export function rememberedAddress(text: string | null): GuideAddress | null {
  if (!text) return null;
  if (OLD_NAME.test(text)) return { path: `${GUIDE_PATH}${text}/`, id: null };
  return text.startsWith(GUIDE_PATH) ? linkAddress(text, GUIDE_PATH) : null;
}

/** Return the section landing-page path containing `path` (e.g. `/guide/programming/`), or null for the index. */
export function sectionPath(path: string): string | null {
  const m = path.match(new RegExp(`^/guide/(${SLUG})/`));
  return m ? `${GUIDE_PATH}${m[1]}/` : null;
}

// -- Index parsing --

const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);
const items = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** Normalize an index path string, returning null if it is not a valid guide path. */
function indexPath(value: unknown): string | null {
  const path = text(value);
  return path ? (linkAddress(path, INDEX_PATH)?.path ?? null) : null;
}

/** Validate and normalize a page's heading list from untrusted JSON. */
function headingsOf(value: unknown): GuideHeading[] {
  return items(value).flatMap((h): GuideHeading[] => {
    if (!isRecord(h) || typeof h.id !== "string" || !ID.test(h.id)) return [];
    const title = text(h.title);
    return title ? [{ id: h.id, title, level: h.level === 3 ? 3 : 2 }] : [];
  });
}

/** Validate and normalize the `/guide/index.json` payload, dropping malformed entries. */
export function guideIndexOf(value: unknown): GuideIndex {
  const index = isRecord(value) ? value : {};
  const sections = items(index.sections).flatMap((s): GuideSection[] => {
    if (!isRecord(s)) return [];
    const [slug, title, path] = [text(s.slug), text(s.title), indexPath(s.path)];
    if (!slug || !title || !path) return [];
    const pages = items(s.pages).flatMap((p): GuidePage[] => {
      if (!isRecord(p)) return [];
      const [slug, title, path] = [text(p.slug), text(p.title), indexPath(p.path)];
      if (!slug || !title || !path) return [];
      return [{ slug, title, path, headings: headingsOf(p.headings) }];
    });
    return [{ slug, title, path, headings: headingsOf(s.headings), pages }];
  });
  const builtins = items(index.builtins).flatMap((b): GuideBuiltin[] => {
    if (!isRecord(b)) return [];
    const [name, path] = [text(b.name), text(b.path)];
    return name && path && linkAddress(path, INDEX_PATH) ? [{ name, path }] : [];
  });
  return { sections, builtins };
}

/** Find the `GuideSection` containing `path`, or null if not found. */
export function sectionOf(index: GuideIndex, path: string): GuideSection | null {
  const section = sectionPath(path);
  return index.sections.find((s) => s.path === section) ?? null;
}

/** Look up the title of a section landing page or child page in `index`. */
export function titleOf(index: GuideIndex, path: string): string | null {
  const section = sectionOf(index, path);
  if (!section) return null;
  return section.path === path ? section.title : (section.pages.find((p) => p.path === path)?.title ?? null);
}

// -- Search --

/** Ranked search hit returned by `searchGuides`. */
export interface GuideResult {
  kind: "builtin" | "page" | "section" | "heading";
  title: string;
  /** Breadcrumb context displayed alongside the hit (e.g. `Programming › Commands`). */
  where: string;
  address: GuideAddress;
}

/** Maximum number of results returned by `searchGuides`. */
export const MOST_RESULTS = 30;

/** Flatten `index` into searchable entries: builtins first, then sections, pages, and headings in order. */
function entries(index: GuideIndex): GuideResult[] {
  const found: GuideResult[] = [];
  for (const b of index.builtins) {
    const address = linkAddress(b.path, INDEX_PATH)!;
    const where = [sectionOf(index, address.path)?.title, titleOf(index, address.path)].filter(Boolean);
    found.push({ kind: "builtin", title: b.name, where: where.join(" › "), address });
  }
  for (const s of index.sections) {
    found.push({ kind: "section", title: s.title, where: "Section", address: { path: s.path, id: null } });
    for (const h of s.headings) {
      found.push({ kind: "heading", title: h.title, where: s.title, address: { path: s.path, id: h.id } });
    }
    for (const p of s.pages) {
      found.push({ kind: "page", title: p.title, where: s.title, address: { path: p.path, id: null } });
      for (const h of p.headings) {
        found.push({
          kind: "heading",
          title: h.title,
          where: `${s.title} › ${p.title}`,
          address: { path: p.path, id: h.id },
        });
      }
    }
  }
  return found;
}

/**
 * Search `index` for entries whose title contains every whitespace-separated word in `query` (case-insensitive).
 * Ranks exact matches, prefix matches, word-prefix matches, and substring matches in order,
 * deduplicating by target address (preferring builtins over headings) and capping at `MOST_RESULTS`.
 */
export function searchGuides(index: GuideIndex, query: string): GuideResult[] {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return [];
  const words = wanted.split(/\s+/);
  const rank = (title: string): number | null => {
    const name = title.toLowerCase();
    if (!words.every((w) => name.includes(w))) return null;
    if (name === wanted) return 0;
    if (name.startsWith(wanted)) return 1;
    return name.split(/[^a-z0-9]+/).some((w) => w.startsWith(words[0])) ? 2 : 3;
  };
  const seen = new Set<string>();
  return entries(index)
    .map((entry, i) => ({ entry, i, rank: rank(entry.title) }))
    .filter((r): r is { entry: GuideResult; i: number; rank: number } => r.rank !== null)
    .sort((a, b) => a.rank - b.rank || a.i - b.i)
    .map((r) => r.entry)
    .filter((r) => {
      const at = addressHref(r.address);
      return !seen.has(at) && seen.add(at);
    })
    .slice(0, MOST_RESULTS);
}
