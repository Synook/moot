// Embedded in-app Guide pane backed by `/guide/index.json` and `/guide/*` HTML pages,
// supporting section navigation, instant search, and deep links from editor tooltips.

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { errorText, fetchGuide, fetchGuideIndex, IN_GUIDE_TAB } from "../../moot";
import styles from "./GuidePane.module.css";
import { guideLink, headingId, renderGuide, type DrawnGuide, type GuideEntry, type GuideLink } from "./guidePage";
import {
  addressHref,
  guideIndexOf,
  INDEX_PATH,
  linkAddress,
  rememberedAddress,
  searchGuides,
  sectionOf,
  sectionPath,
  titleOf,
  type GuideAddress,
  type GuideIndex,
  type GuideResult,
} from "./guides";

/** `localStorage` key storing the last visited guide path. */
export const GUIDE_KEY = "moot.guide";

/** External request to open a guide address (e.g. `/guide/reference/builtins#name_of`); `n` disambiguates repeats. */
export interface GuideRequest {
  address: string;
  n: number;
}

interface Props {
  /** Defer fetching the index and page until the pane is first shown. */
  active?: boolean;
  /** External guide navigation request; each new request navigates and moves focus. */
  open?: GuideRequest | null;
}

/** Current navigation target, whether focus should move to it, and a monotonic navigation counter. */
interface At extends GuideAddress {
  focus: boolean;
  n: number;
}

/** Fetch result for the guide page at `path`. */
type Page = { path: string } & (
  | { state: "shown"; drawn: DrawnGuide }
  | { state: "none" } // 404 for this path.
  | { state: "no guides" } // Server has no guides configured.
  | { state: "error"; text: string }
);

/** Filter state for reference pages (`wide` searches entry bodies in addition to headings). */
export interface EntryFilter {
  query: string;
  wide: boolean;
}

/** Path prefix for reference pages that display the entry filter bar. */
const REFERENCE = `${INDEX_PATH}reference/`;

/** Fetch state for `/guide/index.json`. */
type Index = { state: "shown"; index: GuideIndex } | { state: "none" } | { state: "error"; text: string };

/** Top scroll offset (px) when jumping to or tracking a heading. */
const ABOVE = 12;

function remember(path: string): void {
  try {
    localStorage.setItem(GUIDE_KEY, path);
  } catch {
    // Ignore storage errors (e.g. private browsing or quota limits).
  }
}

/** Read the last visited guide address from `localStorage`, defaulting to the index page. */
function storedAddress(): GuideAddress {
  try {
    return rememberedAddress(localStorage.getItem(GUIDE_KEY)) ?? { path: INDEX_PATH, id: null };
  } catch {
    return { path: INDEX_PATH, id: null };
  }
}

const requested = (open: GuideRequest | null): GuideAddress | null =>
  open ? linkAddress(open.address, INDEX_PATH) : null;

export function GuidePane({ active = true, open = null }: Props) {
  // Start at an externally requested address if provided; otherwise restore the last viewed page.
  const [at, setAt] = useState<At>(() => {
    const asked = requested(open);
    return { ...(asked ?? storedAddress()), focus: asked !== null, n: 0 };
  });
  const [page, setPage] = useState<Page | null>(null);
  const [index, setIndex] = useState<Index | null>(null);
  const [wanted, setWanted] = useState(active); // Latched true once the pane has been shown, triggering fetches.
  // Active heading ID tracked while scrolling for the current navigation (`n`), or null at top.
  const [scrolled, setScrolled] = useState<{ n: number; id: string | null } | null>(null);
  // Persisted TOC expansion state per page kind (open on narrative pages, collapsed on reference pages).
  const [tocOpen, setTocOpen] = useState({ read: true, reference: false });
  const [filter, setFilter] = useState<EntryFilter>({ query: "", wide: false });
  const scroller = useRef<HTMLDivElement>(null);
  const seq = useRef(0);
  const jumped = useRef<{ n: number; top: number } | null>(null); // Scroll top recorded after programmatic jump.
  const [asked, setAsked] = useState(open); // Last handled `open` prop reference.
  if (active && !wanted) setWanted(true);

  // Navigate to `to` and clear any active entry filter so the target heading is visible.
  const go = useCallback((to: GuideAddress, focus: boolean) => {
    setAt((was) => ({ ...to, focus, n: was.n + 1 }));
    setFilter((was) => (was.query ? { ...was, query: "" } : was));
  }, []);
  const follow = useCallback((to: GuideAddress) => go(to, true), [go]);

  if (open !== asked) {
    setAsked(open);
    const to = requested(open);
    if (to) go(to, true);
  }

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    fetchGuideIndex().then(
      (answer) => {
        if (live) setIndex(answer.found ? { state: "shown", index: guideIndexOf(answer.index) } : { state: "none" });
      },
      (error) => {
        if (live) setIndex({ state: "error", text: `Could not fetch the list of guides: ${errorText(error)}` });
      },
    );
    return () => {
      live = false;
    };
  }, [wanted]);

  const path = at.path;
  useEffect(() => {
    if (!wanted) return;
    if (path === INDEX_PATH) {
      remember(path);
      return;
    }
    const n = ++seq.current;
    fetchGuide(path).then(
      (answer) => {
        if (n !== seq.current) return;
        if (answer.found) {
          setPage({ path, state: "shown", drawn: renderGuide(answer.html, path, follow) });
          remember(path);
        } else setPage({ path, state: answer.guides ? "none" : "no guides" });
      },
      (error) => {
        if (n !== seq.current) return;
        setPage({ path, state: "error", text: `Could not fetch the guide: ${errorText(error)}` });
      },
    );
  }, [wanted, path, follow]);

  const shown = path === INDEX_PATH ? null : page !== null && page.path === path ? page : null;
  const ready = path === INDEX_PATH ? index : shown; // Loaded content for `path`, or null while fetching.

  // Scroll to the requested heading (or page top) once loaded, and focus it for user-initiated navigation.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box || !ready) return;
    const heading = at.id ? box.querySelector<HTMLElement>(`[id="${headingId(at.id)}"]`) : null;
    if (heading) box.scrollTop += heading.getBoundingClientRect().top - box.getBoundingClientRect().top - ABOVE;
    else box.scrollTop = 0;
    jumped.current = { n: at.n, top: box.scrollTop };
    const focus = heading ?? (at.focus ? box.querySelector<HTMLElement>("h1") : null);
    if (at.focus && focus) {
      focus.tabIndex = -1;
      focus.focus({ preventScroll: true });
    }
  }, [ready, at]);

  /** Update the tracked heading ID based on the current scroll position for the "Open in a tab" link. */
  function track() {
    const box = scroller.current;
    const went = jumped.current;
    if (!box || !went || went.n !== at.n || Math.abs(box.scrollTop - went.top) < 2) return; // Ignore jump scroll.
    const top = box.getBoundingClientRect().top + ABOVE + 4;
    let id: string | null = null;
    for (const h of box.querySelectorAll<HTMLElement>("h2[id], h3[id]")) {
      if (h.closest("[hidden]")) continue; // Skip headings hidden by the entry filter.
      if (h.getBoundingClientRect().top > top) break;
      id = h.id.replace(/^guide-/, "");
    }
    const n = at.n;
    setScrolled((was) => (was && was.n === n && was.id === id ? was : { n, id }));
  }

  const headingNow = scrolled && scrolled.n === at.n ? scrolled.id : at.id;
  const listed = index?.state === "shown" ? index.index : null;
  const section = listed ? sectionOf(listed, path) : null;
  const search = useGuideSearch(listed, follow);
  const kind = sectionPath(path) === REFERENCE ? "reference" : "read";

  return (
    <div className={styles.pane}>
      <div className={styles.top}>
        {listed && (
          <nav className={styles.choose} aria-label="Guides">
            <select
              className={`field ${styles.list}`}
              aria-label="Section"
              value={section?.path ?? INDEX_PATH}
              onChange={(e) => go({ path: e.target.value, id: null }, false)}
            >
              <option value={INDEX_PATH}>All guides</option>
              {listed.sections.map((s) => (
                <option key={s.path} value={s.path}>
                  {s.title}
                </option>
              ))}
            </select>
            {section && section.pages.length > 0 && (
              <select
                className={`field ${styles.list}`}
                aria-label="Page"
                value={section.pages.some((p) => p.path === path) ? path : section.path}
                onChange={(e) => go({ path: e.target.value, id: null }, false)}
              >
                <option value={section.path}>Overview</option>
                {section.pages.map((p) => (
                  <option key={p.path} value={p.path}>
                    {p.title}
                  </option>
                ))}
              </select>
            )}
          </nav>
        )}
        {listed && search.box}
        <a className={`link ${styles.out}`} href={addressHref({ path, id: headingNow })} {...IN_GUIDE_TAB}>
          Open in a tab
        </a>
      </div>
      <div className={styles.body}>
        <div className={styles.scroller} ref={scroller} onScroll={track}>
          {path === INDEX_PATH ? (
            <IndexPage index={index} follow={follow} />
          ) : (
            <>
              {shown === null && <p className="muted">Fetching the guide…</p>}
              {shown?.state === "error" && (
                <p className="problem" role="alert">
                  {shown.text}
                </p>
              )}
              {shown?.state === "none" && <p className="muted">There is no such guide. Choose another.</p>}
              {shown?.state === "no guides" && <p className="muted">This server has no guides yet.</p>}
              {shown?.state === "shown" && (
                <GuidePage
                  drawn={shown.drawn}
                  index={listed}
                  path={path}
                  follow={follow}
                  tocOpen={tocOpen[kind]}
                  onToc={(open) => setTocOpen((was) => ({ ...was, [kind]: open }))}
                  filter={kind === "reference" ? filter : null}
                  onFilter={setFilter}
                />
              )}
            </>
          )}
        </div>
        {search.results}
      </div>
    </div>
  );
}

/**
 * Renders a guide page with breadcrumbs, optional reference filter, table of contents, body, and pager.
 * Hides the table of contents while an active filter hides entries.
 */
function GuidePage(props: {
  drawn: DrawnGuide;
  index: GuideIndex | null;
  path: string;
  follow: (to: GuideAddress) => void;
  tocOpen: boolean;
  onToc: (open: boolean) => void;
  /** Active entry filter on reference pages, or null on non-reference pages. */
  filter: EntryFilter | null;
  onFilter: (filter: EntryFilter) => void;
}) {
  const { drawn, index, path, follow, tocOpen, onToc, filter, onFilter } = props;
  const filtered = filter !== null && drawn.entries.length > 0;
  const kept = filtered ? drawn.entries.map((entry) => keeps(filter, entry)) : [];
  const filtering = filtered && filter.query.trim() !== "";
  // Prefer the canonical title from the guide index over raw link text when linking to a page top.
  const called = (link: GuideLink) => (index && !link.address.id && titleOf(index, link.address.path)) || link.text;
  const pager = (link: GuideLink | null, rel: "prev" | "next") =>
    link &&
    guideLink(
      link.address,
      follow,
      <>
        <span className={styles.direction}>{rel === "prev" ? "Previous" : "Next"}</span> <span>{called(link)}</span>
      </>,
      { rel, className: styles[rel] },
    );
  return (
    <>
      {drawn.crumbs.length > 0 && (
        <nav className={styles.crumbs} aria-label="Where you are">
          <ol>
            {drawn.crumbs.map((link, i) => (
              <li key={i}>{guideLink(link.address, follow, link.text)}</li>
            ))}
          </ol>
        </nav>
      )}
      <article className={styles.guide} aria-label={drawn.title ?? path}>
        {drawn.head}
        {filtered && (
          <EntryFilterBox
            filter={filter}
            onFilter={onFilter}
            kept={kept.filter(Boolean).length}
            of={drawn.entries.length}
          />
        )}
        {drawn.toc && !filtering && (
          <details className={styles.toc} open={tocOpen} onToggle={(e) => onToc(e.currentTarget.open)}>
            <summary>On this page</summary>
            <nav aria-label="On this page">{drawn.toc}</nav>
          </details>
        )}
        {filtered
          ? [
              ...drawn.intro,
              ...drawn.entries.map((entry, i) => (
                <div key={`entry-${i}`} hidden={!kept[i]}>
                  {entry.nodes}
                </div>
              )),
            ]
          : drawn.body}
      </article>
      {(drawn.prev || drawn.next) && (
        <nav className={styles.pager} aria-label="Pages">
          {pager(drawn.prev, "prev")}
          {pager(drawn.next, "next")}
        </nav>
      )}
    </>
  );
}

/** Return true if every query word matches `entry.heading` (or `entry.text` when `filter.wide` is set). */
export function keeps(filter: EntryFilter, entry: Pick<GuideEntry, "heading" | "text">): boolean {
  const words = filter.query.toLowerCase().split(/\s+/).filter(Boolean);
  const where = (filter.wide ? entry.text : entry.heading).toLowerCase();
  return words.every((word) => where.includes(word));
}

/** Filter input and match counter for reference pages; Escape clears non-empty text without bubbling. */
function EntryFilterBox(props: {
  filter: EntryFilter;
  onFilter: (filter: EntryFilter) => void;
  kept: number;
  of: number;
}) {
  const { filter, onFilter, kept, of } = props;
  const id = useId();
  return (
    <div className={styles.filter}>
      <input
        type="search"
        className="field"
        aria-label="Filter"
        placeholder="Filter"
        aria-describedby={id}
        value={filter.query}
        spellCheck={false}
        autoCapitalize="none"
        autoCorrect="off"
        onChange={(e) => onFilter({ ...filter, query: e.target.value })}
        onKeyDown={(e) => {
          if (e.key !== "Escape" || !filter.query) return; // Let Escape bubble to the workspace when already empty.
          e.preventDefault();
          e.stopPropagation();
          onFilter({ ...filter, query: "" });
        }}
      />
      <label className={styles.wide}>
        <input
          type="checkbox"
          checked={filter.wide}
          onChange={(e) => onFilter({ ...filter, wide: e.target.checked })}
        />
        Search descriptions too
      </label>
      <p id={id} className={styles.count} role="status">
        {filter.query.trim() ? `${kept} of ${of}` : ""}
      </p>
    </div>
  );
}

/** Landing page listing every guide section and its pages from `/guide/index.json`. */
function IndexPage({ index, follow }: { index: Index | null; follow: (to: GuideAddress) => void }) {
  if (index === null) return <p className="muted">Fetching the guides…</p>;
  if (index.state === "error") {
    return (
      <p className="problem" role="alert">
        {index.text}
      </p>
    );
  }
  if (index.state === "none" || index.index.sections.length === 0) {
    return <p className="muted">This server has no guides yet.</p>;
  }
  return (
    <article className={styles.guide} aria-label="The guides">
      <h1>The guides</h1>
      {index.index.sections.map((s) => (
        <div key={s.path}>
          <h2>{guideLink({ path: s.path, id: null }, follow, s.title)}</h2>
          {s.pages.length > 0 && (
            <ul>
              {s.pages.map((p) => (
                <li key={p.path}>{guideLink({ path: p.path, id: null }, follow, p.title)}</li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </article>
  );
}

/**
 * Guide search combobox and dropdown overlay. Supports ArrowUp/ArrowDown wrapping, Enter to open
 * the selected (or first) match, and Escape to dismiss the list before bubbling to the workspace.
 */
function useGuideSearch(index: GuideIndex | null, open: (to: GuideAddress) => void) {
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(false);
  const [active, setActive] = useState(-1);
  const id = useId();
  const results = useMemo(() => (index ? searchGuides(index, query) : []), [index, query]);
  const listed = shown && query.trim() !== "";
  const option = (i: number) => `${id}-${i}`;

  function choose(result: GuideResult) {
    setQuery("");
    setShown(false);
    setActive(-1);
    open(result.address);
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); // Keep the text caret from moving while navigating results.
      setShown(true);
      if (results.length === 0) return;
      const last = results.length - 1;
      const down = e.key === "ArrowDown";
      setActive(
        active < 0 ? (down ? 0 : last) : down ? (active === last ? 0 : active + 1) : active === 0 ? last : active - 1,
      );
    } else if (e.key === "Enter" && listed && results.length > 0) {
      e.preventDefault();
      choose(results[Math.max(active, 0)]);
    } else if (e.key === "Escape") {
      e.preventDefault(); // Prevent native `<input type="search">` from clearing the query on Escape.
      if (!listed) return;
      e.stopPropagation(); // Consume Escape when closing the list so the workspace does not focus the console.
      setShown(false);
    }
  }

  const box = (
    <div className={styles.search} role="search">
      <input
        type="search"
        role="combobox"
        className="field"
        aria-label="Search the guides"
        placeholder="Search the guides"
        aria-autocomplete="list"
        aria-expanded={listed}
        aria-controls={id}
        aria-activedescendant={listed && active >= 0 && active < results.length ? option(active) : undefined}
        value={query}
        spellCheck={false}
        autoCapitalize="none"
        autoCorrect="off"
        onChange={(e) => {
          setQuery(e.target.value);
          setShown(true);
          setActive(-1);
        }}
        onFocus={() => setShown(true)}
        onBlur={() => setShown(false)}
        onKeyDown={onKeyDown}
      />
    </div>
  );

  const list = listed && (
    <div className={styles.results} onMouseDown={(e) => e.preventDefault()}>
      {/* Prevent blur on mouseDown so clicking a result fires before the dropdown closes. */}
      {results.length > 0 ? (
        <ul id={id} role="listbox" aria-label="Search results">
          {results.map((r, i) => (
            <li
              key={addressHref(r.address)}
              id={option(i)}
              role="option"
              aria-selected={i === active}
              onClick={() => choose(r)}
            >
              <span className={r.kind === "builtin" ? styles.builtin : undefined}>{r.title}</span>{" "}
              <span className={styles.where}>{r.where}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted" role="status">
          Nothing matches that. Try other words.
        </p>
      )}
    </div>
  );

  return { box, results: list };
}
