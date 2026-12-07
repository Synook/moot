// Main in-world workspace: header bar, Play/Build layout, WebSocket lifecycle, and multi-tab editor.

import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { flushSync } from "react-dom";
import {
  clampWidth,
  columnCount,
  CONSOLE_MIN,
  DEFAULT_LAYOUT,
  DEFAULT_WIDTHS,
  forgetLayout,
  gridColumns,
  isLeftTab,
  loadLayout,
  pairedColumns,
  playColumn,
  resizable,
  saveLayout,
  WIDTH_LIMITS,
  type Column,
  type Layout,
  type PaneId,
  type PlayWidth,
  type SideColumn,
  type SideTab,
} from "../../layout";
import {
  administers,
  api,
  ApiError,
  IN_GUIDE_TAB,
  programs,
  WorldSocket,
  type Builtin,
  type Me,
  type ObjectInfo,
  type ObjectsFate,
  type ObjId,
  type Part,
  type Prompt,
  type SourceLink,
  type Status,
  type Via,
  type Where,
  type WorldEvent,
} from "../../moot";
import { prefetchBuildPanes, useBuildPanes } from "../../buildChunk";
import type { Arrival } from "../../signin";
import { AccountMenu } from "../auth/AccountMenu";
import { focusCommandLine, isEval, mayFocus } from "../console/CommandLine";
import {
  awayLabel,
  Console,
  continuesBlock,
  MENU_ACCEPT_FIRST,
  MENU_ANSWER_FIRST,
  RESULT,
  type ConsoleHandle,
  type Here,
  type Line,
  type Offer,
  type TextKind,
} from "../console/Console";
import { Icon } from "../common/icons";
import { withTimeLimit } from "../common/useRetry";
import { textLabel } from "../editor/TextEditor";
import {
  EditorEmpty,
  verbLabel,
  type EditorState,
  type SavedVerb,
  type VerbEditorHandle,
} from "../editor/VerbEditor";
import { OpenObject } from "../objects/ObjChip";
import type { ObjectBrowserHandle, TextRequest, VerbRequest } from "../objects/ObjectBrowser";
import { NameMenus, type NameMenusValue } from "../objects/Parts";
import { LayoutMenu, PlayGrip, Resizer } from "./LayoutMenu";
import styles from "./Workspace.module.css";
import { Count, EditorTabPanel, EditorTabs, PaneLoading, PaneTabs, TermsChanged } from "./WorkspacePanes";
import {
  ACCOUNT_DELETED,
  BUILD_HINT,
  COLUMN_TAB,
  GUIDE,
  isCloseTabKey,
  isModeKey,
  LEFT,
  LOGGED_OUT,
  MAX_LINES,
  messagesLabel,
  messagesLine,
  modeChosen,
  newMessagesLabel,
  NOT_SENT,
  opened,
  PANE_NAME,
  PROMPT_ENDED,
  quotaLabel,
  RIGHT,
  RIGHT_PANE,
  SAID_FOR,
  sameBuiltins,
  shortStatus,
  storedEditors,
  storedMode,
  storeEditors,
  storeMode,
  tabStep,
  takesKeys,
  useWidthColumns,
  type Editors,
  type EditorTab,
  type Mode,
  type ObjectsTab,
  type Opening,
  type Tab,
} from "./workspaceHelpers";

export {
  ACCOUNT_DELETED,
  BUILD_HINT,
  EDITOR_KEY,
  GUIDE,
  LOGGED_OUT,
  messagesLabel,
  messagesLine,
  MODE_KEY,
  newMessagesLabel,
  NOT_SENT,
  PROMPT_ENDED,
  quotaLabel,
  reportsLabel,
  SAID_FOR,
  shortStatus,
  type Mode,
  type Tab,
} from "./workspaceHelpers";

/** Lazy-loaded Admin pane, fetched only when a wizard or admin opens it. */
const AdminPane = lazy(() => import("../admin/AdminPane").then((m) => ({ default: m.AdminPane })));


interface Props {
  me: Me;
  /** Called when the session ends, passing a message for the login form. */
  onLoggedOut: (message: string) => void;
  /** Called when the player leaves via `@quit` while still signed in; falls back to `onLoggedOut` if omitted. */
  onLeft?: () => void;
  /** Called if logout fails or times out so the UI reflects that the player is still signed in. */
  onStillLoggedIn: (failure: unknown) => void;
  /** Provider callback metadata from sign-in, displayed in the account menu. */
  arrival?: Arrival | null;
}


export function Workspace({ me: signedIn, onLoggedOut, onLeft, onStillLoggedIn, arrival = null }: Props) {
  const [me, setMe] = useState<Me>(signedIn);
  const [lines, setLines] = useState<Line[]>([]);
  const [status, setStatus] = useState<Status>({ state: "connecting", text: "Connecting…" });
  const [mode, setMode] = useState<Mode>(storedMode);
  const [layout, setLayout] = useState<Layout>(loadLayout);
  const [tab, setTab] = useState<Tab>("console");
  // Active tab per side column, initialized from the saved layout when it matches that column.
  const [objectsTab, setObjectsTab] = useState<ObjectsTab>(() =>
    layout.side !== null && isLeftTab(layout.side) ? layout.side : "objects",
  );
  // Panes mount lazily on first display and stay mounted to preserve browser, form, and guide state.
  const [objectsMade, setObjectsMade] = useState(false);
  const [guideMade, setGuideMade] = useState(false);
  const [tasksMade, setTasksMade] = useState(false);
  const [browseStart, setBrowseStart] = useState<ObjId | null>(null); // Initial object for the browser before mount.
  const [editorTab, setEditorTab] = useState<EditorTab>(() =>
    layout.side !== null && !isLeftTab(layout.side) ? layout.side : "verb",
  );
  const [maximized, setMaximized] = useState(false); // Temporarily expands editor across the workspace (not persisted).
  const [admin, setAdmin] = useState<boolean | null>(null); // Whether server supports admin routes (null until probed).
  // Open editor tabs (restored from localStorage) and per-tab dirty/label state.
  const [editors, setEditors] = useState<Editors>(storedEditors);
  const [tabStates, setTabStates] = useState<ReadonlyMap<number, EditorState>>(new Map());
  const [editorMade, setEditorMade] = useState(false); // Mount tab editors once the editor pane is first displayed.
  const [refresh, setRefresh] = useState(0);
  // Reason the socket stays stopped until the player reconnects or takes over from another window.
  const [stopped, setStopped] = useState<"booted" | "elsewhere" | null>(null);
  const [here, setHere] = useState<Here | null>(null); // Latest location from the server.
  // Builtin definitions reported by the console for verb autocomplete.
  const [builtins, setBuiltins] = useState<readonly Builtin[]>([]);
  const gotBuiltins = useCallback(
    (listed: readonly Builtin[]) => setBuiltins((was) => (sameBuiltins(was, listed) ? was : listed)),
    [],
  );
  // Requested Guide page from autocomplete; `n` increments so repeated clicks re-trigger navigation.
  const [guideAsked, setGuideAsked] = useState<{ address: string; n: number } | null>(null);
  // Last object modified by a player task; `seq` increments so repeated changes trigger a refresh.
  const [changed, setChanged] = useState<{ id: ObjId; seq: number } | null>(null);
  const [reportsSeq, setReportsSeq] = useState(0); // Incremented on server `reports` events to refresh the Admin pane.
  // Pending server prompts keyed by task ID in arrival order; the newest is active.
  const [prompts, setPrompts] = useState<ReadonlyMap<string, Prompt>>(new Map());
  // Server message blocking commands until updated terms are accepted.
  const [gate, setGate] = useState<string | null>(null);
  // Unread message count from `inbox` events and transient live-region announcement text.
  const [unread, setUnread] = useState(0);
  const [newSaid, setNewSaid] = useState<{ text: string; seq: number } | null>(null);
  const gateShown = useRef(false); // Tracks whether the terms gate message has been logged to the transcript.
  const byWidth = useWidthColumns();
  const narrow = byWidth === 1; // Single-column narrow viewport.

  const socket = useRef<WorldSocket | null>(null);
  const consoleInput = useRef<HTMLElement | null>(null); // Command line input or code editor focusable element.
  const consoleHandle = useRef<ConsoleHandle | null>(null);
  const handles = useRef(new Map<number, VerbEditorHandle>()); // Mounted editor handles keyed by tab key.
  const latestEditors = useRef(editors);
  const latestStates = useRef(tabStates);
  const browser = useRef<ObjectBrowserHandle | null>(null);
  const panesBox = useRef<HTMLDivElement | null>(null);
  const columnBox = useRef<Record<SideColumn, HTMLElement | null>>({ left: null, right: null });
  const consoleBox = useRef<HTMLElement | null>(null);
  const nextLine = useRef(0);
  const loggedOut = useRef(onLoggedOut);
  const left = useRef(onLeft);
  const leaving = useRef(false); // Suppresses unexpected-logout handling during account deletion.
  const loggingOut = useRef(false); // Prevents duplicate logout requests while one is in flight.
  const latestLayout = useRef(layout);
  // Ref mirrors read by stable keyboard and socket listeners.
  const maxedNow = useRef(false);
  const pairedNow = useRef(false);
  const modeNow = useRef(mode);
  const roomShown = useRef(false); // Whether the first room event has arrived (used to show BUILD_HINT once).
  const connected = useRef(false); // Tracks connected state to detect fresh reconnects.
  const greeting = useRef(false); // True during initial connection greeting events before live traffic.
  const unreadNow = useRef(0);
  useLayoutEffect(() => {
    loggedOut.current = onLoggedOut;
    left.current = onLeft;
    latestLayout.current = layout;
    latestEditors.current = editors;
    latestStates.current = tabStates;
    modeNow.current = mode;
  });

  /** Announce the unread message count to screen readers via the polite live region. */
  const sayNew = useCallback(
    (n: number) => setNewSaid((was) => ({ text: newMessagesLabel(n), seq: (was?.seq ?? 0) + 1 })),
    [],
  );

  /** Update the unread message count and announce increases when `told` is true (skipped during the initial greeting). */
  const heardUnread = useCallback(
    (n: number, told: boolean) => {
      const was = unreadNow.current;
      unreadNow.current = n;
      setUnread(n);
      if (told && n > was) sayNew(n);
    },
    [sayNew],
  );

  // Clear the live-region announcement after `SAID_FOR` so screen reader users do not encounter stale counts later.
  useEffect(() => {
    if (!newSaid) return;
    const timer = setTimeout(() => setNewSaid(null), SAID_FOR);
    return () => clearTimeout(timer);
  }, [newSaid]);

  // Append a line, merging consecutive lines from the same run when `continuesBlock` allows.
  const push = useCallback((line: Line) => {
    setLines((all) => {
      const joined = continuesBlock(all.at(-1), line);
      if (joined) return [...all.slice(0, -1), joined];
      return all.length >= MAX_LINES ? [...all.slice(all.length - MAX_LINES + 1), line] : [...all, line];
    });
  }, []);

  const append = useCallback(
    (kind: TextKind, text: string, source?: SourceLink, run?: number, via?: Via, parts?: Part[]) =>
      push({
        id: nextLine.current++,
        kind,
        text,
        ...(source ? { source } : {}),
        ...(run === undefined ? {} : { run }),
        ...(via ? { via } : {}),
        ...(parts ? { parts } : {}),
      }),
    [push],
  );

  const onEvent = useCallback(
    (event: WorldEvent) => {
      // Initial greeting comprises system/motd/resumed/inbox events; anything else marks live world traffic.
      if (!["system", "motd", "resumed", "inbox"].includes(event.type)) greeting.current = false;
      if (event.type === "location") {
        // Track current room and transcript offset so exit rows and room cards stay aligned.
        const { location } = event;
        const at = nextLine.current;
        setHere((was) => ({ location, at, since: was && was.location.id === location.id ? was.since : at }));
      } else if (event.type === "inbox-card") {
        push({ id: nextLine.current++, kind: "inbox", text: event.text, card: event.card });
      } else if (event.type === "letters") {
        push({ id: nextLine.current++, kind: "letters", text: event.text, card: event.card });
      } else if (event.type === "compose") {
        // `@send <player>` or `@reply` with no body opens the inline composer without adding a line.
        consoleHandle.current?.compose(event.to);
      } else if (event.type === "card" || event.type === "room") {
        // Room card from either a structured `card` event or a legacy core-25 `room` event.
        const via = event.via ? { via: event.via } : {};
        const id = nextLine.current++;
        if (event.type === "card") {
          const { room, text, parts } = event;
          push({ id, kind: "card", room, text, parts, ...via });
        } else push({ id, kind: "room", room: event.room, ...via });
        // Show the Build mode hint after the first room for players who have never switched modes.
        if (!roomShown.current && modeNow.current === "play" && !modeChosen()) append("system", BUILD_HINT);
        roomShown.current = true;
      }
      else if (event.type === "examine") push({ id: nextLine.current++, kind: "examine", examine: event.examine });
      else if (event.type === "motd") push({ id: nextLine.current++, kind: "motd", text: event.text });
      // Resumed within grace period: insert an away marker if the socket reconnected after a drop.
      else if (event.type === "resumed") {
        if (event.away !== undefined) append("marker", awayLabel(event.away, event.dropped));
      }
      else if (event.type === "accept_terms") {
        // Log the terms gate once in the transcript, not on every rejected command.
        if (!gateShown.current) append("system", event.text);
        gateShown.current = true;
        setGate(event.text);
      } else if (event.type === "prompt") {
        // Updating an existing key preserves Map insertion order so re-sent prompts do not jump ahead of newer ones.
        const { prompt } = event;
        setPrompts((open) => new Map(open).set(prompt.task, prompt));
      } else if (event.type === "quota") {
        // Update header quota counts in place without fetching `/api/me`.
        const { quota } = event;
        setMe((was) => ({ ...was, quota }));
      } else if (event.type === "changed") {
        // Trigger an object browser refresh if the modified object is currently open.
        const { id } = event;
        setChanged((was) => ({ id, seq: (was?.seq ?? 0) + 1 }));
      } else if (event.type === "inbox") {
        // Update header unread badge; skip screen-reader announcement during greeting because the transcript already states it.
        heardUnread(event.unread, !greeting.current);
      } else if (event.type === "reports") {
        // Update open report count and trigger Admin pane reload without reconnecting.
        const { open } = event;
        setMe((was) => ({ ...was, open_reports: open }));
        setReportsSeq((n) => n + 1);
      } else if (event.type === "prompt_end") {
        setPrompts((open) => {
          if (!open.has(event.task)) return open;
          const left = new Map(open);
          left.delete(event.task);
          return left;
        });
        const said = PROMPT_ENDED[event.reason];
        if (said) append("system", said);
      } else {
        // Unassociated `=>` results come from `;` eval output; verb text with a run stays in its run block.
        if (event.type === "text" && event.run === undefined && event.text.startsWith(RESULT)) {
          append("result", event.text);
        } else if (event.type === "text") append("text", event.text, undefined, event.run, event.via, event.parts);
        else if (event.type === "error" && event.choices) {
          // Disambiguation prompt with selectable choice buttons.
          const { text, choices, via, parts } = event;
          const tags = { ...(via ? { via } : {}), ...(parts ? { parts } : {}) };
          push({ id: nextLine.current++, kind: "error", text, choices, ...tags });
        }
        // Errors carry source attribution but omit `run` so they are never merged into text blocks.
        else if (event.type === "error") {
          append("error", event.text, event.source, undefined, event.via, event.parts);
        }
        else append(event.type, event.text);
      }
    },
    [push, append, heardUnread],
  );

  /** Track socket status, resetting the greeting flag on new connections and clearing stale prompts. */
  const onStatus = useCallback((next: Status) => {
    setStatus(next);
    const opened = next.state === "connected" && !connected.current;
    connected.current = next.state === "connected";
    if (opened) greeting.current = true;
    if (next.state === "connected") setPrompts((open) => (open.size === 0 ? open : new Map()));
  }, []);
  const prompt = [...prompts.values()].at(-1) ?? null; // Active (most recent) prompt.
  const promptNow = useRef<Prompt | null>(null); // Refs read by the header Messages click handler.
  const gateNow = useRef<string | null>(null);
  useLayoutEffect(() => {
    promptNow.current = prompt;
    gateNow.current = gate;
  });

  /** Refresh player profile and quota from `/api/me`. */
  const refreshMe = useCallback(
    () =>
      api.me().then(
        (found) => setMe(found),
        () => {}, // Keep current header state on error; the socket detects expired sessions.
      ),
    [],
  );

  // Re-fetch `/api/me` on mount because sign-in data may have stale quota figures.
  useEffect(() => {
    void refreshMe();
  }, [refreshMe]);

  /** Accept updated terms, refresh player state, and clear the command gate. */
  const acceptTerms = useCallback(async () => {
    await api.acceptTerms();
    await refreshMe();
    gateShown.current = false;
    setGate(null);
  }, [refreshMe]);

  /** Re-check `/api/me` while gated to lift the gate if terms were accepted elsewhere or removed. */
  const gateStands = useCallback(async () => {
    const found = await api.me();
    setMe(found);
    if (found.consent?.terms_changed === true) return true;
    gateShown.current = false;
    setGate(null);
    return false;
  }, []);

  // Probe admin routes only when an admin/wizard enters Build mode; 404 disables the Admin tab.
  const wizard = me.wizard === true;
  const administering = administers(me);
  const building = mode === "build";
  const evaluates = programs(me); // Programmers evaluate `;` lines as code.
  // Prefetch the Build panes chunk during idle time for programmers or returning builders.
  useEffect(() => {
    if (evaluates || modeChosen()) return prefetchBuildPanes();
  }, [evaluates]);
  useEffect(() => {
    if (!administering || !building || admin !== null) return;
    let cancelled = false;
    api.adminSettings().then(
      () => !cancelled && setAdmin(true),
      (error) => !cancelled && setAdmin(!(error instanceof ApiError && error.status === 404)),
    );
    return () => {
      cancelled = true;
    };
  }, [administering, building, admin]);

  /** Keep the socket stopped after a kick or takeover, attaching a Reconnect or Use here action to the last matching system line. */
  const closedFor = useCallback((why: "booted" | "elsewhere", message: string) => {
    const offer: Offer = why === "booted" ? "reconnect" : "useHere";
    setLines((all) => {
      const lines = all.map((l) => ("offer" in l && l.offer ? { ...l, offer: undefined } : l));
      const at = lines.findLastIndex((l) => l.kind === "system" && l.text === message);
      if (at >= 0) return lines.map((l, i) => (i === at ? { ...l, offer } : l));
      return [...lines, { id: nextLine.current++, kind: "system", text: message, offer }];
    });
    setStopped(why);
  }, []);

  useEffect(() => {
    const ws = new WorldSocket({
      onEvent,
      onStatus,
      onLoggedOut: (message) => !leaving.current && loggedOut.current(message ?? LOGGED_OUT),
      onLeft: (message) => {
        if (leaving.current) return;
        if (left.current) left.current();
        else loggedOut.current(message ?? LOGGED_OUT);
      },
      onKicked: (message) => closedFor("booted", message),
      onReplaced: (message) => closedFor("elsewhere", message),
    });
    socket.current = ws;
    ws.start();
    return () => {
      ws.stop();
      if (socket.current === ws) socket.current = null;
    };
  }, [onEvent, onStatus, closedFor]);

  /** Reconnect after a kick or take over from another window, focusing the command line on non-touch devices. */
  const reconnect = useCallback(() => {
    setStopped(null);
    socket.current?.start();
    focusCommandLine(consoleInput.current, "control");
  }, []);
  const useHere = useCallback(() => {
    setStopped(null);
    socket.current?.takeOver();
    focusCommandLine(consoleInput.current, "control");
  }, []);

  /** Send `line` over the socket and echo `shown` (which preserves readable object names instead of numeric IDs) to the transcript. */
  const send = useCallback(
    (line: string, shown: string = line) => {
      if (!socket.current?.send(line)) {
        append("system", NOT_SENT[stopped ?? "connecting"]);
        return false;
      }
      if (prompt) {
        // Record the answer against the active prompt and remove it so subsequent input returns to commands.
        push({ id: nextLine.current++, kind: "answer", text: shown, question: prompt.text });
        setPrompts((open) => {
          const left = new Map(open);
          left.delete(prompt.task);
          return left;
        });
      } else if (evaluates && isEval(line)) append("eval", shown);
      else append("echo", `› ${shown}`);
      return true;
    },
    [append, push, stopped, prompt, evaluates],
  );

  // -- Layout ------------------------------------------------------------------

  const adminShown = administering && admin === true;
  /** Return true when a pane is enabled and available to the current user. */
  const shows = (pane: PaneId) => (pane !== "admin" || adminShown) && layout.shown[pane];
  const leftTabs = LEFT.filter((t) => shows(t));
  const rightTabs = RIGHT.filter((t) => shows(RIGHT_PANE[t]));
  // Effective Build column count: 1 (single pane), 2 (console + side column), or 3.
  const count = columnCount(layout.columns, byWidth);
  const single = count === 1;
  // Editor-only maximized view applies in multi-column Build mode while the editor is enabled.
  const maxed = maximized && building && !single && rightTabs.includes("verb");
  // Always show the console in Play mode, or in Build mode if enabled or if no other panes are shown.
  const consoleShown =
    !building || (!maxed && (layout.shown.console || (leftTabs.length === 0 && rightTabs.length === 0)));
  // In two-column mode, show the last-used side tab if still enabled, otherwise the first available.
  const sideTabs: SideTab[] = [...leftTabs, ...rightTabs];
  const paired = building && count === 2 && !maxed;
  const pairedTab: SideTab | null = !paired
    ? null
    : layout.side !== null && sideTabs.includes(layout.side)
      ? layout.side
      : (sideTabs[0] ?? null);
  const visible: Record<Column, boolean> = maxed
    ? { left: false, centre: false, right: true }
    : paired
      ? {
          left: pairedTab !== null && isLeftTab(pairedTab),
          centre: consoleShown,
          right: pairedTab !== null && !isLeftTab(pairedTab),
        }
      : { left: building && leftTabs.length > 0, centre: consoleShown, right: building && rightTabs.length > 0 };
  const columns = (["left", "centre", "right"] as const).filter((c) => visible[c]);
  // CSS data-columns identifiers: two-column mode names the non-console column "side".
  const gridNames = paired ? [...(visible.centre ? ["centre"] : []), ...(pairedTab ? ["side"] : [])] : columns;
  const columnTabs = columns.map((c) => COLUMN_TAB[c]);
  const tabShows: Tab = columnTabs.includes(tab) ? tab : consoleShown ? "console" : columnTabs[0];
  const objectsShows: ObjectsTab | null =
    pairedTab !== null && isLeftTab(pairedTab)
      ? pairedTab
      : leftTabs.includes(objectsTab)
        ? objectsTab
        : (leftTabs[0] ?? null);
  const editorShows: EditorTab | null = maxed
    ? "verb"
    : pairedTab !== null && !isLeftTab(pairedTab)
      ? pairedTab
      : rightTabs.includes(editorTab)
        ? editorTab
        : (rightTabs[0] ?? null);
  const leftOnView = visible.left && (!single || tabShows === "objects");
  const rightOnView = visible.right && (!single || tabShows === "editor");
  useLayoutEffect(() => {
    maxedNow.current = maxed;
    pairedNow.current = paired;
  });

  // Lazily mark panes as mounted on first visibility.
  if (visible.left && objectsShows === "objects" && !objectsMade) setObjectsMade(true);
  if (visible.left && objectsShows === "guide" && !guideMade) setGuideMade(true);
  if (visible.right && editorShows === "verb" && !editorMade) setEditorMade(true);
  if (visible.right && editorShows === "tasks" && !tasksMade) setTasksMade(true);
  // Load the split Build panes chunk once any of Objects, Guide, or Tasks mounts.
  const { panes, failed: panesFailed } = useBuildPanes(objectsMade || guideMade || tasksMade);

  const changeLayout = useCallback((next: Layout, save = true) => {
    latestLayout.current = next;
    setLayout(next);
    if (save) saveLayout(next);
  }, []);

  /** Select a side-column tab and persist it as the active side tab for two-column mode. */
  const chooseSide = useCallback(
    (next: SideTab) => {
      if (isLeftTab(next)) setObjectsTab(next);
      else setEditorTab(next);
      const now = latestLayout.current;
      if (now.side !== next) changeLayout({ ...now, side: next });
    },
    [changeLayout],
  );

  /** Ensure a pane is visible in the current layout. */
  const showPane = useCallback(
    (pane: PaneId) => {
      const now = latestLayout.current;
      if (!now.shown[pane]) changeLayout({ ...now, shown: { ...now.shown, [pane]: true } });
    },
    [changeLayout],
  );

  /** Toggle a pane from the Layout menu and focus its column when enabled. */
  function togglePane(pane: PaneId, on: boolean) {
    changeLayout({ ...layout, shown: { ...layout.shown, [pane]: on } });
    if (!on) return;
    if (pane === "objects" || pane === "guide") {
      chooseSide(pane);
      setTab("objects");
    } else if (pane === "console") setTab("console");
    else {
      chooseSide(pane === "editor" ? "verb" : pane);
      setTab("editor");
    }
  }

  function resetLayout() {
    forgetLayout();
    latestLayout.current = DEFAULT_LAYOUT;
    setLayout(DEFAULT_LAYOUT);
  }

  /**
   * Measure a side column's current pixel width (or fall back to its saved/default width).
   * In two-column mode, reads whichever side column is currently visible.
   */
  const columnWidth = useCallback((column: SideColumn) => {
    const width = (box: HTMLElement | null) => box?.getBoundingClientRect().width ?? 0;
    const boxes = columnBox.current;
    const measured = pairedNow.current ? Math.max(width(boxes.left), width(boxes.right)) : width(boxes[column]);
    return measured > 0 ? measured : (latestLayout.current[column] ?? DEFAULT_WIDTHS[column]);
  }, []);

  /** Resize a side column while preserving minimum console width; persists when `done` is true. */
  const resize = useCallback(
    (column: SideColumn, width: number | null, done: boolean, others: number) => {
      const now = latestLayout.current;
      const room = panesBox.current?.getBoundingClientRect().width ?? 0;
      const next = { ...now, [column]: width === null ? null : clampWidth(column, width, room, others) };
      changeLayout(next, done);
    },
    [changeLayout],
  );

  /** Update Play mode console width; persists when `done` is true. */
  const changePlay = useCallback(
    (play: PlayWidth, done = true) => changeLayout({ ...latestLayout.current, play }, done),
    [changeLayout],
  );

  /** Width reserved by the console and (in three-column mode) the opposite side column. */
  const othersOf = (column: SideColumn) => {
    const other: SideColumn = column === "left" ? "right" : "left";
    const beside = !paired && visible[other] && resizable(other, visible) ? columnWidth(other) : 0;
    return (visible.centre ? CONSOLE_MIN : 0) + beside;
  };

  // -- Navigation and editor actions -------------------------------------------

  /** Restore the console if maximized and focus the command line (or open composer), respecting touch focus rules. */
  const focusConsole = useCallback((cause: "key" | "control") => {
    flushSync(() => {
      setMaximized(false);
      setTab("console");
    });
    if (consoleHandle.current) consoleHandle.current.focus(cause);
    else focusCommandLine(consoleInput.current, cause);
  }, []);

  const chooseMode = useCallback((next: Mode) => {
    setMode(next);
    storeMode(next);
  }, []);

  /**
   * Toggle between Play and Build modes, restoring command-line focus when appropriate
   * without triggering touch keyboards on button clicks.
   */
  const toggleMode = useCallback(
    (cause: "key" | "control") => {
      const next: Mode = mode === "play" ? "build" : "play";
      flushSync(() => {
        chooseMode(next);
        if (next === "play") setMaximized(false); // Clear maximize when leaving Build mode.
      });
      const focused = document.activeElement;
      if (next === "play" || !focused || focused === document.body) focusCommandLine(consoleInput.current, cause);
    },
    [mode, chooseMode],
  );

  /** Toggle maximized editor view. */
  const toggleMaximized = useCallback(() => setMaximized((was) => !was), []);

  /** Confirm discarding unsaved changes across all open editor tabs before performing `doing`. */
  const discardChanges = useCallback((doing: string) => {
    const states = latestStates.current;
    const dirty = latestEditors.current.tabs.filter((t) => states.get(t.key)?.dirty);
    if (dirty.length === 0) return true;
    const which =
      dirty.length === 1
        ? `${states.get(dirty[0].key)?.label ?? dirty[0].label} has unsaved changes.`
        : `${dirty.length} tabs in the editor have unsaved changes.`;
    return window.confirm(`${which} ${doing} and discard them?`);
  }, []);

  /** Update open editor tabs and sync `latestEditors` immediately for event handlers. */
  const changeEditors = useCallback((next: Editors) => {
    latestEditors.current = next;
    setEditors(next);
  }, []);

  /** Record a tab's latest dirty flag and display label. */
  const tabState = useCallback((key: number, state: EditorState) => {
    setTabStates((was) => {
      const now = was.get(key);
      if (now && now.dirty === state.dirty && now.label === state.label) return was;
      return new Map(was).set(key, state);
    });
  }, []);

  /** Register or unregister a tab's mounted editor handle. */
  const register = useCallback((key: number, handle: VerbEditorHandle | null) => {
    if (handle) handles.current.set(key, handle);
    else handles.current.delete(key);
  }, []);

  /** Focus the active tab's editor when permitted by `mayFocus(cause)`. */
  const focusEditor = useCallback((cause: "key" | "control") => {
    const active = latestEditors.current.active;
    if (active !== null && mayFocus(cause)) handles.current.get(active)?.focus();
  }, []);

  /**
   * Open a verb or text property in its existing tab or a new tab after the active one, switching to Build mode.
   * Re-opening a text tab focuses it via `focusEditor`; verbs handle line focus inside `VerbEditor`.
   */
  const openTab = useCallback(
    (opening: Opening) => {
      const before = latestEditors.current;
      const next = opened(before, latestStates.current, opening);
      flushSync(() => {
        changeEditors(next);
        chooseSide("verb");
        setTab("editor");
        showPane("editor");
        chooseMode("build");
      });
      const again = before.tabs.some((t) => t.key === next.active);
      if (again && opening.kind === "text") focusEditor("control");
    },
    [changeEditors, chooseSide, showPane, chooseMode, focusEditor],
  );

  const openVerb = useCallback(
    (request: VerbRequest & { line?: number }) =>
      openTab({ kind: "verb", label: verbLabel(request.object, request.verb), target: request }),
    [openTab],
  );

  /** Open a property's text or JSON value in an editor tab. */
  const openText = useCallback(
    (request: TextRequest) =>
      openTab({ kind: "text", label: textLabel(request.object, request.prop), target: request }),
    [openTab],
  );

  const openSource = useCallback((source: SourceLink) => openVerb(source), [openVerb]);

  /** Navigate the Guide pane to `address` and switch to Build mode. */
  const openGuide = useCallback(
    (address: string) => {
      setGuideAsked((was) => ({ address, n: (was?.n ?? 0) + 1 }));
      chooseSide("guide");
      setTab("objects");
      showPane("guide");
      chooseMode("build");
    },
    [chooseSide, showPane, chooseMode],
  );

  /** Remove tab `key`, activate an adjacent tab if it was active, and exit maximized mode when no tabs remain. */
  const dropTab = useCallback(
    (key: number) => {
      const now = latestEditors.current;
      const at = now.tabs.findIndex((t) => t.key === key);
      if (at < 0) return null;
      const tabs = now.tabs.filter((t) => t.key !== key);
      const active = now.active !== key ? now.active : ((tabs[at] ?? tabs[at - 1])?.key ?? null);
      flushSync(() => {
        changeEditors({ ...now, tabs, active });
        setTabStates((was) => {
          if (!was.has(key)) return was;
          const left = new Map(was);
          left.delete(key);
          return left;
        });
        if (tabs.length === 0) setMaximized(false);
      });
      return now.tabs[at];
    },
    [changeEditors],
  );

  /**
   * Close tab `key` after confirming unsaved changes, then move focus to the next editor
   * or the command line on non-touch devices.
   */
  const closeTab = useCallback(
    (key: number, cause: "key" | "control" = "control") => {
      const now = latestEditors.current;
      const tab = now.tabs.find((t) => t.key === key);
      if (!tab) return;
      const state = latestStates.current.get(key);
      const label = state?.label ?? tab.label;
      if (state?.dirty && !window.confirm(`${label} has unsaved changes. Close it and discard them?`)) return;
      const shown = now.active;
      dropTab(key);
      if (latestEditors.current.tabs.length === 0) focusCommandLine(consoleInput.current, cause);
      else if (shown === key) focusEditor(cause);
    },
    [dropTab, focusEditor],
  );

  /** Activate tab `key` and focus its editor when permitted by `mayFocus`. */
  const showTab = useCallback(
    (key: number, cause: "key" | "control" = "control") => {
      const now = latestEditors.current;
      if (now.active !== key) flushSync(() => changeEditors({ ...now, active: key }));
      focusEditor(cause);
    },
    [changeEditors, focusEditor],
  );

  /** Show object `id` in the Objects pane, switching to Build mode and restoring maximized panes. */
  const openObject = useCallback(
    (id: ObjId) => {
      chooseMode("build");
      setMaximized(false);
      showPane("objects");
      chooseSide("objects");
      setTab("objects");
      if (browser.current) browser.current.show(id);
      else setBrowseStart(id);
    },
    [chooseMode, showPane, chooseSide],
  );
  const saved = useCallback(() => setRefresh((n) => n + 1), []);

  /** Make the Console pane visible and unmaximize the editor. */
  const showConsole = useCallback(() => {
    flushSync(() => {
      setMaximized(false);
      setTab("console");
      showPane("console");
    });
  }, [showPane]);

  /**
   * Run `@read` (when unread messages exist) or `@inbox` from the header Messages button,
   * refusing while a prompt or terms gate is active.
   */
  const readMessages = useCallback(() => {
    showConsole();
    if (promptNow.current || gateNow.current !== null) {
      append("system", promptNow.current ? MENU_ANSWER_FIRST : MENU_ACCEPT_FIRST);
      return;
    }
    consoleHandle.current?.run(messagesLine(unreadNow.current), "control");
  }, [showConsole, append]);

  /**
   * Context menu provider for player names outside the transcript (such as the Admin pane),
   * focusing the console before running command actions.
   */
  const nameMenus = useMemo<NameMenusValue>(
    () => ({
      menuOf: (part) => consoleHandle.current?.menuOf(part) ?? { items: [], more: [] },
      choose: (item, e) => {
        if (!("open" in item.does)) showConsole();
        consoleHandle.current?.choose(item, e);
      },
    }),
    [showConsole],
  );

  /** Handle verb deletion from an editor tab: close the tab, log confirmation, refresh the browser, and restore focus. */
  const verbDeleted = useCallback(
    (key: number) => {
      const gone = dropTab(key);
      if (!gone) return;
      append("system", `You deleted ${latestStates.current.get(key)?.label ?? gone.label}.`);
      saved();
      if (latestEditors.current.tabs.length === 0) focusCommandLine(consoleInput.current, "control");
      else focusEditor("control");
    },
    [dropTab, append, saved, focusEditor],
  );

  /** Clear the `unsaved` flag on a newly created tab once saved so it is persisted across reloads. */
  const tabSaved = useCallback(
    (key: number) => {
      const now = latestEditors.current;
      if (!now.tabs.some((t) => t.key === key && t.unsaved)) return;
      changeEditors({ ...now, tabs: now.tabs.map((t) => (t.key === key ? { ...t, unsaved: false } : t)) });
    },
    [changeEditors],
  );

  /** Notify all other open verb editors to recheck diagnostics after a verb is saved. */
  const verbSaved = useCallback((key: number, saved: SavedVerb) => {
    for (const [other, handle] of handles.current) if (other !== key) handle.recheck?.(saved);
  }, []);

  /** Close a restored tab whose target no longer exists on the server and notify the console. */
  const tabGone = useCallback(
    (key: number) => {
      const gone = dropTab(key);
      if (gone) append("system", `${gone.label} is no longer there, so its tab is closed.`);
    },
    [dropTab, append],
  );

  /** Log creation of a new object from the Objects pane and refresh quotas. */
  const created = useCallback(
    (info: ObjectInfo, where: Where) => {
      const place =
        where === "here"
          ? `here, in ${info.location?.name ?? "this room"}`
          : where === "nowhere"
            ? "nowhere yet"
            : "in your inventory";
      // Rooms are created unlinked, so include navigation instructions.
      const reach = info.room ? ` Connect an exit to it, or go there with @go #${info.id}.` : "";
      append("system", `You made ${info.name} (#${info.id}), ${place}.${reach}`);
      void refreshMe();
    },
    [append, refreshMe],
  );

  const recycled = useCallback(
    (gone: ObjectInfo) => {
      append("system", `You recycled ${gone.name} (#${gone.id}).`);
      void refreshMe();
    },
    [append, refreshMe],
  );

  /** Switch side tabs and focus the active editor on non-touch devices when selecting the editor tab. */
  function chooseTab(next: SideTab) {
    flushSync(() => chooseSide(next));
    if (next === "verb") focusEditor("control");
  }

  /**
   * Log out after confirming unsaved changes. Stops the socket before calling the API so only the logout response
   * drives navigation (preventing a race with socket-triggered `/api/me` checks) and ensuring the player has left
   * the world if logout fails and `LoggingOut` offers "Stay logged in".
   *
   * Only a 2xx response clears the session cookie; errors or `TRY_TIMEOUT` aborts leave the player signed in and
   * hand off to `LoggingOut` instead of hanging indefinitely.
   */
  async function logout() {
    if (loggingOut.current || !discardChanges("Log out")) return;
    loggingOut.current = true;
    socket.current?.stop();
    try {
      await withTimeLimit((signal) => api.logout(signal));
    } catch (error) {
      onStillLoggedIn(error);
      return;
    }
    onLoggedOut("");
  }

  /** Delete the player's account and return to the login page, or rethrow API errors. */
  async function deleteAccount(objects: ObjectsFate, password?: string) {
    leaving.current = true; // Server closes sockets before responding; suppress unexpected-logout handler.
    try {
      await api.deleteAccount(me.login, objects, password);
    } catch (error) {
      leaving.current = false;
      throw error;
    }
    socket.current?.stop();
    onLoggedOut(ACCOUNT_DELETED);
  }

  // Capture Ctrl+B globally before editors or inputs handle it.
  useEffect(() => {
    function onModeKey(e: KeyboardEvent) {
      if (e.isComposing || !isModeKey(e)) return;
      e.preventDefault();
      e.stopPropagation();
      toggleMode("key");
    }
    document.addEventListener("keydown", onModeKey, true);
    return () => document.removeEventListener("keydown", onModeKey, true);
  }, [toggleMode]);

  // Esc unmaximizes the editor or returns focus to the console; printable keys outside inputs jump to the command line.
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const input = consoleInput.current;
      if (!input || e.isComposing) return;
      if (e.key === "Escape") {
        if (maxedNow.current) setMaximized(false);
        else if (e.target !== input) focusConsole("key");
        return;
      }
      if (e.target === input || e.ctrlKey || e.metaKey || e.altKey || takesKeys(e.target)) return;
      const onControl =
        e.target instanceof Element && e.target.closest("button, a, summary, [role=tab], [role=separator]") !== null;
      if (onControl && (e.key === " " || e.key === "Enter")) return;
      if (e.key.length === 1 || e.key === "ArrowUp" || e.key === "ArrowDown") focusConsole("key");
    }
    // Re-focus the visible command line when the window regains focus with nothing selected (skipped on touch).
    function onWindowFocus() {
      const input = consoleInput.current;
      if (
        input &&
        document.activeElement === document.body &&
        input.offsetParent !== null &&
        !String(window.getSelection() ?? "")
      ) {
        focusCommandLine(input, "window");
      }
    }
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("focus", onWindowFocus);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("focus", onWindowFocus);
    };
  }, [focusConsole]);

  // Capture editor tab shortcuts (Ctrl+W to close, Ctrl+Shift+]/[ to cycle) when focus is inside the editor.
  useEffect(() => {
    function onTabKey(e: KeyboardEvent) {
      if (e.isComposing) return;
      const inEditor = e.target instanceof Element && e.target.closest("#panel-verb, #editor-tabs") !== null;
      const { tabs, active } = latestEditors.current;
      if (!inEditor || active === null) return;
      const step = tabStep(e);
      if (!isCloseTabKey(e) && step === 0) return;
      e.preventDefault();
      e.stopPropagation();
      if (step === 0) return closeTab(active, "key");
      const at = tabs.findIndex((t) => t.key === active);
      showTab(tabs[(at + step + tabs.length) % tabs.length].key, "key");
    }
    document.addEventListener("keydown", onTabKey, true);
    return () => document.removeEventListener("keydown", onTabKey, true);
  }, [closeTab, showTab]);

  // Persist open tabs and active tab selection.
  useEffect(() => storeEditors(editors), [editors]);

  const anyDirty = editors.tabs.some((t) => tabStates.get(t.key)?.dirty);
  useEffect(() => {
    if (!anyDirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [anyDirty]);

  const quota = me.quota;
  const waiting = administering ? (me.open_reports ?? 0) : 0;
  // Derive accessible column names from their visible panes.
  const leftName = leftTabs.includes("objects") ? "Objects" : "Guide";
  const rightName = rightTabs.includes("verb") ? "Editor" : rightTabs.includes("tasks") ? "Tasks" : "Admin";
  const pairedName = pairedTab === null ? null : PANE_NAME[pairedTab];
  const tabs: { id: Tab; label: string }[] = [
    ...(visible.left ? [{ id: "objects" as const, label: leftName }] : []),
    ...(visible.centre ? [{ id: "console" as const, label: "Console" }] : []),
    ...(visible.right
      ? [{ id: "editor" as const, label: rightName === "Editor" && anyDirty ? "Editor ●" : rightName }]
      : []),
  ];
  const tasksShown = building && editorShows === "tasks" && rightOnView;
  const editorOnView = building && editorShows === "verb" && rightOnView;
  const adminActive = building && editorShows === "admin" && rightOnView;
  const guideActive = building && objectsShows === "guide" && leftOnView;
  const available = new Set<PaneId>(["objects", "guide", "console", "editor", "tasks"]);
  if (adminShown) available.add("admin");
  // Narrow viewports use full width in Play mode without a resize grip.
  const playWidth = !building && !narrow;
  const gridStyle = building
    ? ({
        "--columns": paired ? pairedColumns(layout, visible.centre, pairedTab !== null) : gridColumns(layout, visible),
      } as CSSProperties)
    : playWidth
      ? ({ "--play": playColumn(layout.play) } as CSSProperties)
      : undefined;
  const edge = (column: SideColumn, label: string) => (
    <Resizer
      column={column}
      label={label}
      current={() => columnWidth(column)}
      onResize={(width, done) => resize(column, width, done, othersOf(column))}
      min={WIDTH_LIMITS[column].min}
      max={WIDTH_LIMITS[column].max}
    />
  );
  // Render column resize handles in multi-column Build mode (two-column mode always resizes the side column via "right").
  const resizer = (column: SideColumn) => {
    if (!building || single) return null;
    if (paired) return visible[column] && visible.centre ? edge("right", "Resize the side column") : null;
    return resizable(column, visible) ? edge(column, `Resize the ${column} column`) : null;
  };
  /** Build a side tab descriptor with a dirty dot for Editor and open report count for Admin. */
  const sideTab = (t: SideTab) => ({
    id: t,
    label: t === "verb" && anyDirty ? `${PANE_NAME.verb} ●` : PANE_NAME[t],
    ...(t === "admin" && waiting > 0 ? { count: waiting } : {}),
  });
  // Shared side-column tab strip used in two-column mode.
  const sideColumnTabs = pairedTab !== null && (
    <PaneTabs label="Side column" tabs={sideTabs.map(sideTab)} current={pairedTab} onChoose={chooseTab} />
  );
  // Offer Maximize only in multi-column Build mode; single-pane tabs already fill the viewport.
  const maximize = building && !single ? toggleMaximized : undefined;
  // Full grant and quota summary for header tooltips and the account menu (where narrow viewports hide header badges).
  const quotaText =
    quota &&
    `Your quota: ${[
      quotaLabel(quota.objects, "objects"),
      quotaLabel(quota.tasks, "tasks"),
      ...(quota.schedules ? [quotaLabel(quota.schedules, "schedules")] : []),
    ].join(", ")}`;
  const grantText = me.wizard ? "You are a wizard." : administering ? "You are an admin." : null;
  const about = [grantText, quotaText && `${quotaText}.`].filter(Boolean).join(" ");

  return (
    <div className={styles.workspace} data-mode={mode} data-count={count} data-maximized={maxed || undefined}>
      <header className={styles.bar}>
        <span className={styles.brand}>Moot</span>
        <span className={styles.status} data-state={status.state} role="status" title={status.text}>
          <span className={styles.statusText}>{narrow ? shortStatus(status) : status.text}</span>
        </span>
        <AccountMenu
          className={styles.account}
          me={me}
          arrival={arrival}
          about={about || undefined}
          onLogOut={() => void logout()}
          onChanged={() => void refreshMe()}
          onDeleteAccount={deleteAccount}
        />
        {me.wizard ? (
          <span className={styles.badge} title="A wizard can change anything">
            wizard
          </span>
        ) : (
          administering && (
            <span className={styles.badge} title="An admin runs accounts, quotas, invites and reports">
              admin
            </span>
          )
        )}
        {quota && (
          <span
            className={styles.quota}
            data-full={quota.objects.limit !== null && quota.objects.used >= quota.objects.limit}
            title={quotaText || undefined}
          >
            {quotaLabel(quota.objects, "objects")}
          </span>
        )}
        <a className={`link ${styles.help}`} href={GUIDE} {...IN_GUIDE_TAB} title="Open the guides in another tab">
          Help
        </a>
        {(building || playWidth) && (
          <LayoutMenu
            layout={layout}
            playing={!building}
            available={available}
            onToggle={togglePane}
            onReset={resetLayout}
            onPlayWidth={changePlay}
            onExits={(exits) => changeLayout({ ...latestLayout.current, exits })}
            byWidth={byWidth}
            onColumns={(columns) => changeLayout({ ...latestLayout.current, columns })}
          />
        )}
        <button
          type="button"
          className={`button ${styles.messages}`}
          aria-label={messagesLabel(unread)}
          title={unread > 0 ? "Read your new messages" : "List your conversations"}
          onClick={readMessages}
        >
          <Icon name="inbox" />
          <span className={styles.messagesWord}>Messages</span>
          {unread > 0 && (
            <span className={styles.newCount} aria-hidden="true">
              {unread}
            </span>
          )}
        </button>
        <button
          type="button"
          className={`button ${styles.mode}`}
          aria-pressed={building}
          title={`${building ? "Hide" : "Show"} the objects, the gallery, the guide, the editor and the tasks (Ctrl+B)`}
          onClick={() => toggleMode("control")}
          {...(!building && waiting > 0 ? { "aria-label": "Build", "aria-describedby": "build-count" } : {})}
        >
          Build
          {!building && waiting > 0 && <Count id="build-count" n={waiting} />}
        </button>
      </header>
      {/* Polite live region for incoming message counts; keyed by seq so identical counts re-announce, then cleared after SAID_FOR. */}
      <span className="visually-hidden" aria-live="polite" data-new-messages="">
        {newSaid && <span key={newSaid.seq}>{newSaid.text}</span>}
      </span>
      {me.consent?.terms_changed === true && gate === null && <TermsChanged onAccepted={refreshMe} />}

      <nav className={styles.tabs} role="tablist" aria-label="Panes" hidden={!building}>
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`column-${t.id}`}
            aria-controls={`pane-${t.id}`}
            aria-selected={tabShows === t.id}
            className={styles.tab}
            onClick={() => {
              if (t.id === "console") return focusConsole("control");
              flushSync(() => setTab(t.id));
              if (t.id === "editor" && editorShows === "verb") focusEditor("control");
            }}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <OpenObject.Provider value={openObject}>
        <NameMenus.Provider value={nameMenus}>
          <div
            className={styles.panes}
            ref={panesBox}
            style={gridStyle}
            data-columns={gridNames.join(" ")}
            data-paired={paired || undefined}
          >
            <section
              id="pane-objects"
              ref={(el) => {
                columnBox.current.left = el;
              }}
              className={`${styles.pane} ${styles.stacked} ${styles.left}`}
              data-active={tabShows === "objects"}
              aria-label={pairedName ?? leftName}
              hidden={!visible.left}
            >
              {resizer("left")}
              {pairedTab !== null
                ? visible.left && sideColumnTabs
                : leftTabs.length > 0 &&
                  objectsShows && (
                    <PaneTabs
                      label="Objects pane"
                      tabs={leftTabs.map(sideTab)}
                      current={objectsShows}
                      onChoose={chooseTab}
                    />
                  )}
              {objectsMade && (
                <div
                  id="panel-objects"
                  role="tabpanel"
                  aria-labelledby="tab-objects"
                  className={styles.panel}
                  hidden={objectsShows !== "objects"}
                >
                  {panes ? (
                    <panes.ObjectBrowser
                      ref={browser}
                      me={me}
                      start={browseStart}
                      onOpenVerb={openVerb}
                      onOpenText={openText}
                      refresh={refresh}
                      changed={changed}
                      onRecycled={recycled}
                      onCreated={created}
                      onQuotaChanged={() => void refreshMe()}
                    />
                  ) : (
                    <PaneLoading pane="Objects" failed={panesFailed} />
                  )}
                </div>
              )}
              {guideMade && (
                <div
                  id="panel-guide"
                  role="tabpanel"
                  aria-labelledby="tab-guide"
                  className={styles.panel}
                  hidden={objectsShows !== "guide"}
                >
                  {panes ? (
                    <panes.GuidePane active={guideActive} open={guideAsked} />
                  ) : (
                    <PaneLoading pane="Guide" failed={panesFailed} />
                  )}
                </div>
              )}
            </section>
            <section
              id="pane-console"
              ref={consoleBox}
              className={`${styles.pane} ${styles.console}`}
              data-active={!building || tabShows === "console"}
              aria-label="Console"
              hidden={!visible.centre}
            >
              <Console
                lines={lines}
                onSend={send}
                onOpenSource={openSource}
                onReconnect={stopped === "booted" ? reconnect : undefined}
                onUseHere={stopped === "elsewhere" ? useHere : undefined}
                inputRef={consoleInput}
                player={me.player}
                prompt={prompt}
                evaluates={evaluates}
                programmer={evaluates}
                here={here}
                exitsRow={layout.exits}
                playing={!building}
                widthGrip={
                  playWidth && (
                    <PlayGrip
                      play={layout.play}
                      measure={() => consoleBox.current?.getBoundingClientRect().width ?? 0}
                      room={() => panesBox.current?.getBoundingClientRect().width || window.innerWidth}
                      onResize={changePlay}
                    />
                  )
                }
                gate={gate}
                onAcceptTerms={acceptTerms}
                onGateCheck={gateStands}
                onBuiltins={gotBuiltins}
                onGuide={openGuide}
                ref={consoleHandle}
              />
            </section>
            <section
              id="pane-editor"
              ref={(el) => {
                columnBox.current.right = el;
              }}
              className={`${styles.pane} ${styles.stacked} ${styles.right}`}
              data-active={tabShows === "editor"}
              aria-label={pairedName ?? rightName}
              hidden={!visible.right}
            >
              {resizer("right")}
              {/* Hide pane tabs while the editor is maximized. */}
              {pairedTab !== null
                ? visible.right && sideColumnTabs
                : !maxed &&
                  rightTabs.length > 0 &&
                  editorShows && (
                    <PaneTabs
                      label="Editor pane"
                      tabs={rightTabs.map(sideTab)}
                      current={editorShows}
                      onChoose={chooseTab}
                    />
                  )}
              {/* Open editor tabs above the active editor panel. */}
              {editorShows === "verb" && editors.tabs.length > 0 && (
                <EditorTabs
                  tabs={editors.tabs}
                  active={editors.active}
                  states={tabStates}
                  onChoose={(key) => showTab(key)}
                  onClose={(key) => closeTab(key)}
                />
              )}
              {/* Keep mounted tab editors alive when hidden so unsaved drafts are preserved. */}
              <div
                id="panel-verb"
                role="tabpanel"
                aria-labelledby="tab-verb"
                className={styles.panel}
                hidden={editorShows !== "verb"}
              >
                {editors.tabs.length === 0 ? (
                  <EditorEmpty />
                ) : (
                  editorMade &&
                  editors.tabs.map((t) => (
                    <EditorTabPanel
                      key={t.key}
                      tab={t}
                      active={t.key === editors.active}
                      onView={editorOnView}
                      viewer={me.player}
                      wizard={wizard}
                      builtins={builtins}
                      onGuide={openGuide}
                      maximized={maxed}
                      onMaximize={maximize}
                      onState={tabState}
                      onSaved={saved}
                      onTabSaved={tabSaved}
                      onVerbSaved={verbSaved}
                      onClose={closeTab}
                      onGone={tabGone}
                      onDeleted={verbDeleted}
                      register={register}
                    />
                  ))
                )}
              </div>
              <div
                id="panel-tasks"
                role="tabpanel"
                aria-labelledby="tab-tasks"
                className={styles.panel}
                hidden={editorShows !== "tasks"}
              >
                {/* Mount TasksPane once the Build chunk loads; it stays idle while hidden until active. */}
                {panes ? (
                  <panes.TasksPane
                    active={tasksShown}
                    quota={quota?.tasks}
                    oversight={wizard ? "wizard" : administering ? "admin" : "own"}
                    viewer={me.player}
                    onOpenVerb={openVerb}
                    onChanged={() => void refreshMe()}
                  />
                ) : (
                  tasksMade && <PaneLoading pane="Tasks" failed={panesFailed} />
                )}
              </div>
              {adminShown && (
                <div
                  id="panel-admin"
                  role="tabpanel"
                  aria-labelledby="tab-admin"
                  className={styles.panel}
                  hidden={editorShows !== "admin"}
                >
                  <Suspense fallback={<p className={styles.loading}>Opening…</p>}>
                    <AdminPane
                      active={adminActive}
                      viewer={me.player}
                      wizard={wizard}
                      reports={reportsSeq}
                      onChanged={() => void refreshMe()}
                    />
                  </Suspense>
                </div>
              )}
            </section>
          </div>
        </NameMenus.Provider>
      </OpenObject.Provider>
    </div>
  );
}

