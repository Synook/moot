// Single-line CodeMirror 6 editor for console `;` eval commands. Provides Python
// highlighting, builtin/global autocomplete with Guide links, and standard
// command-line keybindings (Enter submits, Up/Down navigate history, Escape
// clears, PageUp/PageDown scroll the transcript), collapsing pasted newlines to
// spaces.

import { autocompletion, closeCompletion, completionStatus } from "@codemirror/autocomplete";
import { python } from "@codemirror/lang-python";
import { syntaxHighlighting } from "@codemirror/language";
import { EditorSelection, EditorState, Prec } from "@codemirror/state";
import { drawSelection, EditorView, keymap } from "@codemirror/view";
import { defaultKeymap } from "@codemirror/commands";
import { useLayoutEffect, useRef, type RefObject } from "react";
import type { Builtin, OpenGuide } from "../moot";
import { builtinCompletions, completionTheme, infoPosition } from "./completion";
import { pythonHighlighting } from "./highlight";
import { installStyleSheetMount } from "./styles";

installStyleSheetMount();

/** Initial selection range and focus state when mounting `EvalLine`. */
export interface EvalStart {
  anchor: number;
  head: number;
  focus: boolean;
}

interface Props {
  value: string;
  onChange: (text: string) => void;
  /** Called on Enter to submit the command. */
  onSubmit: () => void;
  /** Called on ArrowUp (-1) or ArrowDown (1) to navigate command history. */
  onHistory: (step: -1 | 1) => void;
  /** Called on Escape to clear the input. */
  onClear: () => void;
  /** Called on PageUp (-1) or PageDown (1) to scroll the transcript. */
  onPage?: (step: -1 | 1) => void;
  /** Server-advertised builtins for autocomplete (combined with `player`, `me`, and `here`). */
  builtins: readonly Builtin[];
  /** Opens a builtin's reference entry in the Guide pane; falls back to opening a new tab when omitted. */
  onGuide?: OpenGuide;
  /** Accessible label for the editor textbox. */
  label: string;
  /** Optional `aria-describedby` IDs (e.g. length warning banner). */
  describedBy?: string;
  /** Ref populated with CodeMirror's `contentDOM` so the workspace can focus it like a plain input. */
  inputRef: RefObject<HTMLElement | null>;
  /** Initial selection and focus state on mount; defaults to end-of-line with focus. */
  start?: () => EvalStart | null;
}

const theme = EditorView.theme({
  "&": {
    flex: "1",
    minWidth: "0",
    color: "var(--fg)",
    backgroundColor: "var(--field)",
    border: "1px solid var(--rule)",
    borderRadius: "var(--radius)",
    font: "16px/1.4 var(--mono)", // 16px prevents iOS Safari auto-zoom on focus.
    minHeight: "var(--control-lg)",
    justifyContent: "center",
  },
  "&.cm-focused": { outline: "2px solid var(--accent)", outlineOffset: "-1px" },
  ".cm-scroller": { fontFamily: "var(--mono)", lineHeight: "1.4", overflow: "hidden" },
  ".cm-content": { padding: "0.5rem 0.6rem", caretColor: "var(--fg)" },
  ".cm-line": { padding: "0" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--fg)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection":
    { backgroundColor: "var(--selection)" },
  ".cm-tooltip": {
    backgroundColor: "var(--bg-raised)",
    color: "var(--fg)",
    border: "1px solid var(--rule)",
    borderRadius: "var(--radius)",
  },
  ...completionTheme,
});

/** Collapses multi-line pastes into a single space-separated line. */
const oneLine = EditorState.transactionFilter.of((tr) => {
  if (!tr.docChanged || tr.newDoc.lines === 1) return tr;
  const text = tr.newDoc.toString().replace(/\r\n|\r|\n/g, " ");
  const head = Math.min(text.length, tr.newSelection.main.head);
  return {
    changes: { from: 0, to: tr.startState.doc.length, insert: text },
    selection: EditorSelection.cursor(head),
  };
});

export function EvalLine(props: Props) {
  const { value, label, describedBy, inputRef } = props;
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const latest = useRef(props);
  useLayoutEffect(() => {
    latest.current = props;
  });

  useLayoutEffect(() => {
    const now = latest.current;
    const end = now.value.length;
    const start = now.start?.() ?? { anchor: end, head: end, focus: true };
    const within = (at: number) => Math.min(Math.max(at, 0), end);
    const key = (run: () => void) => (target: EditorView) => {
      if (completionStatus(target.state) === "active") return false; // Yield keys to active completion popup.
      run();
      return true;
    };
    const state = EditorState.create({
      doc: now.value,
      selection: EditorSelection.single(within(start.anchor), within(start.head)),
      extensions: [
        Prec.high(
          keymap.of([
            { key: "Enter", run: key(() => latest.current.onSubmit()) },
            { key: "ArrowUp", run: key(() => latest.current.onHistory(-1)) },
            { key: "ArrowDown", run: key(() => latest.current.onHistory(1)) },
            { key: "Escape", run: key(() => latest.current.onClear()) },
            { key: "PageUp", run: key(() => latest.current.onPage?.(-1)) },
            { key: "PageDown", run: key(() => latest.current.onPage?.(1)) },
          ]),
        ),
        python(),
        syntaxHighlighting(pythonHighlighting),
        autocompletion({
          override: [builtinCompletions(() => latest.current.builtins, () => latest.current.onGuide)],
          icons: false,
          positionInfo: infoPosition,
        }),
        drawSelection(),
        keymap.of(defaultKeymap),
        oneLine,
        EditorView.contentAttributes.of({
          "aria-label": now.label,
          "aria-multiline": "false",
          autocapitalize: "none",
          autocorrect: "off",
          spellcheck: "false",
          enterkeyhint: "send",
        }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) latest.current.onChange(update.state.doc.toString());
        }),
        theme,
      ],
    });
    const editor = new EditorView({ state, parent: host.current! });
    view.current = editor;
    inputRef.current = editor.contentDOM;
    if (start.focus) editor.focus();
    return () => {
      if (inputRef.current === editor.contentDOM) inputRef.current = null;
      editor.destroy();
      if (view.current === editor) view.current = null;
    };
  }, [inputRef]);

  // Sync external value changes (e.g. command history navigation) and move cursor to end.
  useLayoutEffect(() => {
    const editor = view.current;
    if (!editor || editor.state.doc.toString() === value) return;
    closeCompletion(editor);
    editor.dispatch({
      changes: { from: 0, to: editor.state.doc.length, insert: value },
      selection: EditorSelection.cursor(value.length),
    });
  }, [value]);

  useLayoutEffect(() => {
    view.current?.contentDOM.setAttribute("aria-label", label);
  }, [label]);

  useLayoutEffect(() => {
    const content = view.current?.contentDOM;
    if (!content) return;
    if (describedBy) content.setAttribute("aria-describedby", describedBy);
    else content.removeAttribute("aria-describedby");
  }, [describedBy]);

  return <div ref={host} className="eval-line" data-testid="eval-line" />;
}
