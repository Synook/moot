// Shared Python syntax highlighting (`pythonHighlighting`) for CodeMirror editors
// and read-only transcript output (`highlightPython`), using CodeMirror's Lezer
// Python parser and adopted stylesheet mounting (`installStyleSheetMount`).

import { pythonLanguage } from "@codemirror/lang-python";
import { HighlightStyle } from "@codemirror/language";
import { highlightCode, tags as t } from "@lezer/highlight";
import type { ReactNode } from "react";
import { StyleModule } from "style-mod";
import { installStyleSheetMount } from "./styles";

installStyleSheetMount();

export const pythonHighlighting = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.definitionKeyword, t.moduleKeyword], color: "var(--code-keyword)" },
  { tag: [t.string, t.special(t.string), t.docString], color: "var(--code-string)" },
  { tag: [t.comment, t.lineComment], color: "var(--code-comment)", fontStyle: "italic" },
  { tag: [t.number, t.bool, t.null], color: "var(--code-number)" },
  {
    tag: [t.function(t.variableName), t.function(t.propertyName), t.function(t.definition(t.variableName))],
    color: "var(--code-function)",
  },
  { tag: [t.className, t.definition(t.className)], color: "var(--code-class)" },
  { tag: [t.self, t.special(t.variableName)], color: "var(--code-self)" },
  { tag: [t.operator, t.punctuation], color: "var(--code-operator)" },
  { tag: t.invalid, color: "var(--error-fg)" },
]);

let mounted = false;

/** Renders Python source as syntax-highlighted React nodes using CodeMirror's parser. */
export function highlightPython(code: string): ReactNode[] {
  if (!mounted && typeof document !== "undefined" && pythonHighlighting.module) {
    StyleModule.mount(document, pythonHighlighting.module);
    mounted = true;
  }
  const out: ReactNode[] = [];
  highlightCode(
    code,
    pythonLanguage.parser.parse(code),
    pythonHighlighting,
    (text, classes) => {
      out.push(
        classes ? (
          <span key={out.length} className={classes}>
            {text}
          </span>
        ) : (
          text
        ),
      );
    },
    () => out.push("\n"),
  );
  return out;
}
