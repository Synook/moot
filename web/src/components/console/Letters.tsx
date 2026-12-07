// Transcript inbox/conversation cards (`@inbox`, `@read`) and inline message composer
// that temporarily replaces the command line while writing a private message.

import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { objectLine, type NamedLine } from "../../commands";
import {
  agoLabel,
  api,
  errorText,
  MAX_MESSAGE,
  toDate,
  whenLabel,
  type InboxCard,
  type Letter,
  type LettersCard,
  type NamePart,
  type PlayerStatus,
} from "../../moot";
import { isTouchScreen } from "./CommandLine";
import { Icon } from "../common/icons";
import { CARD_NAME_MOST, modified, Name, NameMark, nameInLine, opens, shortened, tapped, useStops } from "../objects/Parts";
import styles from "./Letters.module.css";

export const INBOX_HEADING = "Inbox";
export const NEW_MESSAGES = "New messages";
export const messagesWith = (name: string) => `Messages with ${name}`;
export const EARLIER = "Earlier messages";
export const SHOW_REST = "Show the rest";
export const SHOW_LESS = "Show less";
/** Keyboard hint shown in the composer on non-touch devices (touch devices insert newlines on Enter). */
export const ENTER_SENDS = "Enter sends. Shift+Enter starts a new line.";

/** Approximate line limit before long messages collapse behind a toggle. */
export const FOLD_LINES = 12;
/** Character count threshold where the composer starts showing the remaining-length counter. */
export const COUNT_FROM = MAX_MESSAGE - 200;
/** Fallback characters-per-line estimate used by `foldsAt` when DOM measurement is unavailable. */
const LINE_CHARS = 70;

/** Format the composer character counter, adding a warning when `length` exceeds `most`. */
export function lengthText(length: number, most = MAX_MESSAGE): string {
  const counted = `${length.toLocaleString("en-US")} of ${most.toLocaleString("en-US")} characters.`;
  return length > most ? `${counted} Make it shorter to send it.` : counted;
}

/** Count Unicode code points in `text`, matching the server's message limit. */
export const lengthOf = (text: string) => [...text].length;

/** Collapse whitespace and line breaks into single spaces for one-line previews. */
const oneLine = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");

/** Estimate whether `text` exceeds `FOLD_LINES` when layout measurement is unavailable. */
export function foldsAt(text: string): boolean {
  const lines = text.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / LINE_CHARS)), 0);
  return lines > FOLD_LINES;
}

/** Shared callbacks and menu state passed from `Console` to inbox and letters cards. */
interface CardProps {
  /** Index of the currently open name menu within this card, if any. */
  openedName?: number;
  /** Toggle the context menu for a name at `index`. */
  onOpenName: (index: number, part: NamePart, anchor: HTMLElement) => void;
  /** Send a card-generated command (e.g. `@read` or "Earlier messages"). */
  onRun: (line: NamedLine, e: MouseEvent<HTMLElement>) => void;
  /** Build `aria-describedby` IDs for an object name's kind and player status. */
  describedBy: (part: NamePart, status: PlayerStatus | undefined) => string;
}

/** Interactive object name inside a card, truncated to `CARD_NAME_MOST` and wired into roving focus. */
function CardName({
  part,
  index,
  place,
  stops,
  props,
}: {
  part: NamePart;
  /** Index among interactive names in this card (for menu tracking). */
  index: number;
  /** Index in the card's roving-tabindex stop sequence. */
  place: number;
  stops: ReturnType<typeof useStops>;
  props: CardProps;
}) {
  const status = part.kind === "player" ? part.status : undefined;
  const show = (anchor: HTMLElement) => props.onOpenName(index, part, anchor);
  return (
    <Name
      part={part}
      words={shortened(part.name, CARD_NAME_MOST)}
      status={status}
      stop={place === stops.stop}
      open={props.openedName === index}
      describedBy={props.describedBy(part, status)}
      nameRef={stops.keep(place)}
      onFocus={() => stops.setActive(place)}
      onClick={(e) => tapped(e, show)}
      onKeyDown={(e) => !modified(e) && (opens(e, show) || stops.onKey(e, place))}
    />
  );
}

/** Common roving-tabindex props for non-name buttons inside a card. */
function stopProps(stops: ReturnType<typeof useStops>, place: number) {
  return {
    ref: stops.keep(place),
    tabIndex: place === stops.stop ? 0 : -1,
    onFocus: () => stops.setActive(place),
    onKeyDown: (e: KeyboardEvent<HTMLElement>) => !modified(e) && stops.onKey(e, place),
  };
}

/**
 * Card for `@inbox`: lists conversations newest-first with an interactive player name and a button
 * that runs `@read` for that conversation.
 */
export function InboxCardView({ card, ...props }: CardProps & { card: InboxCard }) {
  const id = useId();
  const rows = card.conversations;
  const stops = useStops(Math.max(1, rows.length * 2));
  return (
    <section className={styles.card} aria-label={INBOX_HEADING}>
      <h2 className={styles.heading}>{INBOX_HEADING}</h2>
      <ul className={styles.rows} aria-label="Conversations">
        {rows.map((row, i) => {
          const other = row.with;
          const latest = `${id}-${i}`;
          return (
            <li key={`${other.id}-${i}`} className={styles.row} data-new={row.unread > 0 || undefined}>
              <span className={styles.rowHead}>
                <span className={styles.rowName}>
                  <CardName part={other} index={i} place={2 * i} stops={stops} props={props} />
                </span>
                <button
                  type="button"
                  className={styles.rowButton}
                  aria-describedby={latest}
                  {...stopProps(stops, 2 * i + 1)}
                  onClick={(e) => props.onRun(objectLine("@read", other.id, nameInLine(other)), e)}
                >
                  <span className="visually-hidden">{`Read your messages with ${other.name}, `}</span>
                  {row.unread > 0 && (
                    <span className={styles.count}>
                      {row.unread} new<span className="visually-hidden">, </span>
                    </span>
                  )}
                  <span className={styles.when} title={whenLabel(row.latest.sent_at)}>
                    {agoLabel(row.latest.sent_at)}
                  </span>
                </button>
              </span>
              <p id={latest} className={styles.latest}>
                {row.latest.from === "me" && "You: "}
                {oneLine(row.latest.text)}
              </p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/**
 * Card for `@read`: displays messages oldest-first with an optional "Earlier messages" pagination
 * button, collapsible long bodies, and per-message action menus.
 */
export function LettersCardView({
  card,
  openedLetter,
  onOpenLetter,
  ...props
}: CardProps & {
  card: LettersCard;
  /** Index of the message whose action menu is currently open, if any. */
  openedLetter?: number;
  /** Toggle the action menu for message `index`. */
  onOpenLetter: (index: number, letter: Letter, anchor: HTMLElement) => void;
}) {
  const id = useId();
  const other = card.with;
  const [shown, setShown] = useState<ReadonlySet<number>>(() => new Set()); // Message numbers expanded by the user.
  const [measured, setMeasured] = useState<ReadonlyMap<number, boolean>>(() => new Map()); // Measured fold overflow per message.
  const words = useRef(new Map<number, HTMLElement>());

  // Measure folded message overflow via ResizeObserver; falls back to `foldsAt` in non-layout environments.
  useLayoutEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const found = new Map<number, boolean>();
      for (const { target } of entries) {
        const el = target as HTMLElement;
        if (el.clientHeight > 0 && el.dataset.folded !== undefined) {
          found.set(Number(el.dataset.number), el.scrollHeight > el.clientHeight + 1);
        }
      }
      if (found.size > 0) setMeasured((was) => new Map([...was, ...found]));
    });
    for (const el of words.current.values()) observer.observe(el);
    return () => observer.disconnect();
  }, [card]);

  const folds = (m: Letter) => measured.get(m.number) ?? foldsAt(m.text);
  // Assign roving-tabindex stop indices in visual order: heading name, Earlier button, then each message's controls.
  let count = 0;
  const heading = other ? count++ : -1;
  const earlier = card.earlier ? count++ : -1;
  const places = card.messages.map((m) => ({
    name: m.from === "them" ? count++ : -1,
    fold: folds(m) ? count++ : -1,
    menu: count++,
  }));
  const stops = useStops(Math.max(1, count));
  const title = other ? messagesWith(other.name) : NEW_MESSAGES;
  let names = other ? 1 : 0; // Sequential index for interactive names (0 is the heading recipient if present).

  return (
    <section className={styles.card} aria-label={title}>
      <h2 className={styles.heading}>
        {other ? (
          <>
            Messages with <CardName part={other} index={0} place={heading} stops={stops} props={props} />
          </>
        ) : (
          NEW_MESSAGES
        )}
      </h2>
      {other && card.earlier && card.messages.length > 0 && (
        <button
          type="button"
          className={`link ${styles.earlier}`}
          {...stopProps(stops, earlier)}
          onClick={(e) => {
            const line = objectLine("@read", other.id, nameInLine(other));
            const before = ` before ${card.messages[0].number}`;
            props.onRun({ text: line.text + before, names: line.names }, e);
          }}
        >
          {EARLIER}
        </button>
      )}
      <ol className={styles.letters} aria-label={title}>
        {card.messages.map((m, i) => {
          const whose = m.from === "them" ? (other ?? m.other ?? null) : null;
          const at = places[i];
          const folded = at.fold >= 0 && !shown.has(m.number);
          const text = `${id}-${m.number}`;
          const nameIndex = whose ? names++ : -1;
          return (
            <li key={m.number} className={styles.letter} data-new={m.new || undefined} data-mine={!whose || undefined}>
              <p className={styles.meta}>
                {whose ? (
                  <CardName part={whose} index={nameIndex} place={at.name} stops={stops} props={props} />
                ) : (
                  <span className={styles.you}>You</span>
                )}
                <span className="visually-hidden">, </span>
                <When at={m.sent_at} />
                {m.new && (
                  <>
                    <span className="visually-hidden">, </span>
                    <span className={styles.newMark}>new</span>
                  </>
                )}
              </p>
              <p
                id={text}
                ref={(el) => {
                  if (el) words.current.set(m.number, el);
                  else words.current.delete(m.number);
                }}
                className={styles.words}
                data-number={m.number}
                data-folded={!shown.has(m.number) || undefined}
              >
                {m.text}
              </p>
              {at.fold >= 0 && (
                <button
                  type="button"
                  className={`link ${styles.fold}`}
                  aria-expanded={!folded}
                  aria-controls={text}
                  {...stopProps(stops, at.fold)}
                  onClick={() =>
                    setShown((was) => {
                      const now = new Set(was);
                      if (now.has(m.number)) now.delete(m.number);
                      else now.add(m.number);
                      return now;
                    })
                  }
                >
                  {folded ? SHOW_REST : SHOW_LESS}
                </button>
              )}
              <button
                type="button"
                className={`icon-button ${styles.letterMenu}`}
                aria-label={`More for message ${m.number}`}
                title={whose ? "Reply, delete or report" : "Delete"}
                aria-haspopup="menu"
                aria-expanded={openedLetter === i}
                {...stopProps(stops, at.menu)}
                onKeyDown={(e) => {
                  if (modified(e)) return;
                  if (!opens(e, (anchor) => onOpenLetter(i, m, anchor))) stops.onKey(e, at.menu);
                }}
                onClick={(e) => tapped(e, (anchor) => onOpenLetter(i, m, anchor))}
              >
                <Icon name="more" />
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/** Relative message timestamp with the full date revealed on hover/focus and always exposed to screen readers. */
function When({ at }: { at: number }) {
  const full = whenLabel(at);
  return (
    <time className={styles.when} dateTime={toDate(at)?.toISOString()} title={full}>
      {agoLabel(at)}
      <span className={styles.full} aria-hidden="true">
        , {full}
      </span>
      <span className="visually-hidden">, {full}</span>
    </time>
  );
}

/**
 * Inline private-message composer that temporarily replaces the command line.
 * Auto-focuses on open and when `focus` increments (including on touch devices); Enter submits on
 * fine-pointer devices while Escape cancels.
 */
export function WritingBox({
  to,
  text,
  onText,
  onSent,
  onCancel,
  focus,
  fieldRef,
}: {
  to: NamePart;
  text: string;
  onText: (text: string) => void;
  /** Called after the message is sent (`"key"` for Enter, `"control"` for button). */
  onSent: (cause: "key" | "control") => void;
  /** Called when cancelling via Escape or the Cancel button. */
  onCancel: (cause: "key" | "control") => void;
  /** Counter incremented by the parent to re-focus the textarea. */
  focus: number;
  fieldRef?: (el: HTMLTextAreaElement | null) => void;
}) {
  const id = useId();
  const field = useRef<HTMLTextAreaElement | null>(null);
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const fine = !isTouchScreen();
  const length = lengthOf(text);
  const over = length > MAX_MESSAGE;
  const counted = length >= COUNT_FROM;
  const hint = counted ? lengthText(length) : fine ? ENTER_SENDS : "";

  useLayoutEffect(() => {
    field.current?.focus({ preventScroll: true });
  }, [focus, to.id]);

  async function send(cause: "key" | "control") {
    if (sending || over || !text.trim()) return;
    setSending(true);
    setRefusal(null);
    try {
      await api.sendMessage(to.id, text);
      onSent(cause);
    } catch (error) {
      setRefusal(errorText(error));
      setSending(false);
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation(); // Consume Escape so the workspace shortcut handler does not intercept it.
      onCancel("key");
      return;
    }
    if (e.key !== "Enter" || !fine || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault(); // Submit on bare Enter (fine pointers only); Shift+Enter inserts a newline.
    void send("key");
  }

  return (
    <section className={styles.writing} aria-label={`Message to ${to.name}`}>
      <p className={styles.to}>
        To <NameMark name={to.name} kind={to.kind} />
      </p>
      <textarea
        ref={(el) => {
          field.current = el;
          fieldRef?.(el);
        }}
        id={`${id}-field`}
        className={`field ${styles.field}`}
        rows={3}
        value={text}
        aria-label={`Message to ${to.name}`}
        aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(e) => {
          onText(e.target.value);
          setRefusal(null);
        }}
        onKeyDown={onKeyDown}
      />
      <div className={styles.foot}>
        <p id={`${id}-hint`} className={styles.hint} data-over={over || undefined}>
          {hint}
        </p>
        <span className={styles.buttons}>
          <button type="button" className="button" onClick={() => onCancel("control")}>
            Cancel
          </button>
          <button
            type="button"
            className={`button primary${sending ? " busy" : ""}`}
            disabled={sending || over || !text.trim()}
            onClick={() => void send("control")}
          >
            Send
          </button>
        </span>
      </div>
      {refusal && (
        <p className={`problem ${styles.refusal}`} role="alert">
          {refusal}
        </p>
      )}
    </section>
  );
}
