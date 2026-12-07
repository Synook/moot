// Applies server-formatted verb source (`api.format`) to a CodeMirror view as
// a single isolated undo step. Preserves cursor line/column and scroll position,
// and skips applying if the document changed while formatting was in flight.

import { isolateHistory } from "@codemirror/commands";
import type { EditorView } from "@codemirror/view";

/**
 * Replaces the document in `view` with `formatted` as a single undoable edit if
 * the document still equals `asked`. Returns true if the document matches
 * `formatted` (including when already unchanged), or false if it changed in flight.
 */
export function applyFormatted(view: EditorView, asked: string, formatted: string): boolean {
  const { state } = view;
  if (state.doc.toString() !== asked) return false;
  if (formatted === asked) return true;
  const head = state.selection.main.head;
  const line = state.doc.lineAt(head);
  const next = state.toText(formatted);
  const target = next.line(Math.min(line.number, next.lines));
  let column = Math.min(head - line.from, target.length);
  // Avoid splitting a UTF-16 surrogate pair when clamping the column.
  const before = target.text.charCodeAt(column - 1);
  if (column > 0 && before >= 0xd800 && before <= 0xdbff) column -= 1;
  view.dispatch({
    changes: { from: 0, to: state.doc.length, insert: next },
    selection: { anchor: target.from + column },
    userEvent: "input.format",
    annotations: isolateHistory.of("full"),
  });
  // Take a scroll snapshot after replacing the document so the viewport stays anchored on the next measure.
  view.dispatch({ effects: view.scrollSnapshot() });
  return true;
}
