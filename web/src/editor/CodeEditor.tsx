// CodeMirror 6 wrapper supporting Python verbs, plain text properties, and JSON values
// with gutter diagnostics, keyboard shortcuts, and server-backed completion.

import {
  acceptCompletion,
  autocompletion,
  closeCompletion,
  currentCompletions,
  type CompletionSource,
} from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { python } from "@codemirror/lang-python";
import { bracketMatching, HighlightStyle, indentOnInput, indentUnit, syntaxHighlighting } from "@codemirror/language";
import { lintGutter, setDiagnostics } from "@codemirror/lint";
import { Compartment, EditorState, Prec, type Extension } from "@codemirror/state";
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import { useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from "react";
import type { Builtin, Diagnostic, OpenGuide } from "../moot";
import { completionTheme, infoPosition, thisCompletions, verbCompletions, type ObjectMembers } from "./completion";
import { offsetAt, toCodeMirror } from "./diagnostics";
import { applyFormatted } from "./format";
import { pythonHighlighting } from "./highlight";
import { installStyleSheetMount } from "./styles";

installStyleSheetMount();

export interface CodeEditorHandle {
  focus(): void;
  /** Moves the cursor to 1-based `line` and `col`, scrolls it into view, and focuses the editor. */
  goTo(line: number, col?: number): void;
  /** Replaces the entire document as a single undoable edit. */
  replace(text: string): void;
  /**
   * Applies `formatted` as a single undoable edit if the document still equals
   * `asked`, preserving cursor position and scroll offset (`format.ts`).
   * Returns false without modifying the document if edits occurred in flight.
   */
  reformat(asked: string, formatted: string): boolean;
  view(): EditorView | null;
}

/** Editor syntax mode: Python verb source, plain text property, or JSON value. */
export type EditorLanguage = "python" | "text" | "json";

/** Autocomplete configuration for editable Python verb buffers (`completion.ts`). */
export interface CodeCompletion {
  /** Server-advertised builtins (`GET /api/commands`); eval-only `me`/`here` are excluded. */
  builtins: readonly Builtin[];
  /** Lazy loader for properties and verbs suggested after `this.`. */
  members: () => Promise<ObjectMembers | null>;
  /** Opens a builtin's reference entry in the Guide pane; falls back to opening a new tab when omitted. */
  onGuide?: OpenGuide;
}

export interface CodeEditorProps {
  /** Initial document text for this `docKey`. */
  doc: string;
  /** Syntax mode (defaults to `"python"`); fixed per `docKey`. */
  language?: EditorLanguage;
  /** Changing `docKey` recreates the editor instance and resets undo history. */
  docKey: string | number;
  readOnly: boolean;
  diagnostics: readonly Diagnostic[];
  label: string;
  /** Optional 1-based line to jump to when creating the editor. */
  initialLine?: number;
  /** Whether to focus the editor when creating it. */
  autoFocus?: boolean;
  /** Autocomplete configuration for editable Python documents; omit to disable completion. */
  completion?: CodeCompletion;
  onChange?: (text: string) => void;
  onSave?: () => void;
  /** Triggered by Shift+Alt+F to format the buffer. */
  onFormat?: () => void;
  ref?: Ref<CodeEditorHandle>;
}

/** JSON token colors reusing the Python syntax theme variables. */
const jsonHighlighting = HighlightStyle.define([
  { tag: t.propertyName, color: "var(--code-function)" },
  { tag: t.string, color: "var(--code-string)" },
  { tag: [t.number, t.bool, t.null], color: "var(--code-number)" },
  { tag: [t.separator, t.squareBracket, t.brace, t.punctuation], color: "var(--code-operator)" },
  { tag: t.invalid, color: "var(--error-fg)" },
]);

const theme = EditorView.theme({
  "&": {
    height: "100%",
    color: "var(--fg)",
    backgroundColor: "var(--field)",
    fontSize: "0.875rem",
  },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--mono)", lineHeight: "1.55" },
  ".cm-content": { caretColor: "var(--fg)", tabSize: "4" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--fg)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection":
    { backgroundColor: "var(--selection)" },
  ".cm-gutters": {
    backgroundColor: "var(--bg-sunken)",
    color: "var(--muted)",
    borderRight: "1px solid var(--rule)",
  },
  ".cm-activeLine": { backgroundColor: "var(--active-line)" },
  ".cm-activeLineGutter": { backgroundColor: "var(--active-line)", color: "var(--fg)" },
  ".cm-tooltip": {
    backgroundColor: "var(--bg-raised)",
    color: "var(--fg)",
    border: "1px solid var(--rule)",
    borderRadius: "var(--radius)",
  },
  ".cm-diagnostic": { fontFamily: "var(--sans)" },
  "&.cm-readonly": { backgroundColor: "var(--bg-sunken)" },
  ...completionTheme,
});

/** Builds read-only extensions, linking `aria-details` to the full hidden `<pre>` copy. */
function readOnlyExtension(readOnly: boolean, copy: string): Extension {
  if (!readOnly) return EditorState.readOnly.of(false);
  return [
    EditorState.readOnly.of(true),
    EditorView.editorAttributes.of({ class: "cm-readonly" }),
    EditorView.contentAttributes.of({ "aria-details": copy }),
  ];
}

/**
 * Python autocomplete extension with Tab acceptance and Escape interception
 * (preventing Escape from propagating to the workspace while a popup is open).
 * Kept mounted for the editor's lifetime because reconfiguring CodeMirror's
 * completion extension out while a pending query resolves can throw.
 */
function completionExtension(completing: () => CodeCompletion | null): Extension {
  const whileCompleting =
    (source: CompletionSource): CompletionSource =>
    (context) =>
      completing() ? source(context) : null;
  const sources = [
    verbCompletions(
      () => completing()?.builtins ?? [],
      () => completing()?.onGuide,
    ),
    thisCompletions(() => completing()?.members() ?? Promise.resolve(null)),
  ].map(whileCompleting);
  return [
    Prec.highest(
      EditorView.domEventHandlers({
        keydown(event, view) {
          if (event.key !== "Escape" || currentCompletions(view.state).length === 0) return false;
          event.stopPropagation();
          return closeCompletion(view);
        },
      }),
    ),
    Prec.highest(keymap.of([{ key: "Tab", run: acceptCompletion }])),
    autocompletion({ override: sources, icons: false, positionInfo: infoPosition }),
  ];
}

/** Moves the cursor to 1-based `line` and `col` and centers it in view. */
function goTo(editor: EditorView, line: number, col = 1) {
  const pos = offsetAt(editor.state.doc, line, col);
  editor.dispatch({ selection: { anchor: pos }, effects: EditorView.scrollIntoView(pos, { y: "center" }) });
}

/** Returns language-specific CodeMirror extensions (gutters/highlighting or line wrapping). */
function languageExtension(language: EditorLanguage): Extension {
  if (language === "text") return [EditorView.lineWrapping];
  if (language === "json") {
    return [
      lineNumbers(),
      highlightActiveLineGutter(),
      lintGutter(),
      bracketMatching(),
      json(),
      syntaxHighlighting(jsonHighlighting),
    ];
  }
  return [
    lineNumbers(),
    highlightActiveLineGutter(),
    lintGutter(),
    indentOnInput(),
    bracketMatching(),
    python(),
    syntaxHighlighting(pythonHighlighting),
  ];
}

export function CodeEditor(props: CodeEditorProps) {
  const { doc, language = "python", docKey, readOnly, diagnostics, label, initialLine, autoFocus } = props;
  const { completion, onChange, onSave, onFormat, ref } = props;
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const [readOnlyCompartment] = useState(() => new Compartment());
  const copyId = useId();
  const completes = language === "python" && !readOnly && completion !== undefined;
  // Keep latest props in a ref for CodeMirror callbacks and editor recreation.
  const given = {
    doc,
    language,
    readOnly,
    completes,
    completion,
    onChange,
    onSave,
    onFormat,
    label,
    initialLine,
    autoFocus,
  };
  const latest = useRef({ ...given, copyId });
  useLayoutEffect(() => {
    latest.current = { ...given, copyId };
  });

  useEffect(() => {
    const now = latest.current;
    const state = EditorState.create({
      doc: now.doc,
      extensions: [
        Prec.highest(
          keymap.of([
            { key: "Mod-Enter", run: () => (latest.current.onSave?.(), true) },
            { key: "Mod-s", run: () => (latest.current.onSave?.(), true) },
            {
              key: "Shift-Alt-f",
              run: () => {
                const format = latest.current.onFormat;
                format?.();
                return format !== undefined;
              },
            },
          ]),
        ),
        languageExtension(now.language),
        history(),
        drawSelection(),
        highlightActiveLine(),
        indentUnit.of("    "),
        EditorState.tabSize.of(4),
        keymap.of([...defaultKeymap, ...historyKeymap, indentWithTab]),
        readOnlyCompartment.of(readOnlyExtension(now.readOnly, now.copyId)),
        now.language === "python"
          ? completionExtension(() => (latest.current.completes ? (latest.current.completion ?? null) : null))
          : [],
        EditorView.contentAttributes.of({ "aria-label": now.label }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) latest.current.onChange?.(update.state.doc.toString());
        }),
        theme,
      ],
    });
    const editor = new EditorView({ state, parent: host.current! });
    view.current = editor;
    if (now.initialLine) goTo(editor, now.initialLine);
    if (now.autoFocus) editor.focus();
    return () => {
      editor.destroy();
      if (view.current === editor) view.current = null;
    };
  }, [docKey, readOnlyCompartment]);

  useEffect(() => {
    view.current?.dispatch({ effects: readOnlyCompartment.reconfigure(readOnlyExtension(readOnly, copyId)) });
  }, [readOnly, readOnlyCompartment, docKey, copyId]);

  // Close any open autocomplete popup when completion becomes unavailable (e.g. read-only).
  useEffect(() => {
    if (!completes && view.current) closeCompletion(view.current);
  }, [completes, docKey]);

  useEffect(() => {
    const editor = view.current;
    if (editor) editor.dispatch(setDiagnostics(editor.state, toCodeMirror(editor.state.doc, diagnostics)));
  }, [diagnostics, docKey]);

  useImperativeHandle(
    ref,
    () => ({
      focus: () => view.current?.focus(),
      goTo: (line: number, col = 1) => {
        const editor = view.current;
        if (!editor) return;
        goTo(editor, line, col);
        editor.focus();
      },
      replace: (text: string) => {
        const editor = view.current;
        if (!editor) return;
        editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: text }, userEvent: "input.replace" });
        editor.focus();
      },
      reformat: (asked: string, formatted: string) => {
        const editor = view.current;
        return editor !== null && applyFormatted(editor, asked, formatted);
      },
      view: () => view.current,
    }),
    [],
  );

  return (
    <>
      <div ref={host} className="code-editor" data-testid="code-editor" />
      {readOnly && (
        <section id={copyId} className="visually-hidden" aria-label={`${label} in full`}>
          <pre>{doc}</pre>
        </section>
      )}
    </>
  );
}
