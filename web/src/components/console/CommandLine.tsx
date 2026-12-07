// Console command input with history navigation, Tab completion popup, inline pattern
// hints, length-limit guards, and lazy CodeMirror `;` evaluation mode.

import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import type { Ref as ReactRef, RefObject } from "react";
import {
  commandWord,
  hintOf,
  isCommandWord,
  lineSent,
  messageParts,
  MESSAGE_WORDS,
  plainLine,
  renamed,
  selfLastOf,
  splitWords,
  standing,
  suggestions,
  thingSpan,
  whereLabel,
  type NamedLine,
  type NameSpan,
  type Suggestion,
  type ThingMatch,
} from "../../commands";
import { loadEditor, useEditorChunk, type EvalStart } from "../../editorChunk";
import {
  MAX_MESSAGE,
  type Builtin,
  type ObjId,
  type OfferedCommand,
  type OpenGuide,
  type Possessives,
  type ThingInReach,
} from "../../moot";
import styles from "./Console.module.css";

const MAX_HISTORY = 200; // Maximum commands retained in Up/Down history.
export const MAX_LINE = 1000; // Server character limit per line (Limits.max_line).
const MAX_ROWS = 50; // Maximum rows shown in the completion popup.
const NO_POSSESSIVES: Possessives = {};
const NO_THINGS: readonly ThingInReach[] = [];
const EMPTY = plainLine("");
/** Focus options for the command line: never scroll the viewport when focusing. */
export const NO_SCROLL: FocusOptions = { preventScroll: true };

/**
 * Reason the command line or code editor is being focused.
 * User-initiated typing actions (`transcript`, `line`, `handback`, `key`) also focus on touch devices;
 * passive or non-typing actions (`menu`, `mount`, `control`, `window`) avoid opening the touch keyboard.
 */
export type FocusCause = "transcript" | "line" | "handback" | "key" | "menu" | "mount" | "control" | "window";

/** Focus causes indicating explicit typing intent that may open the on-screen keyboard on touch devices. */
const ON_TOUCH: ReadonlySet<FocusCause> = new Set(["transcript", "line", "handback", "key"]);

/** Return true when the primary pointer is coarse (touch screen), matching viewport.ts. */
export const isTouchScreen = () =>
  typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;

/**
 * Return whether a text input should accept focus for `cause`.
 * On touch screens, focusing opens the on-screen keyboard, so non-typing causes (mount, tab switches,
 * closing menus, window refocus) are suppressed while explicit typing actions (`ON_TOUCH`) proceed.
 */
export function mayFocus(cause: FocusCause): boolean {
  return ON_TOUCH.has(cause) || !isTouchScreen();
}

/** Focus `field` without scrolling if `mayFocus(cause)` allows it. */
export function focusCommandLine(field: HTMLElement | null | undefined, cause: FocusCause): void {
  if (field && mayFocus(cause)) field.focus(NO_SCROLL);
}

/**
 * Secondary label shown beside a thing in the Tab-completion popup: the canonical name when matched
 * via an alias, and `#id` when multiple matches share the same display name.
 */
export function thingNote(match: ThingMatch, matches: readonly ThingMatch[]): string {
  const same = (m: ThingMatch) => m.name.trim().toLowerCase() === match.name.trim().toLowerCase();
  const alias = match.name === match.thing.name ? "" : match.thing.name;
  const number = matches.some((m) => m !== match && same(m)) ? `#${match.thing.id}` : "";
  return [alias, number].filter(Boolean).join(" ");
}

/** Imperative handle exposed by `CommandLine` to `Console`. */
export interface CommandLineHandle {
  /**
   * Send `line` (expanding object spans to `#id`), recording it in history on success or leaving it
   * in the input on failure. Focuses the input unless `focus` is false or suppressed by `cause`.
   */
  run(line: string | NamedLine, options?: { focus?: boolean; cause?: FocusCause }): void;
  /** Re-submit `line` if it is still the current input value (e.g. after a terms gate lifts). */
  resend(line: string): void;
  /** Populate the input with `line`, place the caret at `caret`, and focus the field for editing. */
  fill(line: NamedLine, caret: number): void;
  /** Clear the input and return true if its current value still equals `line`. */
  take(line: string): boolean;
}

interface Props {
  /**
   * Submit `line` (with object spans resolved to `#id`) while echoing `shown` in the transcript.
   * Return false to keep the line in the input.
   */
  onSend: (line: string, shown: string) => boolean;
  /** Ref to the active input element (plain `<input>` or CodeMirror content). */
  inputRef: RefObject<HTMLElement | null>;
  placeholder?: string;
  /** Enable CodeMirror `;` Python evaluation mode. */
  evaluates: boolean;
  /** Builtins offered for `;` code completion. */
  builtins: readonly Builtin[];
  /** Open a builtin's reference entry in the Guide pane from `;` completion. */
  onGuide?: OpenGuide;
  /** Commands offered in the completion popup (empty while a prompt is active). */
  commands?: readonly OfferedCommand[];
  /** In-reach objects offered for Tab completion (empty while a prompt is active). */
  things?: readonly ThingInReach[];
  /** Active pronoun targets (`his`, `her`, `their`) for possessive inventory Tab completion. */
  possessives?: Possessives;
  /** Connected players offered for Tab completion in player slots. */
  players?: readonly ThingInReach[];
  /** Current player ID, labeled "you" in location hints. */
  player?: ObjId;
  /** Called when a completion popup opens so the parent can refresh stale command data. */
  onPopupOpen?: () => void;
  /** Scroll the transcript up (-1) or down (1) by one page. */
  onPage: (step: -1 | 1) => void;
  /** Extra `aria-describedby` IDs merged with inline hint and length-note IDs. */
  describedBy?: string;
  /** Optional element rendered to the right of the input (e.g. transcript width grip). */
  after?: ReactNode;
  /**
   * Hand off an over-length message command (`command`, extracted `text`, original `line`)
   * to the multi-line message composer.
   */
  onMove?: (command: string, text: string, line: string) => void;
  /** Hide the command bar while preserving its draft text and history (e.g. while composing a message). */
  hidden?: boolean;
  ref?: ReactRef<CommandLineHandle>;
}

/** Warning shown above the command line when the outgoing line exceeds `MAX_LINE`. */
export const LINE_TOO_LONG = `This line is too long. The most is ${MAX_LINE} characters.`;

/** Hint and action label offering to move an over-length message into the message composer. */
export const MESSAGE_HOLDS = `A message can be ${MAX_MESSAGE.toLocaleString("en-US")} characters.`;
export const MOVE_TO_MESSAGE = "Move it into a message";

/** Error notice shown when Enter is blocked because the outgoing line exceeds `MAX_LINE`. */
export function lineRefusedText(count: number): string {
  return `Not sent. This line has ${count} characters, and the most is ${MAX_LINE}.`;
}

/** Count Unicode code points in `line`, matching the server's character limit. */
export function lineLength(line: string): number {
  return line.length - (line.match(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g)?.length ?? 0); // Count each surrogate pair as 1.
}

/** Return true when `line` exceeds `MAX_LINE` code points. */
export function tooLong(line: string): boolean {
  return line.length > MAX_LINE && lineLength(line) > MAX_LINE; // Fast path: UTF-16 length >= code-point length.
}

/** Return true if `line` starts with `;` (eval syntax). */
export const isEval = (line: string) => line.trimStart().startsWith(";");

/** Return true if `line` starts with `@` (triggers the command popup). */
export const isMeta = (line: string) => line.trimStart().startsWith("@");

/** State for cycling through matching objects with Tab / Shift+Tab. */
interface Cycle {
  head: string;
  tail: string;
  matches: ThingMatch[];
  index: number;
}

/** Assemble the input string for the currently selected cycle match. */
const cycled = (c: Cycle) => c.head + c.matches[c.index].text + c.tail;

/** Return true if two `NamedLine` entries have identical text and object spans. */
function sameLine(a: NamedLine | undefined, b: NamedLine): boolean {
  if (a === undefined || a.text !== b.text || a.names.length !== b.names.length) return false;
  return a.names.every((n, i) => n.start === b.names[i].start && n.end === b.names[i].end && n.id === b.names[i].id);
}

/** Plain input state saved before handing off to CodeMirror eval mode. */
interface Handoff {
  line: string;
  start: number;
  end: number;
  backward: boolean;
  focused: boolean;
}

export function CommandLine(props: Props) {
  const { onSend, inputRef, placeholder, evaluates, builtins, onGuide, commands = [], onPopupOpen } = props;
  const { player, onPage, describedBy, after, ref, possessives = NO_POSSESSIVES, onMove, hidden = false } = props;
  const things = props.things ?? NO_THINGS;
  const players = props.players ?? NO_THINGS;
  const listId = useId();
  const hintId = useId();
  // Current input text plus any embedded object-reference spans.
  const [entry, setEntry] = useState<NamedLine>(EMPTY);
  const value = entry.text;
  const [pattern, setPattern] = useState<string | null>(null); // Command pattern completed by Tab, shown as an inline hint.
  const [tabbed, setTabbed] = useState(false); // Popup explicitly opened by Tab for a non-`@` line.
  const [dismissed, setDismissed] = useState(false); // Popup dismissed via Escape or history navigation until next edit.
  const [active, setActive] = useState(0);
  const [cycle, setCycle] = useState<Cycle | null>(null); // Active Tab-completion cycle for object arguments.
  const [refused, setRefused] = useState<{ line: string; count: number } | null>(null); // Over-length line rejected on Enter.
  const noteId = useId();
  const past = useRef<NamedLine[]>([]); // Sent command history, preserving object spans.
  const pastIndex = useRef(0); // Cursor in `past` (`past.length` when editing a new draft).
  const draft = useRef<NamedLine>(EMPTY); // Unsent draft saved while browsing history.
  const selection = useRef<[number, number] | null>(null); // Pending caret/selection range to apply after render.
  const popupList = useRef<HTMLUListElement>(null);
  const coding = evaluates && isEval(value);
  const chunk = useEditorChunk(coding); // Lazily loaded CodeMirror eval chunk.
  const editing = coding && chunk !== null;
  const wasEditing = useRef(editing);
  const handoff = useRef<Handoff | null>(null);
  /** Attach current object spans when `text` matches the plain input value outside eval mode. */
  const named = (text: string): NamedLine => (text === value && !coding ? entry : plainLine(text));

  const typed = value;
  const meta = isMeta(typed);
  // Inline pattern hint for the last Tab-completed command while the input still matches it.
  const hint = useMemo(() => (pattern === null || coding ? null : hintOf(pattern, typed)), [pattern, coding, typed]);
  const rows = useMemo(
    () => (!coding && (meta || tabbed) ? suggestions(commands, typed, meta, things).slice(0, MAX_ROWS) : []),
    [coding, meta, tabbed, commands, typed, things],
  );
  // Active object-completion cycle while the input still matches the cycled string.
  const cycling = !coding && cycle !== null && value === cycled(cycle);
  const thingsOpen = cycling && cycle.matches.length > 1;
  const open = !coding && !thingsOpen && !dismissed && (meta || tabbed) && rows.length > 0;
  const current = rows.length > 0 ? Math.min(active, rows.length - 1) : -1;
  const shown = thingsOpen ? cycle.index : open ? current : -1; // Index of the highlighted row in whichever popup is open.
  // Length warning shown above the input when Enter was refused or the outgoing line exceeds MAX_LINE.
  const refusedNow = refused !== null && refused.line === value;
  const note = refusedNow ? lineRefusedText(refused.count) : tooLong(lineSent(named(value))) ? LINE_TOO_LONG : "";
  const message = note && onMove && !coding ? movable(lineSent(named(value))) : null;

  /** Extract the composer command and body if an over-length line is a supported message command. */
  function movable(sent: string): { command: string; text: string } | null {
    const word = splitWords(sent).word.toLowerCase();
    if (!MESSAGE_WORDS.includes(word) || !commands.some((c) => commandWord(c.pattern).word === word)) return null;
    return messageParts(sent, [...players, ...things.filter((t) => t.where === "player")]);
  }
  const described =
    [describedBy, hint ? hintId : undefined, note ? noteId : undefined].filter(Boolean).join(" ") || undefined;

  // Restore focus and move the caret to the end when leaving CodeMirror eval mode.
  useLayoutEffect(() => {
    const field = inputRef.current;
    if (wasEditing.current && !editing && field instanceof HTMLInputElement) {
      focusCommandLine(field, "handback");
      field.setSelectionRange(field.value.length, field.value.length);
    }
    wasEditing.current = editing;
  }, [editing, inputRef]);

  // Attach the plain input ref, focus on mount (non-touch only), and capture selection for eval handoff.
  const plainField = useCallback(
    (field: HTMLInputElement) => {
      inputRef.current = field;
      focusCommandLine(field, "mount");
      return () => {
        handoff.current = {
          line: field.value,
          start: field.selectionStart ?? field.value.length,
          end: field.selectionEnd ?? field.value.length,
          backward: field.selectionDirection === "backward",
          focused: field.ownerDocument.activeElement === field,
        };
        if (inputRef.current === field) inputRef.current = null;
      };
    },
    [inputRef],
  );

  /** Initial CodeMirror selection and focus state copied from the plain input on handoff. */
  function startEditing(): EvalStart | null {
    const field = handoff.current;
    if (!field) return null;
    if (field.line !== value) return { anchor: value.length, head: value.length, focus: field.focused };
    const [anchor, head] = field.backward ? [field.end, field.start] : [field.start, field.end];
    return { anchor, head, focus: field.focused };
  }

  // Apply deferred caret/selection range after programmatic input updates.
  useLayoutEffect(() => {
    const field = inputRef.current;
    if (selection.current && field instanceof HTMLInputElement) {
      field.setSelectionRange(...selection.current);
      selection.current = null;
    }
  }, [value, inputRef]);

  // Refresh completion data when a popup opens and keep the active row scrolled into view.
  const popupOpen = open || thingsOpen;
  useEffect(() => {
    if (popupOpen) onPopupOpen?.();
  }, [popupOpen, onPopupOpen]);
  useLayoutEffect(() => {
    if (shown < 0) return;
    popupList.current?.children[shown]?.scrollIntoView?.({ block: "nearest" });
  }, [shown]);

  /** Update the input text and adjust or drop embedded object spans for the edit. */
  function retype(next: string) {
    setEntry((was) => (was.text === next ? was : { text: next, names: renamed(was.names, was.text, next) }));
  }

  /** Replace the input text, reset popup/cycle/refusal state, and optionally supply explicit object spans. */
  function change(next: string, { reopen = true, names }: { reopen?: boolean; names?: readonly NameSpan[] } = {}) {
    if (names) setEntry({ text: next, names });
    else retype(next);
    setActive(0);
    setCycle(null);
    setRefused(null);
    if (reopen) setDismissed(false);
    if (!next.trim()) {
      setTabbed(false);
      setPattern(null);
    }
  }

  /** Push a sent line into history (deduplicating consecutive identical entries) and reset the draft. */
  function remember(line: NamedLine) {
    const history = past.current;
    const kept = { text: line.text, names: standing(line) };
    if (!sameLine(history[history.length - 1], kept)) {
      history.push(kept);
      if (history.length > MAX_HISTORY) history.shift();
    }
    pastIndex.current = history.length;
    draft.current = EMPTY;
  }

  function send(line: string): boolean {
    if (!line.trim()) return false;
    const going = named(line);
    const sent = lineSent(going);
    if (tooLong(sent)) {
      setRefused({ line: value, count: lineLength(sent) }); // Keep the over-length line in the input.
      return false;
    }
    if (!onSend(sent, line)) return false;
    remember(going);
    change("");
    setTabbed(false);
    return true;
  }

  useImperativeHandle(ref, () => ({
    run(line: string | NamedLine, { focus = true, cause = "line" }: { focus?: boolean; cause?: FocusCause } = {}) {
      const going = typeof line === "string" ? plainLine(line) : line;
      if (onSend(lineSent(going), going.text)) remember(going);
      else change(going.text, { reopen: false, names: going.names });
      if (focus) focusCommandLine(inputRef.current, cause);
    },
    resend(line: string) {
      if (value === line) send(line);
    },
    take(line: string) {
      if (value !== line) return false;
      clear();
      return true;
    },
    fill(line: NamedLine, caret: number) {
      const field = inputRef.current;
      setDismissed(true); // Keep the completion popup closed until the user types.
      setTabbed(false);
      if (line.text === value && field instanceof HTMLInputElement) {
        setEntry(line); // Identical text may reference a different object ID.
        field.setSelectionRange(caret, caret);
      } else {
        selection.current = [caret, caret];
        change(line.text, { reopen: false, names: line.names });
      }
      focusCommandLine(field, "line");
    },
  }));

  /** Navigate command history (-1 older, +1 newer), saving the current draft and preserving object spans. */
  function step(by: -1 | 1, now: string) {
    const history = past.current;
    const recall = (line: NamedLine) => change(line.text, { reopen: false, names: line.names });
    if (by === -1) {
      if (pastIndex.current === 0) return;
      if (pastIndex.current === history.length) draft.current = now === value ? entry : plainLine(now);
      pastIndex.current -= 1;
      recall(history[pastIndex.current]);
    } else {
      if (pastIndex.current === history.length) return;
      pastIndex.current += 1;
      recall(pastIndex.current === history.length ? draft.current : history[pastIndex.current]);
    }
    setDismissed(true);
    setTabbed(false);
    setPattern(null);
  }

  function clear() {
    pastIndex.current = past.current.length;
    draft.current = EMPTY;
    change("");
  }

  /** Complete the command word from `row`, append a space if arguments follow, and show its inline hint. */
  function complete(row: Suggestion) {
    if (splitWords(typed).rest.length > 0) return;
    const next = row.hint || row.order !== undefined ? `${row.word} ` : row.word;
    retype(next);
    setPattern(row.hint && row.order === undefined ? row.pattern : null);
    setCycle(null);
    selection.current = [next.length, next.length];
    setDismissed(true);
    setTabbed(false);
    focusCommandLine(inputRef.current, "line");
  }

  /** Insert the currently selected object match into the input and optionally keep cycling open. */
  function putThing(c: Cycle, keep: boolean) {
    const next = cycled(c);
    const at = c.head.length + c.matches[c.index].text.length;
    setCycle(keep ? c : null);
    setDismissed(true); // Close the command popup until the user types again.
    setTabbed(false);
    const field = inputRef.current;
    if (next === value && field instanceof HTMLInputElement) field.setSelectionRange(at, at);
    else {
      selection.current = [at, at];
      retype(next);
    }
    focusCommandLine(field, "line");
  }

  /** Complete or cycle the object argument at the caret with Tab; return false if no match applies. */
  function completeThing(field: HTMLInputElement, by: -1 | 1): boolean {
    if (cycling) {
      const n = cycle.matches.length;
      putThing({ ...cycle, index: (cycle.index + by + n) % n }, true);
      return true;
    }
    const line = value;
    const caret = field.selectionStart ?? value.length;
    const span = thingSpan(things, line, caret, commands, possessives, players);
    if (!span) return false;
    const matches = selfLastOf(span.matches, player); // Sort the current player last among matching targets.
    putThing({ head: line.slice(0, span.start), tail: line.slice(span.end), matches, index: 0 }, true);
    return true;
  }

  /** Resolve the line to submit on Enter, expanding a partial command word to the active popup row. */
  function lineToSend(): string {
    let line = value;
    if (open && current >= 0 && rows[current].order === undefined) {
      const { word, rest } = splitWords(line);
      if (rest.length === 0 && !isCommandWord(rows, word)) line = rows[current].word;
    }
    return line;
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    send(coding ? value : lineToSend());
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.nativeEvent.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.shiftKey) {
      // Shift+Tab cycles backward through object matches; otherwise allow default focus movement.
      if (e.key !== "Tab" || !thingsOpen) return;
      completeThing(e.currentTarget, -1);
      e.preventDefault();
      return;
    }
    switch (e.key) {
      case "ArrowUp":
      case "ArrowDown": {
        const by = e.key === "ArrowUp" ? -1 : 1;
        if (thingsOpen) completeThing(e.currentTarget, by);
        else if (open) setActive((current + by + rows.length) % rows.length);
        else step(by, e.currentTarget.value);
        break;
      }
      case "Tab": {
        if (coding) return; // While the eval editor chunk is still loading, let Tab move focus normally.
        if (completeThing(e.currentTarget, 1)) break;
        if (open) {
          complete(rows[current]);
          break;
        }
        const found = suggestions(commands, typed, meta, things);
        if (found.length === 0) return; // No completions available; let Tab move focus normally.
        if (found.length === 1) complete(found[0]);
        else {
          setTabbed(true);
          setDismissed(false);
          setActive(0);
        }
        break;
      }
      case "Escape":
        if (thingsOpen) setCycle(null);
        else if (open) {
          setDismissed(true);
          setTabbed(false);
        } else clear();
        break;
      case "PageUp":
      case "PageDown":
        onPage(e.key === "PageUp" ? -1 : 1);
        break;
      default:
        return;
    }
    e.preventDefault();
  }

  const optionId = (i: number) => `${listId}-${i}`;

  return (
    <>
      <p
        id={noteId}
        className={styles.lineNote}
        data-refused={refusedNow || undefined}
        aria-live="polite"
        hidden={hidden}
      >
        {note}
        {message && (
          <>
            {` ${MESSAGE_HOLDS} `}
            <button
              type="button"
              className={`link ${styles.noteAction}`}
              onClick={() => onMove?.(message.command, message.text, value)}
            >
              {MOVE_TO_MESSAGE}
            </button>
          </>
        )}
      </p>
      {hint && (
        <p id={hintId} className={styles.lineHint} data-hint="" hidden={hidden}>
          <code>
            {hint.map((part, i) => (
              <Fragment key={i}>
                {i > 0 && " "}
                {part.at ? <mark className={styles.hintSlot}>{part.text}</mark> : part.text}
              </Fragment>
            ))}
          </code>
        </p>
      )}
      <form className={styles.prompt} onSubmit={submit} hidden={hidden}>
        {open && (
          <ul ref={popupList} id={listId} className={styles.popup} role="listbox" aria-label="Commands">
            {rows.map((row, i) => (
              <li
                key={row.order === undefined ? row.pattern : `order ${row.order}`}
                id={optionId(i)}
                role="option"
                aria-selected={i === current}
                className={styles.suggestion}
                onMouseDown={(e) => e.preventDefault()} // Keep focus in the input field.
                onClick={() => complete(row)}
              >
                <code className={styles.pattern}>{row.pattern}</code>
                <span className={styles.from}>{row.from}</span>
                {row.description && <span className={styles.description}>{row.description}</span>}
              </li>
            ))}
          </ul>
        )}
        {thingsOpen && (
          <ul ref={popupList} id={listId} className={styles.popup} role="listbox" aria-label="Things in reach">
            {cycle.matches.map((match, i) => {
              const { thing, name } = match;
              const extra = thingNote(match, cycle.matches);
              return (
                <li
                  key={thing.id}
                  id={optionId(i)}
                  role="option"
                  aria-selected={i === cycle.index}
                  className={styles.suggestion}
                  onMouseDown={(e) => e.preventDefault()} // Keep focus in the input field.
                  onClick={() => putThing({ ...cycle, index: i }, false)}
                >
                  {/* Spaces keep flex children separated when read as plain text by screen readers. */}
                  <code className={styles.pattern}>{name}</code>{" "}
                  <span className={styles.from}>{whereLabel(thing, player, things)}</span>
                  {extra && (
                    <>
                      {" "}
                      <span className={styles.from}>{extra}</span>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {editing ? (
          <chunk.EvalLine
            value={value}
            onChange={(text) => change(text)}
            onSubmit={() => send(value)}
            onHistory={(by) => step(by, value)}
            onClear={clear}
            onPage={onPage}
            builtins={builtins}
            onGuide={onGuide}
            label="Command"
            describedBy={described}
            inputRef={inputRef}
            start={startEditing}
          />
        ) : (
          <input
            id="command"
            name="command"
            data-command-line=""
            ref={plainField}
            className={styles.command}
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            enterKeyHint="send"
            placeholder={placeholder}
            value={value}
            aria-label="Command"
            aria-autocomplete="list"
            aria-controls={popupOpen ? listId : undefined}
            aria-activedescendant={shown >= 0 ? optionId(shown) : undefined}
            aria-describedby={described}
            onChange={(e) => change(e.target.value)}
            onKeyDown={onKeyDown}
            onFocus={() => {
              if (coding) loadEditor().catch(() => {}); // Retry loading the eval editor chunk if a previous load failed.
            }}
          />
        )}
        {after}
      </form>
    </>
  );
}
