// CodeMirror autocomplete provider for prelude builtins (with Guide links) and
// `this.` object properties/verbs in both verb editors and `;` eval lines.

import {
  closeCompletion,
  type Completion,
  type CompletionContext,
  type CompletionResult,
  type CompletionSource,
} from "@codemirror/autocomplete";
import { localCompletionSource } from "@codemirror/lang-python";
import { syntaxTree } from "@codemirror/language";
import type { EditorView } from "@codemirror/view";
import { IN_GUIDE_TAB, type Builtin, type OpenGuide } from "../moot";

/** Implicit globals available in `;` eval lines. */
export const EVAL_NAMES = ["player", "me", "here"];
/** Implicit globals available inside every verb body. */
export const VERB_NAMES = ["this", "player"];

/** Guide path for the builtins reference, where each builtin has a `#<name>` anchor. */
const BUILTINS_GUIDE = "/guide/reference/builtins";

/** Lazy accessor for the Guide pane opener callback; when undefined, links open in a new tab. */
export type GuideOpener = () => OpenGuide | undefined;

/** Returns whether a link click should be handled natively by the browser (e.g. modified or non-primary button). */
const newTab = (e: MouseEvent) => e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey;

/**
 * Builds the completion detail panel for a builtin: signature, docstring, and
 * a link to the builtins reference (opening in the Guide pane when available).
 * Prevents mousedown focus loss so the popup stays open until click fires.
 */
function builtinInfo(builtin: Builtin, view: EditorView | undefined, guide?: GuideOpener): HTMLElement {
  const info = document.createElement("div");
  info.className = "cm-builtinInfo";
  if (builtin.signature) {
    const signature = info.appendChild(document.createElement("code"));
    signature.className = "cm-builtinSignature";
    signature.textContent = builtin.signature;
  }
  if (builtin.doc) info.appendChild(document.createElement("p")).textContent = builtin.doc;
  const address = `${BUILTINS_GUIDE}#${builtin.name}`;
  const link = info.appendChild(document.createElement("a"));
  link.href = address;
  link.target = IN_GUIDE_TAB.target;
  link.rel = IN_GUIDE_TAB.rel;
  link.textContent = "See the reference";
  link.addEventListener("mousedown", (e) => e.preventDefault());
  link.addEventListener("click", (e) => {
    const open = guide?.();
    if (!open || newTab(e)) return;
    e.preventDefault();
    if (view) closeCompletion(view);
    open(address);
  });
  return info;
}

/**
 * Converts a server `Builtin` into a CodeMirror `Completion` with inline
 * parameter detail and a documentation info panel.
 */
function builtinCompletion(builtin: Builtin, view: EditorView | undefined, guide?: GuideOpener): Completion {
  const { name, signature, doc } = builtin;
  const type = completionType(name);
  if (type === "variable" || (!signature && !doc)) return { label: name, type };
  const detail = signature.startsWith(`${name}(`) ? signature.slice(name.length) : signature;
  return { label: name, type, detail: detail || undefined, info: () => builtinInfo(builtin, view, guide) };
}

/** Properties and verbs suggested after `this.`. */
export interface ObjectMembers {
  props: readonly string[];
  verbs: readonly string[];
}

const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]*$/;
/** Matches continuation characters while an identifier completion stays valid. */
const NAME_GOES_ON = /^[A-Za-z0-9_]*$/;

/**
 * Python constants and keywords supported in Monty verbs (excluding `del` and
 * `yield`, which Monty does not support).
 */
export const PYTHON_WORDS = [
  "None",
  "True",
  "False",
  "and",
  "as",
  "assert",
  "break",
  "class",
  "continue",
  "def",
  "elif",
  "else",
  "except",
  "finally",
  "for",
  "from",
  "global",
  "if",
  "import",
  "in",
  "is",
  "lambda",
  "nonlocal",
  "not",
  "or",
  "pass",
  "raise",
  "return",
  "try",
  "while",
  "with",
];

/** Maps a completion identifier to its CodeMirror completion kind. */
function completionType(name: string): string {
  if (PYTHON_WORDS.includes(name)) return /^[A-Z]/.test(name) ? "constant" : "keyword";
  if (EVAL_NAMES.includes(name) || VERB_NAMES.includes(name)) return "variable";
  return /^[A-Z]/.test(name) ? "class" : "function";
}

/** Sort priority by completion kind: keywords/constants, variables, functions, then exceptions. */
const RANK: Record<string, number> = { constant: 0, keyword: 0, variable: 1, function: 2, class: 3 };

/** Returns whether the cursor lies inside a Python string or comment token. */
function inStringOrComment(context: CompletionContext): boolean {
  return /String|Comment/.test(syntaxTree(context.state).resolveInner(context.pos, -1).name);
}

/** Returns whether `from` follows `except` or `raise` (including exception tuples). */
function afterExceptOrRaise(context: CompletionContext, from: number): boolean {
  const line = context.state.doc.lineAt(from);
  return /\b(?:except|raise)\s*\(?\s*(?:[A-Za-z_][\w.]*\s*,\s*)*$/.test(context.state.sliceDoc(line.from, from));
}

/**
 * Case-insensitive prefix completion source for identifiers (excluding dot
 * attributes, strings, and comments). Uses `filter: false` to enforce custom
 * ranking: Python words, locals/globals, functions, then exceptions (promoted
 * first after `except`/`raise` and hidden on empty prefix elsewhere).
 */
function wordCompletions(candidates: (context: CompletionContext) => readonly Completion[]) {
  return (context: CompletionContext): CompletionResult | null => {
    const word = context.matchBefore(/[A-Za-z_][A-Za-z0-9_]*/);
    if (!word && !context.explicit) return null;
    const from = word ? word.from : context.pos;
    if (context.state.sliceDoc(from - 1, from) === ".") return null;
    if (inStringOrComment(context)) return null;
    const typed = (word?.text ?? "").toLowerCase();
    const exceptions = afterExceptOrRaise(context, from);
    const rank = (o: Completion) => (o.type === "class" && exceptions ? -1 : (RANK[o.type ?? ""] ?? 1));
    const seen = new Set<string>();
    const options = [...PYTHON_WORDS.map((label) => ({ label, type: completionType(label) })), ...candidates(context)]
      .filter((o) => !seen.has(o.label) && seen.add(o.label))
      .filter((o) => o.label.toLowerCase().startsWith(typed))
      .filter((o) => o.type !== "class" || typed !== "" || exceptions)
      .map((o, i) => ({ o, i }))
      .sort((a, b) => rank(a.o) - rank(b.o) || a.i - b.i)
      .map(({ o }) => o);
    return options.length ? { from, options, filter: false } : null;
  };
}

/** Completion source for `;` eval lines: Python words, server builtins, and `player`/`me`/`here`. */
export function builtinCompletions(builtins: () => readonly Builtin[], guide?: GuideOpener) {
  return wordCompletions((context) => [
    ...builtins().map((b) => builtinCompletion(b, context.view, guide)),
    ...EVAL_NAMES.map((label) => ({ label, type: completionType(label) })),
  ]);
}

/** Completion source for verb editors: Python words, `this`/`player`, non-eval builtins, and local scope symbols. */
export function verbCompletions(builtins: () => readonly Builtin[], guide?: GuideOpener): CompletionSource {
  return wordCompletions((context) => [
    ...VERB_NAMES.map((label) => ({ label, type: completionType(label) })),
    ...builtins()
      .filter((b) => !EVAL_NAMES.includes(b.name) && !VERB_NAMES.includes(b.name))
      .map((b) => builtinCompletion(b, context.view, guide)),
    ...(localCompletionSource(context)?.options ?? [])
      .filter((local) => IDENTIFIER.test(local.label))
      .map((local) => (local.type === "class" ? { ...local, type: "variable" } : local)),
  ]);
}

/** Async completion source suggesting properties and verbs on `this.` (ignoring strings, comments, and `x.this.`). */
export function thisCompletions(members: () => Promise<ObjectMembers | null>): CompletionSource {
  return async (context) => {
    const word = context.matchBefore(/[A-Za-z_][A-Za-z0-9_]*/);
    const from = word ? word.from : context.pos;
    // Match standalone `this.` and exclude chained attributes like `x.this.`.
    if (!/(?:^|[^\w.])this\.$/.test(context.state.sliceDoc(Math.max(0, from - 6), from))) return null;
    if (inStringOrComment(context)) return null;
    const found = await members();
    if (!found) return null;
    const options: Completion[] = [
      ...found.props.filter((name) => IDENTIFIER.test(name)).map((label) => ({ label, type: "property" })),
      ...found.verbs.filter((name) => IDENTIFIER.test(name)).map((label) => ({ label, type: "method" })),
    ];
    return options.length ? { from, options, validFor: NAME_GOES_ON } : null;
  };
}

type Box = { left: number; right: number; top: number; bottom: number };

/** Horizontal viewport margin (px), matching `--gutter` on narrow screens. */
const GUTTER = 16;
/** Max width and spacing (px) for the completion info panel. */
const INFO_WIDTH = 400;
const INFO_GAP = 4;

/**
 * Custom CodeMirror `positionInfo` callback: places the builtin doc panel beside
 * the completion list when space permits, and stacks it below or above the list
 * (clamped within viewport gutters) on narrow viewports.
 */
export function infoPosition(
  _view: unknown,
  list: Box,
  option: Box,
  info: Box,
  space: Box,
  tooltip?: HTMLElement,
): { style: string; class: string } {
  const listHeight = list.bottom - list.top;
  const scaleY = tooltip?.offsetHeight ? listHeight / tooltip.offsetHeight : 1;
  const scaleX = tooltip?.offsetWidth ? (list.right - list.left) / tooltip.offsetWidth : 1;
  const width = info.right - info.left;
  const height = info.bottom - info.top;
  const spaceLeft = list.left - space.left;
  const spaceRight = space.right - list.right;
  // Place beside the list when it fits (matching CodeMirror's defaultPositionInfo).
  const left = spaceRight < Math.min(width, spaceLeft);
  if (width <= (left ? spaceLeft : spaceRight)) {
    const offset = Math.max(space.top, Math.min(option.top, space.bottom - height)) - list.top;
    const maxWidth = Math.min(INFO_WIDTH, left ? spaceLeft : spaceRight);
    return {
      style: `top: ${offset / scaleY}px; max-width: ${maxWidth / scaleX}px`,
      class: `cm-completionInfo-${left ? "left" : "right"}`,
    };
  }
  // Fall back to stacking below or above the list within horizontal gutters.
  const from = space.left + GUTTER;
  const maxWidth = Math.min(INFO_WIDTH, space.right - GUTTER - from);
  const x = Math.max(from, Math.min(list.left, space.right - GUTTER - Math.min(width, maxWidth)));
  const below = space.bottom - list.bottom >= height + INFO_GAP || space.bottom - list.bottom >= list.top - space.top;
  // Offset relative to the list's inner border edge (containing block for the positioned panel).
  const along = `left: ${(x - list.left) / scaleX - (tooltip?.clientLeft ?? 0)}px; max-width: ${maxWidth / scaleX}px`;
  return below
    ? { style: `top: ${(listHeight + INFO_GAP) / scaleY}px; ${along}`, class: "cm-completionInfo-below" }
    : { style: `bottom: ${(listHeight + INFO_GAP) / scaleY}px; ${along}`, class: "cm-completionInfo-above" };
}

/** Shared `EditorView.theme` rules for the autocomplete list and builtin info panel. */
export const completionTheme = {
  ".cm-tooltip-autocomplete > ul": { fontFamily: "var(--mono)", maxHeight: "12em" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": {
    backgroundColor: "var(--accent-soft)",
    color: "var(--fg)",
  },
  ".cm-completionDetail": { marginLeft: "0", fontStyle: "normal", color: "var(--muted)" },
  ".cm-tooltip.cm-completionInfo": { padding: "0.4rem 0.6rem", whiteSpace: "normal" },
  ".cm-builtinInfo": { display: "grid", gap: "0.3rem", font: "0.8125rem/1.45 var(--sans)" },
  ".cm-builtinInfo p": { margin: "0" },
  ".cm-builtinSignature": { fontFamily: "var(--mono)", overflowWrap: "anywhere" },
  ".cm-builtinInfo a": { color: "var(--accent)", justifySelf: "start" },
};
