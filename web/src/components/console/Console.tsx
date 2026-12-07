// Interactive world console: transcript stream, room/examine/message cards, exits bar, and command line.

import {
  useCallback,
  useContext,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent as ReactClipboardEvent,
  type CSSProperties,
  type MouseEvent,
  type ReactNode,
  type Ref as ReactRef,
  type RefObject,
} from "react";
import { flushSync } from "react-dom";
import {
  choiceAnswer,
  objectLine,
  plainLine,
  splitWords,
  thingCommands,
  useCommandList,
  type NamedLine,
} from "../../commands";
import { renderMarkdown } from "../../markdown";
import {
  PART_KINDS,
  partText,
  PLAYER_STATUSES,
  ungated,
  type Builtin,
  type Choice,
  type Letter,
  type NamePart,
  type ObjId,
  type OpenGuide,
  type Part,
  type PlayerStatus,
  type Prompt,
  type SourceLink,
} from "../../moot";
import { blurAfterTap, wasTap } from "../../tap";
import { useConfirm } from "../common/Confirm";
import { OpenObject } from "../objects/ObjChip";
import {
  CardParts,
  NameHead,
  NameMenu,
  nameInLine,
  Parts,
  whoseLabel,
  type NameMenuItem,
  type NameMenuParts,
  type OpenName,
} from "../objects/Parts";
import { CommandLine, focusCommandLine, mayFocus, type CommandLineHandle, type FocusCause } from "./CommandLine";
import styles from "./Console.module.css";
import { Choices, ExamineCard, PromptBlock, Python, RoomCard, TermsGate, ViaTag } from "./ConsoleCards";
import {
  ANSWER_PLACEHOLDER,
  DELETE,
  exitOrder,
  GAG,
  GATE_PLACEHOLDER,
  liveCard,
  MENU_ACCEPT_FIRST,
  MENU_ANSWER_FIRST,
  messageHead,
  NONE,
  NONE_IN_REACH,
  NONE_OFFERED,
  openQuestion,
  REPLY,
  REPORT,
  RESULT,
  SEND_MESSAGE,
  sourceLabel,
  viaLabel,
  viaRoom,
  type CardLine,
  type ConsoleHandle,
  type Here,
  type Line,
} from "./consoleFormat";
import { InboxCardView, LettersCardView, WritingBox } from "./Letters";

export {
  ANSWER_PLACEHOLDER,
  article,
  askerLabel,
  awayLabel,
  continuesBlock,
  DELETE,
  exitOrder,
  GAG,
  GATE_HINT,
  GATE_PLACEHOLDER,
  GATE_REFUSED,
  liveCard,
  MENU_ACCEPT_FIRST,
  MENU_ANSWER_FIRST,
  messageHead,
  openQuestion,
  REPLY,
  REPORT,
  RESULT,
  roomLines,
  SEND_MESSAGE,
  sourceLabel,
  VIA_NAMES,
  viaLabel,
  type CardLine,
  type ConsoleHandle,
  type Here,
  type Line,
  type LineKind,
  type Offer,
  type TextKind,
} from "./consoleFormat";

interface Props {
  lines: readonly Line[];
  /**
   * Send `line` (with object spans resolved to `#id`) while displaying `shown` in the transcript.
   * Return false to leave the line in the input.
   */
  onSend: (line: string, shown: string) => boolean;
  onOpenSource: (source: SourceLink) => void;
  /** Handler for the inline "Reconnect" action on disconnect notices. */
  onReconnect?: () => void;
  /** Handler for the inline "Use here" action when the session was taken over elsewhere. */
  onUseHere?: () => void;
  /** Ref to the active command input element for workspace focus management. */
  inputRef: RefObject<HTMLElement | null>;
  /** Current player ID, excluded from room occupant lists. */
  player?: ObjId;
  /** Active question prompt awaiting the player's next input line. */
  prompt?: Prompt | null;
  /** Enable `;` Python evaluation mode in the command line. */
  evaluates?: boolean;
  /** Show programmer actions (such as "Open in Objects") in object name menus. */
  programmer?: boolean;
  /** Current room state and transcript offsets for live room cards and the exits bar. */
  here?: Here | null;
  /** Show clickable exit chips above the command line. */
  exitsRow?: boolean;
  /**
   * True in Play view (console only): uses a bottom scroll fade instead of a divider rule and
   * tucks Examine, `@` commands, and Open in Objects under a "More…" submenu.
   */
  playing?: boolean;
  /** Optional element placed beside the command input (e.g. transcript width drag handle). */
  widthGrip?: ReactNode;
  /** Terms-gate notice text when the server is blocking commands until terms are accepted. */
  gate?: string | null;
  /** Accept the updated terms and lift the gate, throwing on failure. */
  onAcceptTerms?: () => Promise<void>;
  /** Re-check with the server whether the terms gate is still active; lifts the gate if false. */
  onGateCheck?: () => Promise<boolean>;
  /** Notifies the parent whenever the command list updates the available Python builtins. */
  onBuiltins?: (builtins: readonly Builtin[]) => void;
  /** Open a builtin's reference entry in the Guide pane from `;` completion. */
  onGuide?: OpenGuide;
  /** Imperative console handle for workspace actions. */
  ref?: ReactRef<ConsoleHandle>;
}

/** State for an open message action menu on a letters card. */
interface OpenLetter {
  line: number;
  index: number;
  anchor: HTMLElement;
  letter: Letter;
  other: NamePart | null;
}

/** State for the inline private-message composer; incrementing `focus` re-focuses the textarea. */
interface Writing {
  to: NamePart;
  text: string;
  focus: number;
}

export function Console(props: Props) {
  const { lines, onSend, onOpenSource, onReconnect, onUseHere, inputRef, player, prompt = null } = props;
  const { evaluates = false, here = null, exitsRow = true, gate = null, onAcceptTerms, onGateCheck } = props;
  const location = here?.location ?? null;
  const { playing = false, widthGrip, onBuiltins, onGuide, programmer = false, ref } = props;
  const output = useRef<HTMLDivElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const open = useContext(OpenObject);
  const [named, setNamed] = useState<OpenName | OpenLetter | null>(null); // Active name or message context menu.
  const [writing, setWriting] = useState<Writing | null>(null); // Active inline message composer state.
  const writingNow = useRef<Writing | null>(null);
  const box = useRef<HTMLTextAreaElement | null>(null); // Composer textarea ref while open.
  const moving = useRef<{ text: string; line: string } | null>(null); // Over-length message waiting for composer open.
  const [confirm, dialog] = useConfirm();
  const pressedWithMenu = useRef(false); // Whether the active pointer press dismissed an open menu.
  const described = useId(); // ID prefix for hidden screen-reader labels (part kinds and player statuses).
  const stick = useRef(true); // Auto-scroll to bottom only while the user has not scrolled up.
  const [more, setMore] = useState(false); // True when transcript content extends below the visible viewport.
  const [scrollbar, setScrollbar] = useState(0); // Scrollbar width in px so the fade overlay excludes the track.
  const commandLine = useRef<CommandLineHandle>(null);
  const gateHint = useId();
  const [refused, setRefused] = useState(false); // True after a command was blocked by the terms gate.
  const held = useRef<string | null>(null); // Blocked input line queued to resend once the terms gate lifts.
  const [heldAt, setHeldAt] = useState(0); // Counter incremented when queueing a held line.
  const gated = gate !== null;
  useLayoutEffect(() => {
    writingNow.current = writing;
  });

  // Resend a held line once the terms gate lifts.
  useEffect(() => {
    const line = held.current;
    if (line === null || gated) return;
    held.current = null;
    commandLine.current?.resend(line);
  }, [heldAt, gated]);

  // Fetch available commands, builtins, and in-reach targets whenever the player's location changes.
  const { list, refresh, askSoon } = useCommandList(location);
  useEffect(() => {
    if (list) onBuiltins?.(list.builtins);
  }, [list, onBuiltins]);
  // Suppress command suggestions during prompts; limit to ungated commands while gated.
  const offered = useMemo(() => {
    const all = list?.commands ?? NONE_OFFERED;
    if (prompt) return NONE_OFFERED;
    return gated ? all.filter((c) => ungated(splitWords(c.pattern).word)) : all;
  }, [list, prompt, gated]);
  const inReach = prompt || gated ? NONE_IN_REACH : (list?.things ?? NONE_IN_REACH);
  const online = prompt || gated ? NONE_IN_REACH : (list?.players ?? NONE_IN_REACH);
  // Command-set object IDs installed on the player (treated like the player's own verbs in prompts).
  const sets = useMemo(
    () => [...new Set((list?.commands ?? NONE_OFFERED).filter((c) => c.scope === "set").map((c) => c.object.id))],
    [list],
  );

  /** Update scroll-fade visibility and scrollbar width from the current output scroll state. */
  const measure = useCallback(() => {
    const out = output.current;
    if (!out) return;
    setMore(out.scrollHeight - out.scrollTop - out.clientHeight > 1);
    setScrollbar(Math.max(0, out.offsetWidth - out.clientWidth));
  }, []);

  useLayoutEffect(() => {
    const out = output.current;
    if (out && stick.current) out.scrollTop = out.scrollHeight;
    measure();
  }, [lines, measure]);

  // Keep the transcript pinned to the bottom when the viewport shrinks (e.g. prompt, exits bar, or soft keyboard).
  useLayoutEffect(() => {
    const out = output.current;
    if (!out || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (stick.current) out.scrollTop = out.scrollHeight;
      measure();
    });
    observer.observe(out);
    return () => observer.disconnect();
  }, [measure]);

  function onScroll() {
    const out = output.current;
    if (out) stick.current = out.scrollHeight - out.scrollTop - out.clientHeight < 8;
    measure();
  }

  /**
   * Submit a command line and re-enable auto-scroll. While gated, blocked commands are held
   * and the server is re-checked so the line auto-sends if the gate has already lifted.
   */
  function send(line: string, shown: string): boolean {
    if (gated && !ungated(line)) {
      setRefused(true);
      onGateCheck?.().then(
        (stands) => {
          if (stands) return;
          held.current = shown;
          setHeldAt((n) => n + 1);
          setRefused(false);
        },
        () => {}, // Keep the line held on check failure.
      );
      return false;
    }
    const sent = onSend(line, shown);
    if (sent) {
      stick.current = true;
      setRefused(false);
      askSoon(); // Refresh in-reach targets after the command runs.
    }
    return sent;
  }

  /** Scroll the transcript by ~90% of its visible height (-1 up, 1 down). */
  function page(step: -1 | 1) {
    const out = output.current;
    if (out) out.scrollBy({ top: step * 0.9 * out.clientHeight });
  }

  // Clicking non-interactive transcript space without a text selection returns focus to the command line.
  // If the press merely dismissed an open menu, use cause "menu" so touch devices do not open the keyboard.
  function onPointerDownCapture() {
    pressedWithMenu.current = named !== null;
  }
  function onMouseUp(e: MouseEvent) {
    const closedMenu = pressedWithMenu.current;
    pressedWithMenu.current = false;
    const controls = "button, a, input, select, textarea, .cm-editor, [role=separator], [data-part], [data-name-menu]";
    if ((e.target as HTMLElement).closest(controls)) return;
    if (!String(window.getSelection() ?? "")) focusCommandLine(inputRef.current, closedMenu ? "menu" : "transcript");
  }

  const live = liveCard(lines, here); // Line ID of the live room card for the current location.
  const asking = openQuestion(lines); // Line ID of an active parser disambiguation question.

  /** Submit a disambiguation choice as a command; keep input focus after mouse clicks but not touch taps. */
  function choose(choice: Choice, choices: readonly Choice[], e: MouseEvent<HTMLElement>) {
    const tapped = wasTap(e);
    blurAfterTap(e);
    const all = list?.things ?? NONE_IN_REACH;
    commandLine.current?.run(choiceAnswer(choice, choices, list?.commands ?? NONE_OFFERED, all), { focus: !tapped });
  }

  // -- Interactive object names and context menus (see Parts.tsx) --

  /** Build `aria-describedby` IDs announcing an object's kind and (for players) status. */
  const describedBy = useCallback(
    (part: NamePart, status: PlayerStatus | undefined) =>
      [`${described}-${part.kind}`, ...(status ? [`${described}-${status}`] : [])].join(" "),
    [described],
  );

  /** Close the active name/message menu, optionally restoring focus to its trigger element. */
  const closeName = useCallback(
    (refocus: boolean) => {
      if (refocus) named?.anchor.focus({ preventScroll: true });
      setNamed(null);
    },
    [named],
  );

  /**
   * Build context-menu items for an object name: Look, Examine, in-reach commands, plus Send a message/Gag
   * for other players and Open in Objects for programmers. While a prompt or terms gate is active,
   * command-sending items are withheld with an explanatory note. In Play view, `@` commands, Examine,
   * Gag, and Open in Objects are grouped under `more`.
   */
  function menuOf(part: NamePart): NameMenuParts {
    const all: { item: NameMenuItem; meta: boolean }[] = [];
    const note = prompt ? MENU_ANSWER_FIRST : gated ? MENU_ACCEPT_FIRST : undefined;
    const other = part.kind === "player" && player !== undefined && part.id !== player;
    const message = other
      ? {
          item: { key: "message", label: SEND_MESSAGE, does: { message: { id: part.id, name: part.name } } },
          meta: false,
        }
      : null;
    if (note && message) all.push(message);
    if (!note) {
      const words = nameInLine(part);
      const look = objectLine("look", part.id, words);
      all.push({ item: { key: "look", label: "Look", does: { send: look } }, meta: false });
      if (message) all.push(message);
      const examine = objectLine("@examine", part.id, words);
      all.push({ item: { key: "examine", label: "Examine", does: { send: examine } }, meta: true });
      if (other) {
        const gag = objectLine("@gag", part.id, words);
        all.push({ item: { key: "gag", label: GAG, does: { send: gag } }, meta: true });
      }
      for (const { shown, line, caret } of thingCommands(offered, part.id, words)) {
        const does = caret === null ? { send: line } : { fill: line, caret };
        all.push({ item: { key: `command ${line.text}`, label: shown, code: true, does }, meta: line.text[0] === "@" });
      }
    }
    if (programmer && open) {
      all.push({ item: { key: "open", label: "Open in Objects", does: { open: part.id } }, meta: true });
    }
    const items = all.filter((a) => !playing || !a.meta).map((a) => a.item);
    const more = all.filter((a) => playing && a.meta).map((a) => a.item);
    return { items, more, note, whose: whoseLabel(part.owner, player) };
  }

  /**
   * Build context-menu items for a private message: Reply and Report (incoming messages only) plus Delete.
   * Command-sending actions are withheld while a prompt or terms gate is active.
   */
  function letterMenu({ letter, other }: OpenLetter): NameMenuParts {
    const theirs = letter.from === "them";
    const items: NameMenuItem[] = [];
    if (theirs && other?.kind === "player") {
      items.push({ key: "reply", label: REPLY, does: { message: { id: other.id, name: other.name } } });
    }
    const note = prompt ? MENU_ANSWER_FIRST : gated ? MENU_ACCEPT_FIRST : undefined;
    if (note) return { items, more: [], note };
    const n = letter.number;
    items.push({ key: "delete", label: DELETE, does: { act: (e) => void deleteLetter(n, other, e) } });
    if (theirs) {
      const report = `@report message ${n} `;
      items.push({ key: "report", label: REPORT, does: { fill: plainLine(report), caret: report.length } });
    }
    return { items, more: [] };
  }

  /** Confirm and send `@delete message <n>`. */
  async function deleteLetter(n: number, other: NamePart | null, e: MouseEvent<HTMLElement>) {
    const tapped = wasTap(e);
    const keeps = other ? `${other.name} keeps theirs.` : "The other player keeps theirs.";
    const yes = await confirm({
      title: `Delete message ${n}?`,
      text: `It leaves your inbox. ${keeps}`,
      action: DELETE,
    });
    if (yes) commandLine.current?.run(plainLine(`@delete message ${n}`), { focus: !tapped, cause: "menu" });
  }

  // -- Inline private-message composer --

  /**
   * Open the message composer for `to`, optionally appending `text`.
   * Prompts before discarding a non-empty draft addressed to a different recipient.
   */
  async function write(to: NamePart, text = "") {
    const was = writingNow.current;
    if (was && was.to.id !== to.id && was.text.trim()) {
      const yes = await confirm({
        title: "Discard this message?",
        text: `Your message to ${was.to.name} is not sent. Its words are gone.`,
        action: "Discard",
      });
      if (!yes) {
        setWriting((now) => now && { ...now, focus: now.focus + 1 });
        return;
      }
    }
    setWriting((now) => {
      const focus = (now?.focus ?? 0) + 1;
      if (now && now.to.id === to.id)
        return { ...now, text: text ? `${now.text}${now.text ? "\n" : ""}${text}` : now.text, focus };
      return { to, text, focus };
    });
  }

  /** Close the composer synchronously and return focus to the command line using `cause`. */
  function closeWriting(cause: "key" | "control") {
    flushSync(() => setWriting(null));
    focusCommandLine(inputRef.current, cause);
  }

  /** Cancel the composer, confirming first if the draft has non-empty text. */
  async function cancelWriting(cause: "key" | "control") {
    const now = writingNow.current;
    if (!now) return;
    if (now.text.trim()) {
      const yes = await confirm({
        title: "Discard this message?",
        text: `Your message to ${now.to.name} is not sent. Its words are gone.`,
        action: "Discard",
      });
      if (!yes) return;
    }
    closeWriting(cause);
  }

  /**
   * Move an over-length command-line message into the composer: send `@send`/`@reply` to resolve the
   * recipient, then transfer `text` once the server's `compose` event arrives if `line` is still in the input.
   */
  function move(command: string, text: string, line: string) {
    moving.current = { text, line };
    if (!send(command, command)) moving.current = null;
  }

  useImperativeHandle(ref, () => ({
    run(line: string | NamedLine, cause: FocusCause = "control") {
      commandLine.current?.run(line, { cause });
    },
    compose(to: NamePart) {
      const moved = moving.current;
      moving.current = null;
      if (moved && commandLine.current?.take(moved.line)) void write(to, moved.text);
      else void write(to);
    },
    focus(cause: FocusCause) {
      if (writingNow.current) {
        if (mayFocus(cause)) box.current?.focus({ preventScroll: true });
      } else focusCommandLine(inputRef.current, cause);
    },
    menuOf,
    choose: chooseFromMenu,
  }));

  /** Execute a chosen menu item: send a command, prefill the input, open the composer, run an action, or inspect. */
  function chooseFromMenu({ does }: NameMenuItem, e: MouseEvent<HTMLElement>) {
    setNamed(null);
    if ("send" in does) commandLine.current?.run(does.send, { focus: !wasTap(e), cause: "menu" });
    else if ("fill" in does) commandLine.current?.fill(does.fill, does.caret);
    else if ("message" in does) void write({ ...does.message, kind: "player" });
    else if ("act" in does) does.act(e);
    else open?.(does.open);
  }

  /** Run a command triggered from a transcript card, suppressing input focus on touch taps. */
  function runFromCard(line: NamedLine, e: MouseEvent<HTMLElement>) {
    setNamed(null);
    commandLine.current?.run(line, { focus: !wasTap(e), cause: "menu" });
  }

  /** Toggle the context menu for message `index` in line `id`. */
  const openLetter = (id: number, other: NamePart | null) => (index: number, letter: Letter, anchor: HTMLElement) =>
    setNamed((was) =>
      was?.anchor === anchor ? null : { line: id, index, anchor, letter, other: letter.other ?? other },
    );

  /** Toggle the context menu for an object name in line `id`. */
  const openName = (id: number) => (index: number, part: NamePart, anchor: HTMLElement) =>
    setNamed((was) => (was?.anchor === anchor ? null : { line: id, index, part, anchor }));

  /** Render interactive structured text parts for a transcript line. */
  function drawParts(line: { id: number; parts: Part[] }) {
    return (
      <Parts
        parts={line.parts}
        opened={named?.line === line.id ? named.index : undefined}
        onOpen={openName(line.id)}
        describedBy={describedBy}
      />
    );
  }

  /**
   * Render a core 26+ structured room card with interactive heading/body parts, live presence status
   * updates when the card is the player's current room, and a trailing `data-via` reservation.
   */
  function drawCard(line: CardLine) {
    const newer = line.id === live && here && here.at > line.id ? here.location.players : undefined;
    const statusOf = (part: NamePart) => newer?.find((p) => p.id === part.id)?.status ?? part.status;
    const end = viaRoom(line.via);
    const more = line.parts.some((p) => typeof p === "string" && p.includes("\n"));
    return (
      <CardParts
        parts={line.parts}
        opened={named?.line === line.id ? named.index : undefined}
        onOpen={openName(line.id)}
        statusOf={statusOf}
        describedBy={describedBy}
        heading={(children) => (
          <h2 className={styles.roomName} {...(more ? {} : end)}>
            {children}
          </h2>
        )}
        body={(children) => (
          <p className={styles.roomText} {...end}>
            {children}
          </p>
        )}
      />
    );
  }

  // Resolve menu items only while the anchor's transcript line is still mounted.
  const menu =
    named && lines.some((l) => l.id === named.line)
      ? "letter" in named
        ? letterMenu(named)
        : menuOf(named.part)
      : null;

  /** Copy selections spanning interactive object names as plain text so badges and status dots are omitted. */
  function onCopy(e: ReactClipboardEvent<HTMLDivElement>) {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !e.clipboardData) return;
    const ranges = Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i));
    const names = Array.from(e.currentTarget.querySelectorAll("[data-part]"));
    if (!names.some((name) => ranges.some((range) => range.intersectsNode(name)))) return;
    e.clipboardData.setData("text/plain", selection.toString());
    e.preventDefault();
  }

  return (
    <div
      className={styles.console}
      data-playing={playing || undefined}
      onPointerDownCapture={onPointerDownCapture}
      onMouseUp={onMouseUp}
    >
      {/* Wrapper for the transcript scroll container and bottom scroll-fade overlay. */}
      <div
        ref={transcript}
        className={styles.transcript}
        data-fade={playing || undefined}
        data-more={more || undefined}
        style={scrollbar > 0 ? ({ "--scrollbar": `${scrollbar}px` } as CSSProperties) : undefined}
      >
        <div
          ref={output}
          className={styles.output}
          role="log"
          aria-live="polite"
          aria-label="The world"
          onScroll={onScroll}
          onCopy={onCopy}
        >
          {lines.map((line) => {
            if (line.kind === "card") {
              // Structured room card from a `look` text event.
              const name = partText(line.parts[0]);
              return (
                <section
                  key={line.id}
                  className={styles.room}
                  aria-label={line.via ? `${name}, ${viaLabel(line.via, true)}` : name}
                  data-live={line.id === live}
                >
                  {line.via && <ViaTag via={line.via} />}
                  {drawCard(line)}
                </section>
              );
            }
            if (line.kind === "room") {
              // Merge player status updates that arrived after this legacy room card.
              const newer = line.id === live && here && here.at > line.id ? here.location.players : undefined;
              return (
                <RoomCard
                  key={line.id}
                  room={line.room}
                  via={line.via}
                  player={player}
                  here={line.id === live}
                  newer={newer}
                />
              );
            }
            if (line.kind === "examine") return <ExamineCard key={line.id} thing={line.examine} />;
            if (line.kind === "inbox" || line.kind === "letters") {
              const menuOpen = named?.line === line.id ? named : null;
              const shared = {
                openedName: menuOpen && !("letter" in menuOpen) ? menuOpen.index : undefined,
                onOpenName: openName(line.id),
                onRun: runFromCard,
                describedBy,
              };
              if (line.kind === "inbox") return <InboxCardView key={line.id} card={line.card} {...shared} />;
              return (
                <LettersCardView
                  key={line.id}
                  card={line.card}
                  {...shared}
                  openedLetter={menuOpen && "letter" in menuOpen ? menuOpen.index : undefined}
                  onOpenLetter={openLetter(line.id, line.card.with)}
                />
              );
            }
            if (line.kind === "motd") {
              return (
                <section key={line.id} className={styles.motd} aria-label="Message of the day">
                  {renderMarkdown(line.text)}
                </section>
              );
            }
            if (line.kind === "answer") {
              return (
                <p key={line.id} className={styles.answer}>
                  <span className={styles.asked}>{line.question}</span>{" "}
                  <span className={styles.echo}>› {line.text}</span>
                </p>
              );
            }
            if (line.kind === "eval") {
              // Syntax-highlight the Python expression following `;`.
              const at = line.text.indexOf(";") + 1;
              return (
                <p key={line.id} className={`${styles.echo} ${styles.evalLine}`}>
                  ›{" "}
                  <code>
                    {line.text.slice(0, at)}
                    <Python code={line.text.slice(at)} />
                  </code>
                </p>
              );
            }
            if (line.kind === "result") {
              return (
                <pre key={line.id} className={styles.result}>
                  <code>
                    {RESULT}
                    <Python code={line.text.slice(RESULT.length)} />
                  </code>
                </pre>
              );
            }
            if (line.kind === "error") {
              const choices = line.id === asking ? line.choices : undefined;
              return (
                <div key={line.id} className={styles.error}>
                  <pre {...viaRoom(line.via)}>
                    {line.via && <ViaTag via={line.via} />}
                    {line.parts ? drawParts({ id: line.id, parts: line.parts }) : line.text}
                  </pre>
                  {choices && <Choices choices={choices} onChoose={(c, e) => choose(c, choices, e)} />}
                  {line.source && (
                    <button
                      type="button"
                      className={`link ${styles.source}`}
                      onClick={() => onOpenSource(line.source!)}
                    >
                      {sourceLabel(line.source)}
                    </button>
                  )}
                </div>
              );
            }
            // World text and system notices render as distinct blocks; echoes and markers do not.
            const block = line.kind === "text" || line.kind === "system";
            return (
              <p
                key={line.id}
                className={block ? `${styles.block} ${styles[line.kind]}` : styles[line.kind]}
                {...viaRoom(line.kind === "text" ? line.via : undefined)}
              >
                {line.kind === "text" && line.via && <ViaTag via={line.via} />}
                {line.kind === "text" && line.parts ? drawParts({ id: line.id, parts: line.parts }) : line.text}
                {line.offer === "reconnect" && onReconnect && (
                  <>
                    {" "}
                    <button type="button" className={`link ${styles.reconnect}`} onClick={onReconnect}>
                      Reconnect
                    </button>
                  </>
                )}
                {line.offer === "useHere" && onUseHere && (
                  <>
                    {" "}
                    <button type="button" className={`link ${styles.reconnect}`} onClick={onUseHere}>
                      Use here
                    </button>
                  </>
                )}
              </p>
            );
          })}
        </div>
        {/* Context menu rendered outside `role="log"` so opening it is not announced as new output. */}
        {named && menu && (
          <NameMenu
            key={`${named.line} ${"letter" in named ? "letter" : "name"} ${named.index}`}
            anchor={named.anchor}
            head={
              "letter" in named ? messageHead(named.letter.number) : <NameHead part={named.part} whose={menu.whose} />
            }
            items={menu.items}
            more={menu.more}
            note={menu.note}
            container={transcript}
            scroller={output}
            onChoose={chooseFromMenu}
            onClose={closeName}
          />
        )}
      </div>
      {/* Fixed footer dock: top divider shown in Build view, omitted in Play view. */}
      <div className={styles.dock} data-rule={!playing || undefined}>
        {prompt && (
          <PromptBlock
            prompt={prompt}
            player={player}
            sets={sets}
            onChoose={(c, e) => choose(c, prompt.choices ?? [], e)}
          />
        )}
        {gate !== null && (
          <TermsGate
            text={gate}
            hintId={gateHint}
            refused={refused}
            onAccept={async () => {
              await onAcceptTerms?.();
              setRefused(false); // Reset refused state so any future gate starts with the default hint.
            }}
          />
        )}
        {writing && (
          <WritingBox
            to={writing.to}
            text={writing.text}
            focus={writing.focus}
            fieldRef={(el) => {
              box.current = el;
            }}
            onText={(text) => setWriting((now) => now && { ...now, text })}
            onSent={closeWriting}
            onCancel={(cause) => void cancelWriting(cause)}
          />
        )}
        {exitsRow && !gated && !writing && location && location.exits.length > 0 && (
          <nav className={styles.exitsRow} aria-label="Exits">
            {exitOrder(location.exits).map((exit, i) => (
              <button
                key={`${exit.direction}-${i}`}
                type="button"
                className={styles.exit}
                title={`Go ${exit.direction}`}
                onClick={(e) => {
                  const tapped = wasTap(e);
                  blurAfterTap(e);
                  commandLine.current?.run(exit.direction, { focus: !tapped });
                }}
              >
                {exit.direction}
              </button>
            ))}
          </nav>
        )}
        {/* Keep CommandLine mounted while hidden so its draft text and history survive message composition. */}
        <CommandLine
          ref={commandLine}
          hidden={writing !== null}
          onSend={send}
          onMove={move}
          inputRef={inputRef}
          placeholder={gated ? GATE_PLACEHOLDER : prompt ? ANSWER_PLACEHOLDER : undefined}
          evaluates={evaluates && !prompt && !gated}
          builtins={list?.builtins ?? NONE}
          onGuide={onGuide}
          commands={offered}
          things={inReach}
          possessives={list?.possessives}
          players={online}
          player={player}
          onPopupOpen={refresh}
          onPage={page}
          describedBy={gated ? gateHint : undefined}
          after={widthGrip}
        />
      </div>
      {dialog}
      {/* Hidden screen-reader labels referenced via `aria-describedby` on interactive object names. */}
      <div hidden>
        {[...PART_KINDS, ...PLAYER_STATUSES].map((word) => (
          <span key={word} id={`${described}-${word}`}>
            {word}
          </span>
        ))}
      </div>
    </div>
  );
}
