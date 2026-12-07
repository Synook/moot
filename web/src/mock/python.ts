// Mock Python parser helpers: command slot inference, eval, pass-through stubs, checker, and formatter.

import type { Diagnostic, SlotKind } from "../moot";
import type { MockObject } from "./types";

/** Infer command pattern slot kinds from parameter type annotations on the verb's `def` line. */
export function mockSlots(source: string, pattern: string): Record<string, SlotKind> {
  const params = /^def \w+\(([^)]*(?:\([^)]*\)[^)]*)*)\)/m.exec(source)?.[1] ?? "";
  const out: Record<string, SlotKind> = {};
  for (const [, name, rest] of pattern.matchAll(/<(\w+)(\.\.\.)?>/g)) {
    if (name === "this") continue;
    const written = new RegExp(`\\b${name}\\s*:\\s*([^=,]+(?:\\[[^\\]]*\\])?)`).exec(params)?.[1].trim() ?? "";
    const annotation = written
      .replace(/^(['"])(.*)\1$/, "$2")
      .trim()
      .replace(/\s*\|\s*None$/, "");
    if (rest || annotation === "str") out[name] = "text";
    else if (annotation.startsWith("Person")) out[name] = "person";
    else if (annotation.startsWith("Player")) out[name] = "player";
    else if (annotation === "int") out[name] = "number";
    else if (annotation.startsWith("list[")) out[name] = "things";
    else if (annotation.replace(/\s/g, "").includes("Obj|str")) out[name] = "thing or words";
    else if (annotation.startsWith("Re(")) out[name] = "expression";
    else out[name] = "thing";
  }
  return out;
}

/** Return the first line of a verb's docstring, or an empty string. */
export function docLine(source: string): string {
  const doc = source.match(/^def [^\n]*:\n\s*("{3}|'{3})([^\n]*?)(?:\1|\n|$)/);
  return doc ? doc[2].trim() : "";
}

/**
 * Minimal `;` expression evaluator supporting arithmetic, string literals, `player`/`me`/`here`, and their `.name`.
 * Returns syntax errors for unclosed parentheses and `NameError` for unknown identifiers.
 */
export function mockEvaluate(
  code: string,
  { player, room }: { player: MockObject; room: MockObject | null },
): { value: string } | { error: string; syntax: boolean } {
  const text = code.trim();
  const objects: Record<string, MockObject | null> = { player, me: player, here: room };
  const named = text.match(/^(player|me|here)(\.name)?$/);
  if (named) {
    const o = objects[named[1]];
    if (!o) return { value: "None" };
    return { value: named[2] ? `'${o.name}'` : `#${o.id}` };
  }
  const quoted = text.match(/^(["'])([^"'\\]*)\1$/);
  if (quoted) return { value: `'${quoted[2]}'` };
  let depth = 0;
  for (const c of text) {
    depth += c === "(" ? 1 : c === ")" ? -1 : 0;
    if (depth < 0) return { error: "SyntaxError: unmatched ')'", syntax: true };
  }
  if (depth > 0) return { error: "SyntaxError: '(' was never closed", syntax: true };
  if (/^[\d\s+\-*/().]+$/.test(text) && /\d/.test(text)) {
    const value = arithmetic(text);
    if (value === null) return { error: "SyntaxError: invalid syntax", syntax: true };
    if (!Number.isFinite(value)) return { error: "ZeroDivisionError: division by zero", syntax: false };
    return { value: Number.isInteger(value) && /[/.]/.test(text) ? `${value}.0` : String(value) }; // Match Python true division (4 / 2 -> 2.0).
  }
  const name = text.match(/^[A-Za-z_]\w*/)?.[0] ?? text;
  return { error: `NameError: name '${name}' is not defined`, syntax: false };
}

/** Recursive-descent parser for basic arithmetic (`+`, `-`, `*`, `/`, parentheses); returns `null` on syntax error. */
function arithmetic(text: string): number | null {
  const tokens = text.match(/\d+(?:\.\d+)?|[-+*/()]/g) ?? [];
  let at = 0;
  const expr = (): number | null => {
    let left = term();
    while (left !== null && (tokens[at] === "+" || tokens[at] === "-")) {
      const op = tokens[at++];
      const right = term();
      left = right === null ? null : op === "+" ? left + right : left - right;
    }
    return left;
  };
  const term = (): number | null => {
    let left = factor();
    while (left !== null && (tokens[at] === "*" || tokens[at] === "/")) {
      const op = tokens[at++];
      const right = factor();
      left = right === null ? null : op === "*" ? left * right : left / right;
    }
    return left;
  };
  const factor = (): number | null => {
    const token = tokens[at++];
    if (token === "-") {
      const value = factor();
      return value === null ? null : -value;
    }
    if (token === "(") {
      const value = expr();
      return tokens[at++] === ")" ? value : null;
    }
    return token !== undefined && /^\d/.test(token) ? Number(token) : null;
  };
  const value = expr();
  return at === tokens.length ? value : null;
}

/** Yield a diagnostic for each match of `pattern` in `source` with 1-based line/column spans. */
function* find(
  source: string,
  pattern: RegExp,
  make: (match: string) => Omit<Diagnostic, "line" | "col" | "end_line" | "end_col">,
) {
  const lines = source.split("\n");
  for (let i = 0; i < lines.length; i++) {
    for (const m of lines[i].matchAll(pattern)) {
      const col = Array.from(lines[i].slice(0, m.index)).length + 1;
      yield { line: i + 1, col, end_line: i + 1, end_col: col + Array.from(m[0]).length, ...make(m[0]) };
    }
  }
}

/** Split a parameter list on top-level commas outside brackets and quotes. */
function splitParams(text: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let quote = "";
  let part = "";
  for (const ch of text) {
    if (quote) {
      if (ch === quote) quote = "";
    } else if (ch === "'" || ch === '"') quote = ch;
    else if ("([{".includes(ch)) depth++;
    else if (")]}".includes(ch)) depth--;
    else if (ch === "," && depth === 0) {
      out.push(part.trim());
      part = "";
      continue;
    }
    part += ch;
  }
  if (part.trim()) out.push(part.trim());
  return out;
}

/**
 * Generate a pass-through override stub matching `moot.world.editing.pass_through` for single-line `def` signatures.
 * Preserves signature and docstring and delegates via `return inherited(...)`. Returns `null` if `name` is not found.
 */
export function mockPassThrough(source: string, name: string, overridden: string): string | null {
  const lines = source.split("\n");
  let at = -1;
  lines.forEach((line, i) => {
    if (line.startsWith(`def ${name}(`)) at = i;
  });
  const head = at < 0 ? null : lines[at].match(/^def \w+\((.*)\)(\s*->\s*[^:]+)?:\s*$/);
  if (!head) return null;
  const passed: string[] = [];
  let keywords = false;
  splitParams(head[1]).forEach((param) => {
    const bare = param.split(/[:=]/)[0].trim();
    if (bare === "/" || bare === "") return;
    if (bare === "*") {
      keywords = true;
      return;
    }
    if (bare.startsWith("**")) passed.push(bare);
    else if (bare.startsWith("*")) {
      passed.push(bare);
      keywords = true;
    } else passed.push(keywords ? `${bare}=${bare}` : bare);
  });
  const out = [lines[at]];
  const first = lines[at + 1]?.trim() ?? "";
  if (first.startsWith('"""')) {
    // Copy the docstring through its closing triple quotes.
    let i = at + 1;
    out.push(lines[i]);
    if (!(first.length >= 6 && first.endsWith('"""'))) {
      while (i + 1 < lines.length && !lines[i + 1].trim().endsWith('"""')) out.push(lines[++i]);
      if (i + 1 < lines.length) out.push(lines[i + 1]);
    }
  }
  out.push(
    `    # This passes every argument on to ${overridden}, which it overrides.`,
    "    # Write what it does differently before or after the call, or in its place.",
    `    return inherited(${passed.join(", ")})`,
  );
  return out.join("\n") + "\n";
}

/**
 * Mock verb type/syntax checker flagging missing colons, `print()`, sample typos, and `this.<name>()` calls
 * not present in `verbs` (own + inherited).
 */
export function mockCheck(source: string, verbs?: ReadonlySet<string>): Diagnostic[] {
  const calls = verbs
    ? [...find(source, /\bthis\.\w+\(/g, (call) => ({ message: call, severity: "error" }))]
        .map((d) => ({ ...d, name: d.message.slice(5, -1) }))
        .filter((d) => !verbs.has(d.name))
        .map(({ name, ...d }) => ({
          ...d,
          message: `There is no property or verb \`${name}\` on this.`,
          code: "unresolved-attribute",
        }))
    : [];
  return [
    ...calls,
    ...find(source, /\b(notfy|prnt)\b/g, (name) => ({
      message: `Name \`${name}\` used when not defined`,
      severity: "error",
      code: "unresolved-reference",
    })),
    ...find(source, /^def [^:]*$/g, () => ({
      message: "Expected `:` after the parameters",
      severity: "error",
      code: "invalid-syntax",
    })),
    ...find(source, /\bprint\(/g, () => ({
      message: "print() writes nowhere a player sees. Use player.tell().",
      severity: "warning",
      code: "print",
    })),
  ];
}

/** Refusal message when verb source cannot be formatted due to a syntax error. */
export const syntaxError = (line: number) =>
  `Line ${line} has a syntax error, so it can't be formatted. Fix it and try again.`;

/**
 * Mock stand-in for Ruff (`POST /api/format`): trims trailing whitespace, adds spaces after commas, and removes
 * spaces inside brackets. Returns the 1-based line number if a `def` line is missing its colon.
 */
export function mockFormat(source: string): { source: string } | { line: number } {
  const lines = source.split("\n");
  const broken = lines.findIndex((line) => /^def [^:]*$/.test(line));
  if (broken >= 0) return { line: broken + 1 };
  const tidy = (line: string) =>
    line
      .replace(/\s+$/, "")
      .replace(/,(?=\S)/g, ", ")
      .replace(/([([{]) +| +([)\]}])/g, "$1$2");
  return { source: lines.map(tidy).join("\n") };
}

