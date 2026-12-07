// Rich `Text` part renderer and contextual action menu for clickable player, room,
// exit, and object references inside console output and room cards.

import {
  createContext,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import type { NamedLine } from "../../commands";
import { partText, type NamePart, type ObjId, type Part, type PartKind, type PlayerStatus, type Ref } from "../../moot";
import { Icon } from "../common/icons";
import { StatusDot } from "../common/StatusDot";
import styles from "./Parts.module.css";

/** State for an open name context menu, tying it to a line, part index, and anchor element. */
export interface OpenName {
  line: number;
  index: number;
  part: NamePart;
  anchor: HTMLElement;
}

interface PartsProps {
  parts: readonly Part[];
  /** Zero-based index among object parts on this line with an open menu. */
  opened?: number;
  /** Toggles the context menu for the clicked or activated object part. */
  onOpen: (index: number, part: NamePart, anchor: HTMLElement) => void;
  /** Returns `aria-describedby` IDs announcing object kind and player status on focus. */
  describedBy: (part: NamePart, status: PlayerStatus | undefined) => string;
}

/** Computes the next roving-tabindex stop for arrow, Home, and End keys. */
function step(key: string, at: number, count: number): number | null {
  if (key === "ArrowRight" || key === "ArrowDown") return Math.min(at + 1, count - 1);
  if (key === "ArrowLeft" || key === "ArrowUp") return Math.max(at - 1, 0);
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}

/**
 * Manages roving tabindex across `count` interactive stops (object names and fold buttons).
 * Tracks element refs via `keep` and handles arrow, Home, and End navigation in `onKey`.
 */
export function useStops(count: number) {
  const [active, setActive] = useState(0);
  const stops = useRef<(HTMLElement | null)[]>([]);
  const stop = Math.min(active, count - 1);
  return {
    stop,
    setActive,
    keep: (index: number) => (el: HTMLElement | null) => {
      stops.current[index] = el;
    },
    focus: (index: number) => stops.current[index]?.focus(),
    onKey(e: KeyboardEvent<HTMLElement>, index: number): boolean {
      const to = step(e.key, index, count);
      if (to === null) return false;
      e.preventDefault();
      e.stopPropagation();
      setActive(to);
      stops.current[to]?.focus();
      return true;
    },
  };
}

/** Returns true when Ctrl, Meta, or Alt is held so page shortcuts are not intercepted. */
export const modified = (e: KeyboardEvent) => e.ctrlKey || e.metaKey || e.altKey;

/** Activates a name's menu on Enter or Space; returns true if handled. */
export function opens(e: KeyboardEvent<HTMLElement>, open: (anchor: HTMLElement) => void): boolean {
  if (e.key !== "Enter" && e.key !== " ") return false;
  e.preventDefault(); // Prevent page scroll on Space.
  e.stopPropagation(); // Prevent console key handler from capturing the key.
  open(e.currentTarget);
  return true;
}

/** Opens a name menu on click unless the user dragged to select text. */
export function tapped(e: MouseEvent<HTMLElement>, open: (anchor: HTMLElement) => void): void {
  if (String(window.getSelection() ?? "")) return;
  open(e.currentTarget);
}

/** Renders a line's text and interactive object parts with roving tabindex navigation. */
export function Parts({ parts, opened, onOpen, describedBy }: PartsProps) {
  // Map each part position to its index among non-string object parts (-1 for plain text).
  let count = 0;
  const indexOf = parts.map((part) => (typeof part === "string" ? -1 : count++));
  const stops = useStops(count);

  return parts.map((part, at) => {
    if (typeof part === "string") return <Fragment key={at}>{part}</Fragment>;
    const index = indexOf[at];
    const open = (anchor: HTMLElement) => onOpen(index, part, anchor);
    return (
      <Name
        key={at}
        part={part}
        status={undefined}
        stop={index === stops.stop}
        open={opened === index}
        describedBy={describedBy(part, undefined)}
        nameRef={stops.keep(index)}
        onFocus={() => stops.setActive(index)}
        onClick={(e) => tapped(e, open)}
        onKeyDown={(e) => !modified(e) && (opens(e, open) || stops.onKey(e, index))}
      />
    );
  });
}

/** Non-interactive styled name badge (used in the compose header). */
export function NameMark({ name, kind }: { name: string; kind: PartKind }) {
  return (
    <span className={styles.mark} data-part={kind}>
      {name}
    </span>
  );
}

/** Maximum names shown on a room card line before folding the remainder. */
export const CARD_FOLD = 30;
/** Display character limits for room card headings and body names. */
export const CARD_HEADING_MOST = 200;
export const CARD_NAME_MOST = 80;

/** Truncates `text` to `most` characters with `"..."`, matching server `_short`. */
export function shortened(text: string, most: number): string {
  return text.length <= most ? text : `${text.slice(0, most - 3)}...`;
}

/** Element of a split card line: plain text or an indexed `NamePart`. */
type Piece = string | { part: NamePart; index: number };

/** Splits `parts` on newlines into lines of `Piece`s, numbering each `NamePart` sequentially. */
function cardLines(parts: readonly Part[]): Piece[][] {
  const lines: Piece[][] = [[]];
  let index = 0;
  for (const part of parts) {
    if (typeof part !== "string") {
      lines[lines.length - 1].push({ part, index: index++ });
      continue;
    }
    part.split("\n").forEach((words, i) => {
      if (i > 0) lines.push([]);
      if (words) lines[lines.length - 1].push(words);
    });
  }
  return lines;
}

/**
 * Splits a card line when it contains more than `fold` names, returning the leading pieces,
 * hidden name count (`more`), and trailing text after the last name.
 */
function folded(line: Piece[], fold: number): { shown: Piece[]; more: number; after: Piece[] } {
  const names = line.filter((p) => typeof p !== "string").length;
  if (names <= fold) return { shown: line, more: 0, after: [] };
  let seen = 0;
  const cut = line.findIndex((p) => typeof p !== "string" && ++seen === fold);
  const last = line.findLastIndex((p) => typeof p !== "string");
  return { shown: [...line.slice(0, cut + 1), " "], more: names - fold, after: line.slice(last + 1) };
}

interface CardPartsProps extends PartsProps {
  /** Resolves live status for a player part on the card. */
  statusOf: (part: NamePart) => PlayerStatus | undefined;
  /** Wrapper renderer for the card's first line (room heading). */
  heading: (children: ReactNode) => ReactNode;
  /** Wrapper renderer for the card's body lines (omitted if there are none). */
  body: (children: ReactNode) => ReactNode;
  /** Maximum names shown per body line before collapsing (defaults to `CARD_FOLD`). */
  fold?: number;
}

/**
 * Renders a room card from a `CardEvent`'s `Text` parts.
 * Renders the first line as an unmarked heading button, applies player status dots and name
 * truncation (`CARD_HEADING_MOST` / `CARD_NAME_MOST`), folds long lines past `fold` names,
 * and connects all names and fold toggles under a single roving tabindex.
 */
export function CardParts({
  parts,
  opened,
  onOpen,
  statusOf,
  describedBy,
  heading,
  body,
  fold = CARD_FOLD,
}: CardPartsProps) {
  const [open, setOpen] = useState<ReadonlySet<number>>(() => new Set()); // Expanded line indices.
  const after = useRef<number | null>(null); // Stop index to focus after unfolding a focused button.
  const lines = cardLines(parts);
  const whole = (line: Piece[]) => ({ shown: line, more: 0, after: [] });
  const drawn = lines.map((line, at) => (at === 0 || open.has(at) ? whole(line) : folded(line, fold)));
  const named = (pieces: Piece[]) => pieces.filter((p) => typeof p !== "string").length;
  const count = drawn.reduce((n, l) => n + named(l.shown) + (l.more ? 1 : 0), 0); // Total focusable stops.
  const stops = useStops(count);

  useLayoutEffect(() => {
    if (after.current === null) return;
    stops.focus(after.current);
    after.current = null;
  });

  let next = 0; // Running roving-tabindex stop counter.
  function piece(p: Piece, at: number, plain: boolean): ReactNode {
    if (typeof p === "string") return <Fragment key={at}>{p}</Fragment>;
    const { part, index } = p;
    const place = next++;
    const status = part.kind === "player" && part.words === undefined ? statusOf(part) : undefined;
    const show = (anchor: HTMLElement) => onOpen(index, part, anchor);
    const words = part.words ?? shortened(part.name, plain ? CARD_HEADING_MOST : CARD_NAME_MOST);
    return (
      <Name
        key={at}
        part={part}
        words={words}
        plain={plain}
        status={status}
        stop={place === stops.stop}
        open={opened === index}
        describedBy={describedBy(part, status)}
        nameRef={stops.keep(place)}
        onFocus={() => stops.setActive(place)}
        onClick={(e) => tapped(e, show)}
        onKeyDown={(e) => !modified(e) && (opens(e, show) || stops.onKey(e, place))}
      />
    );
  }
  function line({ shown, more, after: rest }: (typeof drawn)[number], at: number, plain: boolean): ReactNode {
    const pieces = shown.map((p, i) => piece(p, i, plain && i === 0));
    if (!more) return pieces;
    const place = next++;
    const unfold = (e: MouseEvent<HTMLButtonElement>) => {
      if (e.currentTarget === document.activeElement) after.current = place; // Focus first newly revealed name.
      setOpen((was) => new Set(was).add(at));
    };
    return (
      <>
        {pieces}
        <button
          ref={stops.keep(place)}
          type="button"
          className={styles.fold}
          tabIndex={place === stops.stop ? 0 : -1}
          aria-expanded={false}
          onFocus={() => stops.setActive(place)}
          onClick={unfold}
          onKeyDown={(e) => !modified(e) && stops.onKey(e, place)}
        >
          and {more} more
        </button>
        {rest.map((p, i) => piece(p, shown.length + i, false))}
      </>
    );
  }

  const [head, ...rest] = drawn;
  const top = heading(line(head, 0, true));
  const below = rest.map((l, i) => (
    <Fragment key={i}>
      {i > 0 && "\n"}
      {line(l, i + 1, false)}
    </Fragment>
  ));
  return (
    <>
      {top}
      {rest.length > 0 && body(below)}
    </>
  );
}

/**
 * Interactive inline object name or link button that opens a context menu.
 * Supports custom display text (`words`), unmarked heading style (`plain`), and a player status dot.
 */
export function Name({
  part,
  words = partText(part),
  plain = false,
  status,
  stop,
  open,
  describedBy,
  nameRef,
  onFocus,
  onClick,
  onKeyDown,
}: {
  part: NamePart;
  words?: string;
  plain?: boolean;
  status: PlayerStatus | undefined;
  stop: boolean;
  open: boolean;
  describedBy?: string;
  nameRef: (el: HTMLElement | null) => void;
  onFocus: () => void;
  onClick: (e: MouseEvent<HTMLElement>) => void;
  onKeyDown: (e: KeyboardEvent<HTMLElement>) => void;
}) {
  const link = part.words !== undefined;
  return (
    <span
      ref={nameRef}
      role="button"
      tabIndex={stop ? 0 : -1}
      className={link ? styles.link : plain ? `${styles.plain} ${styles.name}` : `${styles.mark} ${styles.name}`}
      data-part={part.kind}
      aria-haspopup="menu"
      aria-expanded={open}
      aria-describedby={describedBy}
      onFocus={onFocus}
      onClick={onClick}
      onKeyDown={onKeyDown}
    >
      {status ? <Dotted status={status} text={words} /> : words}
    </span>
  );
}

/**
 * Renders a player status dot inline with the first word of `text` so the dot never orphans
 * at a line break. The dot is `aria-hidden` because status is announced via `aria-describedby`.
 */
function Dotted({ status, text }: { status: PlayerStatus; text: string }) {
  const first = /^\s*\S*/.exec(text)?.[0] ?? "";
  return (
    <>
      <span className={styles.together}>
        <span aria-hidden="true">
          <StatusDot status={status} />
        </span>
        {first}
      </span>
      {text.slice(first.length)}
    </>
  );
}

/**
 * Context menu action item for an object name or message.
 * `does` dispatches a command, prefills the input at `caret`, opens the object in Objects,
 * starts a player message, or runs a custom callback.
 */
export interface NameMenuItem {
  key: string;
  label: string;
  code?: boolean;
  does:
    | { send: NamedLine }
    | { fill: NamedLine; caret: number }
    | { open: ObjId }
    | { message: Ref }
    | { act: (e: MouseEvent<HTMLElement>) => void };
}

/** Menu sections returned by `menuOf`: primary items, overflow `more` items, optional note, and owner label. */
export interface NameMenuParts {
  items: NameMenuItem[];
  more: NameMenuItem[];
  note?: string;
  whose?: string;
}

/** Formats an ownership suffix for `NameHead` ("yours" or "`name`'s"), or `undefined` if unknown. */
export function whoseLabel(owner: Ref | undefined, player: ObjId | undefined): string | undefined {
  if (!owner) return undefined;
  return owner.id === player ? "yours" : `${owner.name}'s`;
}

/** Context menu header showing the object's styled name, kind, ID, and optional owner. */
export function NameHead({ part, whose }: { part: NamePart; whose?: string }) {
  return (
    <>
      <span className={styles.mark} data-part={part.kind}>
        {part.name}
      </span>{" "}
      <span className={styles.kind}>
        {part.kind} #{part.id}
        {whose && `, ${whose}`}
      </span>
    </>
  );
}

/**
 * Formats an object's display name for command menu labels: collapses whitespace to single spaces,
 * truncates to `CARD_NAME_MOST`, and falls back to `#id` if blank. Commands still send `#id`.
 */
export function nameInLine(part: NamePart): string {
  const words = part.name.split(/\s+/).filter(Boolean).join(" ");
  return words ? shortened(words, CARD_NAME_MOST) : `#${part.id}`;
}

/** Viewport padding and anchor offset (px) for `NameMenu` positioning. */
const EDGE = 8;
const GAP = 4;

/** Label for the expandable overflow toggle at the bottom of `NameMenu`. */
export const MENU_MORE = "More…";

/**
 * Positioned context menu for a clicked object name or message.
 * Anchors below or above `anchor` within `container`, tracks scrolling (closing if the anchor
 * scrolls out of view), expands optional `more` items in place, and handles keyboard navigation
 * and outside-click dismissal.
 */
export function NameMenu({
  anchor,
  head: first,
  items,
  more = [],
  note,
  container,
  scroller,
  onChoose,
  onClose,
}: {
  anchor: HTMLElement;
  head: ReactNode;
  items: readonly NameMenuItem[];
  /** Secondary items tucked under `MENU_MORE` (omitted when empty). */
  more?: readonly NameMenuItem[];
  note?: string;
  container: RefObject<HTMLElement | null>;
  scroller: RefObject<HTMLElement | null>;
  onChoose: (item: NameMenuItem, e: MouseEvent<HTMLElement>) => void;
  onClose: (refocus: boolean) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const head = useId();
  const opener = useId();
  const kept = useId();
  const [showing, setShowing] = useState(false); // Whether the More… group is expanded.
  const group = useRef<HTMLDivElement>(null);
  const shown = useRef(false); // Focuses the first revealed item immediately after expanding More….

  // Reposition on mount, scroll, resize, and More… toggle; close if anchor leaves viewport.
  useLayoutEffect(() => {
    const menu = box.current;
    const holder = container.current;
    const scrolled = scroller.current;
    if (!menu || !holder) return;
    function place() {
      if (!menu || !holder) return;
      const room = holder.getBoundingClientRect();
      const whole = anchor.getBoundingClientRect();
      if (room.height > 0 && (whole.bottom < room.top || whole.top > room.bottom)) return onClose(false);
      const first = anchor.getClientRects()[0] ?? whole;
      const { offsetWidth: width, offsetHeight: height } = menu;
      const left = Math.max(EDGE, Math.min(first.left - room.left, room.width - width - EDGE));
      const below = whole.bottom - room.top + GAP;
      const above = whole.top - room.top - GAP - height;
      const fits = below + height <= room.height || above < 0;
      const top = fits ? Math.max(0, Math.min(below, room.height - height)) : above;
      // When container itself scrolls (for example, Admin pane), offset by scroll position.
      const among = holder === scrolled;
      menu.style.left = `${left + (among ? holder.scrollLeft : 0)}px`;
      menu.style.top = `${top + (among ? holder.scrollTop : 0)}px`;
    }
    place();
    scrolled?.addEventListener("scroll", place, { passive: true });
    window.addEventListener("resize", place);
    return () => {
      scrolled?.removeEventListener("scroll", place);
      window.removeEventListener("resize", place);
    };
  }, [anchor, container, scroller, onClose, showing]); // Re-measure when More… resizes the menu.

  // Focus the first menu item on open, or the menu container if empty.
  useEffect(() => {
    const first = box.current?.querySelector<HTMLElement>("[role=menuitem]") ?? box.current;
    first?.focus({ preventScroll: true });
  }, [anchor]);

  // Move focus to the first newly revealed item when More… expands.
  useLayoutEffect(() => {
    if (!showing || !shown.current) return;
    shown.current = false;
    group.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
  }, [showing]);

  // Dismiss on outside pointerdown; ignore anchor clicks so the anchor toggle does not immediately reopen.
  useEffect(() => {
    const away = (e: Event) => {
      const target = e.target as Node;
      if (box.current?.contains(target) || anchor.contains(target)) return;
      onClose(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [anchor, onClose]);

  function onKeyDown(e: KeyboardEvent) {
    if (e.key === "Escape" || e.key === "Tab") {
      e.preventDefault();
      e.stopPropagation(); // Close the menu without forwarding to the command input.
      onClose(true);
      return;
    }
    const all = Array.from(box.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? []);
    if (all.length === 0) return;
    const at = all.indexOf(document.activeElement as HTMLElement);
    const to =
      e.key === "ArrowDown"
        ? (at + 1) % all.length
        : e.key === "ArrowUp"
          ? (at - 1 + all.length) % all.length
          : e.key === "Home"
            ? 0
            : e.key === "End"
              ? all.length - 1
              : null;
    if (to === null) return;
    e.preventDefault();
    e.stopPropagation();
    all[to].focus();
  }

  return (
    <div ref={box} className={styles.menu} data-name-menu="" tabIndex={-1} onKeyDown={onKeyDown}>
      <p id={head} className={styles.head}>
        {first}
      </p>
      {note && <p className={styles.note}>{note}</p>}
      {(items.length > 0 || more.length > 0) && (
        <div role="menu" aria-labelledby={head} className={styles.items}>
          {items.map(item)}
          {more.length > 0 && (
            <div className={styles.rest}>
              <button
                id={opener}
                type="button"
                role="menuitem"
                tabIndex={-1}
                aria-expanded={showing}
                aria-controls={showing ? kept : undefined}
                className={`menu-item ${styles.item} ${styles.more}`}
                onClick={() => {
                  shown.current = !showing;
                  setShowing(!showing);
                }}
              >
                {MENU_MORE}
                <Icon name="chevron" />
              </button>
              {showing && (
                <div ref={group} id={kept} role="group" aria-labelledby={opener} className={styles.kept}>
                  {more.map(item)}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );

  /** Renders a single menu button invoking `onChoose`. */
  function item(it: NameMenuItem) {
    return (
      <button
        key={it.key}
        type="button"
        role="menuitem"
        tabIndex={-1}
        className={`menu-item ${styles.item}`}
        onClick={(e) => onChoose(it, e)}
      >
        {it.code ? <code>{it.label}</code> : it.label}
      </button>
    );
  }
}

/** Context providing `menuOf` and `choose` for interactive names rendered outside the transcript. */
export interface NameMenusValue {
  menuOf: (part: NamePart) => NameMenuParts;
  choose: (item: NameMenuItem, e: MouseEvent<HTMLElement>) => void;
}

export const NameMenus = createContext<NameMenusValue | null>(null);

/** Portal container and scroll ref for `MenuName` popups rendered outside the transcript. */
export const MenuRoom = createContext<RefObject<HTMLElement | null> | null>(null);

/**
 * Interactive object name for panels outside the console transcript (for example, Admin reports).
 * Opens the shared `NameMenu` via portal into `MenuRoom`, falling back to `NameMark` without context.
 */
export function MenuName({ part }: { part: NamePart }) {
  const menus = useContext(NameMenus);
  const room = useContext(MenuRoom);
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const close = useCallback(
    (refocus: boolean) => {
      if (refocus) anchor?.focus({ preventScroll: true });
      setAnchor(null);
    },
    [anchor],
  );
  if (!menus || !room) return <NameMark name={part.name} kind={part.kind} />;
  const show = (el: HTMLElement) => setAnchor((was) => (was === el ? null : el));
  const holder = room.current;
  const menu = anchor ? menus.menuOf(part) : null;
  return (
    <>
      <Name
        part={part}
        status={undefined}
        stop
        open={anchor !== null}
        nameRef={() => {}}
        onFocus={() => {}}
        onClick={(e) => tapped(e, show)}
        onKeyDown={(e) => !modified(e) && opens(e, show)}
      />
      {anchor &&
        holder &&
        menu &&
        createPortal(
          <NameMenu
            anchor={anchor}
            head={<NameHead part={part} whose={menu.whose} />}
            items={menu.items}
            more={menu.more}
            note={menu.note}
            container={room}
            scroller={room}
            onChoose={(item, e) => {
              setAnchor(null);
              menus.choose(item, e);
            }}
            onClose={close}
          />,
          holder,
        )}
    </>
  );
}
