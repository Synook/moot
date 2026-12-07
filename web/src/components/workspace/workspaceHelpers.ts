// Workspace state types, persistence helpers, keyboard shortcuts, and status labels.

import { useSyncExternalStore } from "react";
import {
  autoColumns,
  MEDIUM,
  NARROW,
  type Column,
  type ColumnCount,
  type PaneId,
  type SideTab,
} from "../../layout";
import type { Allowance, Builtin, ObjId, PromptEnd, Status } from "../../moot";
import { textLabel, type TextTarget } from "../editor/TextEditor";
import { verbLabel, type EditorState, type EditorTarget } from "../editor/VerbEditor";

/** Top-level column tabs used in single-pane mode. */
export type Tab = "objects" | "console" | "editor";
/** Workspace mode: play (console only) or build (multi-pane). */
export type Mode = "play" | "build";
export type ObjectsTab = "objects" | "guide";
export type EditorTab = "verb" | "tasks" | "admin";

export const MAX_LINES = 2000; // maximum transcript lines kept in memory
/** localStorage key for persisted play/build mode. */
export const MODE_KEY = "moot.mode";
/** localStorage key for persisted open editor tabs (targets only, not unsaved drafts). */
export const EDITOR_KEY = "moot.editor";
/** Maximum number of open editor tabs persisted in localStorage. */
const MAX_REMEMBERED = 30;
/** Base path for the server-hosted guide pages. */
export const GUIDE = "/guide/";
/** Login-screen notice shown after account deletion. */
export const ACCOUNT_DELETED = "Your account is deleted.";
/** Default login-screen notice shown when a session ends without a server reason. */
export const LOGGED_OUT = "You are logged out. Log in again to carry on.";
/** One-time play-mode hint introducing the Build button when no mode has been chosen yet. */
export const BUILD_HINT = "The Build button at the top opens the objects pane and the editor.";

/** Console messages shown when a command cannot be sent while disconnected, booted, or active elsewhere. */
export const NOT_SENT: Record<"connecting" | "booted" | "elsewhere", string> = {
  connecting: "Not connected yet. Your command is still there. Press Enter again once connected.",
  booted: "Not connected. Your command is still there. Reconnect, then press Enter again.",
  elsewhere: "Not connected here. Your command is still there. Press Use here, then Enter again.",
};

/** Console messages shown when an interactive prompt ends without an answer. */
export const PROMPT_ENDED: Partial<Record<PromptEnd, string>> = {
  timeout: "No answer came in time, so the question was dropped.",
  killed: "The question is gone. The task that asked it was killed.",
};

/** Formats pending report count (e.g. "1 report waits", "3 reports wait"). */
export const reportsLabel = (n: number) => `${n} ${n === 1 ? "report waits" : "reports wait"}`;

/** Accessible label for the header Messages button (e.g. "Messages" or "Messages, 3 new"). */
export const messagesLabel = (n: number) => (n > 0 ? `Messages, ${n} new` : "Messages");

/** Command dispatched by the header Messages button (`@read` when unread exist, else `@inbox`). */
export const messagesLine = (n: number) => (n > 0 ? "@read" : "@inbox");

/** Live-region announcement when unread messages arrive (e.g. "1 new message."). */
export const newMessagesLabel = (n: number) => `${n} new ${n === 1 ? "message" : "messages"}.`;

/** Duration (ms) to keep the screen-reader announcement for new messages mounted. */
export const SAID_FOR = 3000;

export const LEFT: readonly ObjectsTab[] = ["objects", "guide"];
export const RIGHT: readonly EditorTab[] = ["verb", "tasks", "admin"];
/** Maps right-column tab IDs to their corresponding layout pane IDs. */
export const RIGHT_PANE: Record<EditorTab, PaneId> = { verb: "editor", tasks: "tasks", admin: "admin" };
export const COLUMN_TAB: Record<Column, Tab> = { left: "objects", centre: "console", right: "editor" };
/** Display names for side-column tabs. */
export const PANE_NAME: Record<SideTab, string> = {
  objects: "Objects",
  guide: "Guide",
  verb: "Editor",
  tasks: "Tasks",
  admin: "Admin",
};

/** Returns true if `target` is inside an editable form field or CodeMirror editor. */
export function takesKeys(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest("input, textarea, select, [contenteditable], .cm-editor") !== null;
}

/** Safely calls `window.matchMedia` when available. */
function media(query: string): MediaQueryList | null {
  return typeof window.matchMedia === "function" ? window.matchMedia(query) : null;
}

function subscribeWidth(changed: () => void): () => void {
  const queries = [media(NARROW), media(MEDIUM)];
  for (const query of queries) query?.addEventListener("change", changed);
  return () => {
    for (const query of queries) query?.removeEventListener("change", changed);
  };
}

/** Subscribes to viewport breakpoints and returns the responsive column count (1, 2, or 3) for Auto mode. */
export function useWidthColumns(): ColumnCount {
  return useSyncExternalStore(subscribeWidth, () =>
    autoColumns(media(NARROW)?.matches === true, media(MEDIUM)?.matches === true),
  );
}

/** Abbreviates the reconnect status label on narrow screens ("Reconnecting in 5s…"); returns other statuses unchanged. */
export function shortStatus(status: Status): string {
  return status.state === "disconnected" && status.retryIn !== undefined
    ? `Reconnecting in ${status.retryIn}s…`
    : status.text;
}

/** Loads the saved workspace mode from localStorage, defaulting to `"play"` if unavailable. */
export function storedMode(): Mode {
  try {
    return localStorage.getItem(MODE_KEY) === "build" ? "build" : "play";
  } catch {
    return "play";
  }
}

export function storeMode(mode: Mode): void {
  try {
    localStorage.setItem(MODE_KEY, mode);
  } catch {
    // ignore storage errors; keep mode in memory only
  }
}

/** Returns true if a workspace mode has ever been explicitly saved in localStorage. */
export function modeChosen(): boolean {
  try {
    return localStorage.getItem(MODE_KEY) !== null;
  } catch {
    return false;
  }
}

/** An open verb or property tab in the editor pane. Unsaved new verbs are not persisted across reloads. */
export type OpenTab = { key: number; label: string; restored?: boolean; unsaved?: boolean } & (
  | { kind: "verb"; target: EditorTarget }
  | { kind: "text"; target: TextTarget }
);

/** State of open editor tabs, active tab key (or null), and next monotonic tab key. */
export interface Editors {
  tabs: readonly OpenTab[];
  active: number | null;
  next: number;
}

/** Payload describing a verb or property to open in an editor tab. */
export type Opening =
  | { kind: "verb"; label: string; target: Omit<EditorTarget, "seq"> }
  | { kind: "text"; label: string; target: Omit<TextTarget, "seq"> };

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** Restores persisted editor tabs from localStorage, ignoring invalid entries or storage errors. */
export function storedEditors(): Editors {
  let saved: unknown = null;
  try {
    saved = JSON.parse(localStorage.getItem(EDITOR_KEY) ?? "null");
  } catch {
    // ignore unreadable storage
  }
  const tabs: OpenTab[] = [];
  for (const item of isRecord(saved) && Array.isArray(saved.open) ? saved.open.slice(0, MAX_REMEMBERED) : []) {
    if (!isRecord(item) || !Number.isSafeInteger(item.object)) continue;
    const object = item.object as ObjId;
    const key = tabs.length + 1;
    let tab: OpenTab | null = null;
    if (typeof item.verb === "string" && item.verb) {
      const on = Number.isSafeInteger(item.on) ? { on: item.on as ObjId } : {};
      const target = { object, verb: item.verb, ...on, seq: key };
      tab = { key, kind: "verb", label: verbLabel(object, item.verb), restored: true, target };
    } else if (typeof item.prop === "string" && item.prop) {
      const target = { object, prop: item.prop, ...(item.json === true ? { json: true } : {}), seq: key };
      tab = { key, kind: "text", label: textLabel(object, item.prop), restored: true, target };
    }
    if (tab && !tabs.some((t) => t.label === tab.label)) tabs.push(tab);
  }
  const at = isRecord(saved) && typeof saved.active === "number" ? saved.active : 0;
  return { tabs, active: (tabs[at] ?? tabs[0])?.key ?? null, next: tabs.length + 1 };
}

/** Persists open editor tabs and active index to localStorage, excluding unsaved new verbs. */
export function storeEditors(editors: Editors): void {
  const tabs = editors.tabs.filter((t) => !t.unsaved);
  const open = tabs.map((t) =>
    t.kind === "verb"
      ? { object: t.target.object, verb: t.target.verb, ...(t.target.on !== undefined ? { on: t.target.on } : {}) }
      : { object: t.target.object, prop: t.target.prop, ...(t.target.json ? { json: true } : {}) },
  );
  try {
    if (open.length === 0) localStorage.removeItem(EDITOR_KEY);
    else {
      const active = Math.max(0, tabs.findIndex((t) => t.key === editors.active));
      localStorage.setItem(EDITOR_KEY, JSON.stringify({ open, active }));
    }
  } catch {
    // ignore storage errors; keep tabs in memory only
  }
}

/**
 * Opens `opening` in the editor tab list, reusing an existing tab for the same verb/property
 * (updating its target `line`, `on`, and `seq`) or inserting a new tab immediately after the active tab.
 */
export function opened(now: Editors, states: ReadonlyMap<number, EditorState>, opening: Opening): Editors {
  const same = now.tabs.find(
    (t) => t.kind === opening.kind && (t.label === opening.label || states.get(t.key)?.label === opening.label),
  );
  if (same) {
    const again: OpenTab =
      same.kind === "verb" && opening.kind === "verb"
        ? {
            ...same,
            target: { ...same.target, line: opening.target.line, on: opening.target.on, seq: now.next },
          }
        : same;
    return { tabs: now.tabs.map((t) => (t === same ? again : t)), active: same.key, next: now.next + 1 };
  }
  const key = now.next;
  const tab: OpenTab =
    opening.kind === "verb"
      ? {
          key,
          kind: "verb",
          label: opening.label,
          ...(opening.target.isNew ? { unsaved: true } : {}),
          target: { ...opening.target, seq: key },
        }
      : { key, kind: "text", label: opening.label, target: { ...opening.target, seq: key } };
  const at = now.tabs.findIndex((t) => t.key === now.active);
  const tabs = at < 0 ? [...now.tabs, tab] : [...now.tabs.slice(0, at + 1), tab, ...now.tabs.slice(at + 1)];
  return { tabs, active: key, next: key + 1 };
}

/** Matches Ctrl+W to close the active editor tab. */
export function isCloseTabKey(e: KeyboardEvent): boolean {
  return e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "w";
}

/** Matches Ctrl+Shift+] (+1) and Ctrl+Shift+[ (-1) to cycle editor tabs; returns 0 otherwise. */
export function tabStep(e: KeyboardEvent): number {
  if (!e.ctrlKey || !e.shiftKey || e.metaKey || e.altKey) return 0;
  if (e.code === "BracketRight" || e.key === "]" || e.key === "}") return 1;
  if (e.code === "BracketLeft" || e.key === "[" || e.key === "{") return -1;
  return 0;
}

/** Matches Ctrl+B / Cmd+B to toggle play/build mode. */
export function isModeKey(e: KeyboardEvent): boolean {
  return (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b";
}

/** Formats a quota allowance (e.g. "3 of 10 objects", or "3 objects" when unlimited). */
export function quotaLabel(quota: Allowance, what: string): string {
  return quota.limit === null ? `${quota.used} ${what}` : `${quota.used} of ${quota.limit} ${what}`;
}

/** Shallow-compares two builtin lists to avoid redundant re-renders when refreshed. */
export function sameBuiltins(a: readonly Builtin[], b: readonly Builtin[]): boolean {
  return (
    a.length === b.length &&
    a.every((x, i) => x.name === b[i].name && x.signature === b[i].signature && x.doc === b[i].doc)
  );
}

