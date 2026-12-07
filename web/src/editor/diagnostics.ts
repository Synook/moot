// Maps server verb diagnostics to CodeMirror lint ranges. Standalone severity
// and count helpers live in `../moot` so VerbEditor can use them before the
// editor chunk loads.

import type { Diagnostic as CmDiagnostic } from "@codemirror/lint";
import type { Text } from "@codemirror/state";
import { severity, type Diagnostic } from "../moot";

/**
 * Returns the UTF-16 offset in `doc` for 1-based `line` and 1-based Unicode
 * code-point `col`, clamped to the document bounds.
 */
export function offsetAt(doc: Text, line: number, col = 1): number {
  const target = doc.line(Math.min(Math.max(Math.floor(line) || 1, 1), doc.lines));
  const text = target.text;
  let offset = 0;
  for (let point = 1; point < col && offset < text.length; point++) {
    offset += (text.codePointAt(offset) ?? 0) > 0xffff ? 2 : 1;
  }
  return target.from + offset;
}

export function toCodeMirror(doc: Text, diagnostics: readonly Diagnostic[]): CmDiagnostic[] {
  return diagnostics.map((d) => {
    const from = offsetAt(doc, d.line, d.col);
    const to = d.end_line ? Math.max(from, offsetAt(doc, d.end_line, d.end_col ?? 1)) : from;
    return {
      from,
      to,
      severity: severity(d.severity),
      message: d.message,
      ...(d.code ? { source: d.code } : {}),
    };
  });
}
