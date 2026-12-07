// Objects pane: search, gallery, navigation history, creation form, and object inspector.

import {
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent as ReactFocusEvent,
  type FormEvent,
  type KeyboardEvent,
  type Ref as ReactRef,
} from "react";
import { backIsPanes, entryAtLoad, onPop, pushEntry, replaceEntry } from "../../history";
import {
  api,
  ApiError,
  errorText,
  noSuchRoute,
  programs,
  type Found,
  type MadeFrom,
  type Me,
  type ObjectInfo,
  type ObjId,
  type PropInfo,
  type Prototype,
  type SearchFilter,
  type Where,
} from "../../moot";
import { learnView } from "../../names";
import { CreateForm, keptProps, prototypeOf } from "./CreateForm";
import { MadeFromFilter, type MadeFromChoice } from "./MadeFromFilter";
import { OpenObject } from "./ObjChip";
import styles from "./ObjectBrowser.module.css";
import { GalleryList, galleryShown, optionId, ResultList } from "./ObjectList";
import { ObjectView } from "./ObjectView";

export { NEW_PROP_PERMS, NEW_VALUES, NO_NAME, PERMS_C_HINT } from "./AddForms";
export { propertiesLabel, SECTION_NAMES, type SectionId } from "./ObjectView";
export { GALLERY_PROP, galleryNote, ROW_ACTIONS, rowActions, type RowAction } from "./PropRow";

export interface VerbRequest {
  object: ObjId;
  verb: string;
  isNew?: boolean;
  /** Initial command patterns for a newly created verb. */
  commands?: readonly string[];
  /** Target object when opening an inherited verb if the viewer can manage its schedule on that object. */
  on?: ObjId;
}

/** Request to open a property in the text/JSON editor pane. */
export interface TextRequest {
  object: ObjId;
  prop: string;
  /** Edit as JSON (for lists, dicts, or non-string values); otherwise edit as plain text. */
  json?: boolean;
}

export interface ObjectBrowserHandle {
  /** Navigates the browser to object `id`. */
  show(id: ObjId): void;
}

interface Props {
  me: Me;
  onOpenVerb: (request: VerbRequest) => void;
  /** Opens a property in the editor pane; when omitted, text edits inline. */
  onOpenText?: (request: TextRequest) => void;
  /** Counter incremented when external saves require reloading the active object. */
  refresh?: number;
  /** Server change notification (`ChangedEvent`); reloads the active object if its ID matches. */
  changed?: { id: ObjId; seq: number } | null;
  /** Initial object ID to display instead of the player's current room. */
  start?: ObjId | null;
  /** Called after the player recycles an object. */
  onRecycled?: (gone: ObjectInfo) => void;
  /** Called after creating a new object via `CreateForm`. */
  onCreated?: (info: ObjectInfo, where: Where) => void;
  /** Called when an operation hits quota limits (HTTP 429) so `/api/me` can refresh. */
  onQuotaChanged?: () => void;
  ref?: ReactRef<ObjectBrowserHandle>;
}

/** Debounce delay (ms) before issuing text search requests. */
export const SEARCH_DELAY = 250;

/** Navigation stack entry: an object ID or the create form. */
type Place = ObjId | "form";

/** Quick filter toggles shown below the search input. */
const FILTERS: readonly { id: SearchFilter; label: string; title: string }[] = [
  { id: "creatable", label: "Can make from", title: "Only what you can make things from" },
  { id: "mine", label: "Mine", title: "Only what you own" },
];

const withoutForm = (trail: Place[]) => trail.filter((p) => p !== "form");
/** Strips `"form"` entries when persisting trails to browser history. */
const objectsOf = (trail: Place[]) => trail.filter((p): p is ObjId => p !== "form");

/** Browser history action to perform when navigating to an object. */
type Entry = "push" | "replace" | "none";

interface ShowOptions {
  /** Push the previous location onto the back trail (default `true`). */
  remember?: boolean;
  /** Refresh the currently displayed object in place without altering navigation or history. */
  reload?: boolean;
  /** History operation override (defaults to `"push"` when `remember` is true, else `"none"`). */
  entry?: Entry;
  /** Explicit trail restored from browser history navigation. */
  trail?: Place[];
}

/** Minimally scrolls `scroller` to bring `option` into view. */
function reveal(option: HTMLElement, scroller: HTMLElement): void {
  const row = option.getBoundingClientRect();
  const box = scroller.getBoundingClientRect();
  if (row.top < box.top) scroller.scrollTop -= box.top - row.top;
  else if (row.bottom > box.bottom) scroller.scrollTop += Math.min(row.bottom - box.bottom, row.top - box.top);
}

export function ObjectBrowser(props: Props) {
  const { me, onOpenVerb, onOpenText, refresh = 0, changed: changedObject = null, start = null } = props;
  const { onRecycled, onCreated, onQuotaChanged, ref } = props;
  const [first] = useState(start); // Captured once on mount.
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<SearchFilter[]>([]);
  const [madeFrom, setMadeFrom] = useState<MadeFromChoice | null>(null);
  // Pairs search results with their serialized query key so stale results are ignored.
  const [results, setResults] = useState<{ for: string; found: Found[] } | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [gallery, setGallery] = useState<Prototype[] | null>(null);
  const [galleryError, setGalleryError] = useState<string | null>(null);
  const [galleryAge, setGalleryAge] = useState(0); // Incremented to trigger gallery refreshes.
  const [galleryAll, setGalleryAll] = useState(false); // Expanded gallery toggle.
  const [open, setOpen] = useState(false); // Whether the dropdown listing is open.
  // Highlighted row index from keyboard/pointer navigation; null defaults to row 0 once current.
  const [picked, setPicked] = useState<number | null>(null);
  const [info, setInfo] = useState<ObjectInfo | null>(null);
  const [viewError, setViewError] = useState<string | null>(null);
  const [trail, setTrailShown] = useState<Place[]>([]); // Back navigation stack.
  const trailNow = useRef<Place[]>([]); // Synchronous mirror of trail for async show() calls.
  const setTrail = useCallback((next: Place[] | ((t: Place[]) => Place[])) => {
    trailNow.current = typeof next === "function" ? next(trailNow.current) : next;
    setTrailShown(trailNow.current);
  }, []);
  // Active CreateForm session, preserved while hidden so Back restores in-progress input.
  const [making, setMaking] = useState<{ prototype: Prototype; kept: PropInfo[]; seq: number } | null>(null);
  const [onForm, setOnForm] = useState(false);
  const [wizard, setWizard] = useState(false);
  // Object IDs with their inherited-properties section expanded for this pane session.
  const [unfolded, setUnfolded] = useState<ReadonlySet<ObjId>>(() => new Set());
  const shownId = useRef<ObjId | null>(null); // Currently loaded object ID.
  const at = useRef<Place | null>(null); // Active view (object ID or "form").
  const searchSeq = useRef(0);
  const showSeq = useRef(0);
  const gallerySeq = useRef(0);
  const formSeq = useRef(0);
  const top = useRef<HTMLDivElement | null>(null);
  const popover = useRef<HTMLDivElement | null>(null);
  const box = useRef<HTMLDivElement | null>(null); // Scrollable pane body.
  const searchBox = useRef<HTMLInputElement | null>(null);
  const leftWindow = useRef(false); // Prevents auto-opening the popover when returning focus to the window.
  const listboxId = useId();
  const galleryHeading = useId();

  const q = query.trim();
  // Show the gallery when no query or filter is active; any filter runs a search.
  const listing = q === "" && filters.length === 0 && madeFrom === null ? "gallery" : "search";
  const ancestry = useMemo(() => (madeFrom ? [{ id: madeFrom.id, not: madeFrom.not }] : []), [madeFrom]);
  const searchKey = JSON.stringify([q, filters, ancestry]);

  const search = useCallback(async (text: string, narrowed: readonly SearchFilter[], made: readonly MadeFrom[]) => {
    const seq = ++searchSeq.current;
    try {
      const found = await api.search(text, narrowed, made);
      if (seq !== searchSeq.current) return;
      setResults({ for: JSON.stringify([text, narrowed, made]), found });
      setPicked(null);
      setSearchError(null);
    } catch (error) {
      if (seq === searchSeq.current) setSearchError(errorText(error));
    }
  }, []);

  // Debounce text queries; run immediately when filtering without search text.
  useEffect(() => {
    if (listing !== "search") return;
    const timer = setTimeout(() => void search(q, filters, ancestry), q ? SEARCH_DELAY : 0);
    return () => clearTimeout(timer);
  }, [listing, q, filters, ancestry, search]);

  /** Clears search state and cancels in-flight searches so the gallery is shown again. */
  function forgetResults() {
    searchSeq.current++;
    setResults(null);
    setSearchError(null);
  }

  const loadGallery = useCallback(() => {
    const seq = ++gallerySeq.current;
    return api.gallery().then(
      (found) => {
        if (seq !== gallerySeq.current) return;
        setGallery(found);
        setGalleryError(null);
      },
      (error) =>
        seq === gallerySeq.current &&
        setGalleryError(
          noSuchRoute(error) || (error instanceof ApiError && error.status === 404)
            ? "This server has no gallery yet."
            : `Could not load the gallery: ${errorText(error)}`,
        ),
    );
  }, []);

  // Load the gallery whenever it is active or invalidated.
  useEffect(() => {
    if (listing === "gallery") void loadGallery();
  }, [listing, galleryAge, loadGallery]);

  /**
   * Loads and displays object `id`, updating the back trail and browser history.
   * When `reload` is true, refreshes object data in place without changing navigation state.
   */
  const show = useCallback(
    async (id: ObjId, { remember = true, reload = false, entry, trail: given }: ShowOptions = {}) => {
      const seq = ++showSeq.current;
      try {
        const found = await api.object(id);
        learnView(found);
        if (seq !== showSeq.current) return;
        if (!reload) {
          const previous = at.current;
          const was = trailNow.current;
          const stepped = remember && previous !== null && previous !== id ? [...was.slice(-49), previous] : was;
          trailNow.current = given ?? stepped;
          if (trailNow.current !== was) setTrailShown(trailNow.current);
          at.current = id;
          setOnForm(false);
          const step = entry ?? (remember ? "push" : "none");
          if (step === "push" && previous !== id) pushEntry(id, objectsOf(trailNow.current));
          else if (step !== "none") replaceEntry(id, objectsOf(trailNow.current));
        }
        shownId.current = id;
        setInfo(found);
        setViewError(null);
      } catch (error) {
        if (seq === showSeq.current) setViewError(`Could not show #${id}: ${errorText(error)}`);
      }
    },
    [],
  );

  const showHere = useCallback((id: ObjId) => void show(id), [show]);
  useImperativeHandle(ref, () => ({ show: showHere }), [showHere]);

  /** Fetches the player object to determine wizard status and navigates to their current room. */
  const here = useCallback(
    (entry: Entry = "push") =>
      api.object(me.player).then(
        (player) => {
          setWizard(player.wizard);
          if (player.location) void show(player.location.id, { entry });
          else setViewError("You are nowhere, so there is no room to show.");
        },
        (error) => setViewError(`Could not find where you are: ${errorText(error)}`),
      ),
    [me.player, show],
  );

  // Initial navigation: explicit start prop, URL hash/history entry, or the player's current room.
  useEffect(() => {
    const opened = first === null ? entryAtLoad() : null;
    if (first !== null) void show(first);
    else if (opened) void show(opened.object, { remember: false, entry: "replace", trail: opened.trail });
    else void here("replace");
  }, [here, show, first]);

  // Handle browser Back/Forward and manual hash edits.
  useEffect(
    () =>
      onPop((popped) => {
        if (popped.kind === "entry") {
          void show(popped.entry.object, { remember: false, entry: "none", trail: popped.entry.trail });
        } else if (popped.kind === "hash") {
          void show(popped.object, { entry: "replace" }); // Direct hash navigation.
        } else {
          setTrail([]);
          at.current = null;
          void here("none"); // Returned to the initial history entry.
        }
      }),
    [show, here, setTrail],
  );

  // Reload the active object when external edits trigger a refresh.
  useEffect(() => {
    if (refresh > 0 && shownId.current !== null) void show(shownId.current, { reload: true });
  }, [refresh, show]);

  // Reload only if a server ChangedEvent matches the currently displayed object.
  useEffect(() => {
    if (changedObject && shownId.current === changedObject.id) void show(changedObject.id, { reload: true });
  }, [changedObject, show]);

  /**
   * Navigates back one step, delegating to `history.back()` when browser history matches the pane
   * trail so both stay in sync.
   */
  function back() {
    const kept = making ? trail : withoutForm(trail);
    const previous = kept[kept.length - 1];
    if (previous === undefined) return;
    if (previous !== "form" && backIsPanes(objectsOf(kept))) {
      history.back(); // onPop handles showing the previous object.
      return;
    }
    setTrail(kept.slice(0, -1));
    if (previous === "form") {
      showSeq.current++; // Ignore any in-flight object fetch.
      at.current = "form";
      setOnForm(true);
    } else void show(previous, { remember: false, entry: "replace" });
  }

  /** Opens `CreateForm` for `prototype`, pushing the current view onto the back trail. */
  function createFrom(prototype: ObjectInfo) {
    const previous = at.current;
    setTrail((t) =>
      previous === null || previous === "form" ? withoutForm(t) : [...withoutForm(t).slice(-49), previous],
    );
    showSeq.current++;
    at.current = "form";
    const kept = keptProps(prototype.props, me.player);
    setMaking({ prototype: prototypeOf(prototype), kept, seq: ++formSeq.current });
    setOnForm(true);
  }

  /** Closes `CreateForm` without creating an object and returns to the prototype view. */
  function cancelForm() {
    const parent = making?.prototype.id;
    setMaking(null);
    const kept = withoutForm(trail);
    setTrail(kept[kept.length - 1] === parent ? kept.slice(0, -1) : kept);
    if (parent !== undefined) void show(parent, { remember: false, entry: "replace" });
  }

  /** Displays a newly created object, pushes a history entry, and refreshes the gallery. */
  function created(made: ObjectInfo, where: Where) {
    setMaking(null);
    setTrail(withoutForm);
    showSeq.current++; // Ignore any in-flight fetch so the returned snapshot stays visible.
    learnView(made);
    pushEntry(made.id, objectsOf(trailNow.current));
    at.current = shownId.current = made.id;
    setOnForm(false);
    setInfo(made);
    setViewError(null);
    setGalleryAge((n) => n + 1); // Child count may have changed.
    onCreated?.(made, where);
  }

  function onSearch(e: FormEvent) {
    e.preventDefault();
    if (listing === "search") void search(q, filters, ancestry);
  }

  function toggle(filter: SearchFilter) {
    const next = FILTERS.map((f) => f.id).filter((f) => (f === filter) !== filters.includes(f));
    setFilters(next);
    setPicked(null);
    setOpen(true); // Reveal filtered results.
    if (next.length === 0 && !q && madeFrom === null) forgetResults();
  }

  /** Applies or clears the ancestry filter and opens the result list. */
  function chooseMadeFrom(next: MadeFromChoice | null) {
    setMadeFrom(next);
    setPicked(null);
    setOpen(true);
    if (next === null && filters.length === 0 && !q) forgetResults();
  }

  const reload = () => {
    if (shownId.current !== null) void show(shownId.current, { reload: true });
    setGalleryAge((n) => n + 1); // Fertility or gallery flag may have changed.
  };

  /** Removes a recycled object from history/results and navigates to its former location. */
  function recycled(gone: ObjectInfo) {
    const where = gone.location?.id;
    setTrail((t) => {
      const kept = t.filter((p) => p !== gone.id);
      return kept[kept.length - 1] === where ? kept.slice(0, -1) : kept; // Avoid duplicate back entry for destination.
    });
    setResults((found) => found && { ...found, found: found.found.filter((f) => f.id !== gone.id) });
    setPicked(null);
    if (making?.prototype.id === gone.id) setMaking(null);
    shownId.current = null;
    at.current = null;
    setInfo(null);
    setGalleryAge((n) => n + 1);
    // Replace the history entry pointing to the deleted object.
    if (gone.location) void show(gone.location.id, { remember: false, entry: "replace" });
    else void here("replace");
    onRecycled?.(gone);
  }

  /** Applies an updated `ObjectInfo` snapshot in place without pushing history. */
  function changed(now: ObjectInfo) {
    learnView(now);
    if (shownId.current !== now.id) return;
    showSeq.current++; // Ignore stale in-flight fetches.
    setInfo(now);
    setViewError(null);
  }

  const isWizard = wizard || me.wizard === true;
  const formShown = making !== null && onForm;

  // -- Search and gallery listing --

  // Render the listing inline when no object or form is open; otherwise render it as a popover.
  const inBody = !formShown && info === null;
  const popoverShown = open && !inBody;
  const expanded = inBody || popoverShown;
  const rows: readonly { id: ObjId }[] =
    listing === "gallery" ? galleryShown(gallery ?? [], galleryAll) : (results?.found ?? []);
  // True when displayed rows match the current search input and filters.
  const current = listing === "gallery" ? gallery !== null : results?.for === searchKey;
  // Highlight row 0 by default (command-palette style) until arrow keys or hover select another.
  const active =
    !expanded || rows.length === 0
      ? -1
      : picked !== null
        ? Math.min(picked, rows.length - 1)
        : open && current
          ? 0
          : -1;
  const activeId = active < 0 ? null : rows[active].id;

  function close() {
    setOpen(false);
    setPicked(null);
  }

  /** Closes the listing and navigates to `id`. */
  function choose(id: ObjId) {
    close();
    void show(id);
  }

  /** Handles arrow-key wrapping, Enter selection, and Escape inside the search input. */
  function onBoxKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); // Keep caret position in the search input.
      setOpen(true);
      if (!popoverShown && !inBody) return; // First arrow press opens the popover on row 0.
      if (rows.length === 0) return;
      const last = rows.length - 1;
      const down = e.key === "ArrowDown";
      setPicked(
        active < 0 ? (down ? 0 : last) : down ? (active === last ? 0 : active + 1) : active === 0 ? last : active - 1,
      );
    } else if (e.key === "Enter" && activeId !== null) {
      e.preventDefault(); // Select active row instead of submitting search.
      choose(activeId);
    } else if (e.key === "Escape") {
      e.preventDefault(); // Prevent native search-input clear so typed query is preserved.
    }
  }

  /** Closes the popover on Escape; bubbles to workspace only when already closed. */
  function onSearchKeys(e: KeyboardEvent) {
    if (e.key !== "Escape" || !open) return;
    if (popoverShown) e.stopPropagation();
    close();
  }

  // Close the popover when focus moves outside the search bar and popover (not on window blur).
  function onFocusOut(e: ReactFocusEvent) {
    const next = e.relatedTarget;
    if (open && next instanceof Node && !top.current?.contains(next) && !popover.current?.contains(next)) close();
  }

  // Close the popover on clicks outside the search bar and popover.
  useEffect(() => {
    if (!open) return;
    function onPointerDown(e: PointerEvent) {
      const target = e.target;
      if (target instanceof Node && (top.current?.contains(target) || popover.current?.contains(target))) return;
      setOpen(false);
      setPicked(null);
    }
    document.addEventListener("pointerdown", onPointerDown, true);
    return () => document.removeEventListener("pointerdown", onPointerDown, true);
  }, [open]);

  // Track window blur while focused on searchBox so regaining window focus does not re-open the popover.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const left = () => {
      leftWindow.current = document.activeElement !== null && document.activeElement === searchBox.current;
    };
    const back = () => {
      timer = setTimeout(() => (leftWindow.current = false));
    };
    window.addEventListener("blur", left);
    window.addEventListener("focus", back);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("blur", left);
      window.removeEventListener("focus", back);
    };
  }, []);

  // Keep the keyboard-highlighted option scrolled into view.
  useEffect(() => {
    if (activeId === null) return;
    const option = document.getElementById(optionId(listboxId, activeId));
    const scroller = popoverShown ? popover.current : box.current;
    if (option && scroller) reveal(option, scroller);
  }, [activeId, popoverShown, listboxId]);

  // Scroll newly shown objects or forms back to the top if the pane was scrolled past them.
  const shownKey = formShown ? "form" : info?.id;
  useLayoutEffect(() => {
    const pane = box.current;
    const shown = pane?.querySelector(":scope > article:not([hidden]), :scope > div:not([hidden]) > form");
    if (!pane || !shown) return;
    const above = shown.getBoundingClientRect().top - pane.getBoundingClientRect().top;
    if (above < 0) pane.scrollTop += above;
  }, [shownKey]);

  const listbox = { id: listboxId, active, onChoose: choose, onHover: setPicked };
  const listed =
    listing === "gallery" ? (
      <section className={styles.listing} aria-labelledby={galleryHeading}>
        <h3 id={galleryHeading} className={styles.sectionHead}>
          Gallery
        </h3>
        <p className={styles.hint}>What you can make things from. Choose one, then Create from this.</p>
        {galleryError && (
          <p className="problem" role="alert">
            {galleryError}
          </p>
        )}
        <GalleryList {...listbox} prototypes={gallery} all={galleryAll} onShowAll={setGalleryAll} />
      </section>
    ) : (
      <section className={styles.listing} aria-label="Search results">
        {searchError && (
          <p className="problem" role="alert">
            {searchError}
          </p>
        )}
        <ResultList {...listbox} results={results?.found ?? null} searched={q !== ""} failed={searchError !== null} />
      </section>
    );

  return (
    <OpenObject.Provider value={showHere}>
      <div className={styles.browser} onBlur={onFocusOut}>
        <div className={styles.top} ref={top} onKeyDown={onSearchKeys}>
          <form className={styles.search} role="search" onSubmit={onSearch}>
            <input
              ref={searchBox}
              type="search"
              role="combobox"
              className="field"
              aria-label="Search objects"
              aria-autocomplete="list"
              aria-expanded={expanded}
              aria-controls={listboxId}
              aria-activedescendant={activeId === null ? undefined : optionId(listboxId, activeId)}
              placeholder="Search objects"
              value={query}
              spellCheck={false}
              autoCapitalize="none"
              autoCorrect="off"
              onFocus={() => {
                if (leftWindow.current) leftWindow.current = false;
                else setOpen(true);
              }}
              onClick={() => setOpen(true)}
              onKeyDown={onBoxKey}
              onChange={(e) => {
                setQuery(e.target.value);
                setPicked(null);
                setOpen(true);
                if (!e.target.value.trim() && filters.length === 0 && madeFrom === null) forgetResults();
              }}
            />
            <button
              type="button"
              className="button"
              onClick={() => {
                close();
                void here();
              }}
              title="Show the room you are in"
            >
              Here
            </button>
          </form>
          <div className={styles.toggles} role="group" aria-label="Show only">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                className="button pill"
                aria-pressed={filters.includes(f.id)}
                title={f.title}
                onClick={() => toggle(f.id)}
              >
                {f.label}
              </button>
            ))}
            <MadeFromFilter choice={madeFrom} onChoose={chooseMadeFrom} />
          </div>
        </div>

        <div className={styles.body}>
          {/* Popover overlays the view; mousedown preventDefault keeps focus in the search box. */}
          {!inBody && (
            <div
              ref={popover}
              className={styles.popover}
              hidden={!popoverShown}
              onMouseDown={(e) => e.preventDefault()}
              onKeyDown={onSearchKeys}
            >
              {listed}
            </div>
          )}
          <div className={styles.view} ref={box}>
            {inBody && listed}
            {viewError && (
              <p className="problem" role="alert">
                {viewError}
              </p>
            )}
            {making && (
              <div hidden={!formShown}>
                <CreateForm
                  key={making.seq}
                  prototype={making.prototype}
                  kept={making.kept}
                  onCancel={cancelForm}
                  onCreated={created}
                  onQuotaChanged={onQuotaChanged}
                />
              </div>
            )}
            {info && (
              <ObjectView
                key={info.id}
                info={info}
                viewer={me.player}
                wizard={isWizard}
                programmer={isWizard || programs(me)}
                hidden={formShown}
                canGoBack={(making ? trail : withoutForm(trail)).length > 0}
                onBack={back}
                onReload={reload}
                onOpenVerb={onOpenVerb}
                onOpenText={onOpenText}
                onRecycled={recycled}
                onCreateFrom={() => createFrom(info)}
                onChanged={changed}
                onQuotaChanged={onQuotaChanged}
                inheritedOpen={unfolded.has(info.id)}
                onInheritedOpen={(open) =>
                  setUnfolded((now) => {
                    const next = new Set(now);
                    if (open) next.add(info.id);
                    else next.delete(info.id);
                    return next;
                  })
                }
              />
            )}
          </div>
        </div>
      </div>
    </OpenObject.Provider>
  );
}
