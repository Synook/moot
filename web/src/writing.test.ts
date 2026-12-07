// Static copy checker enforcing the mechanical rules in `docs/writing.md`
// (no semicolons, at most one colon, <= 160 chars, no banned phrases) across
// player-facing client strings and mock server messages using the TypeScript AST.
// Inline code, quoted commands, JSON snippets, URLs, imports, CSS classes, and
// comments are excluded from prose checks.

import ts from "typescript";
import { describe, expect, it } from "vitest";

const GAP = "…"; // Placeholder for dynamic expressions inside template/concatenated strings.
const BANNED = [" say,", ", say", "whatever", "of its own"];
const LONGEST = 160; // Max allowed characters per line.

// -- String extraction from TypeScript/JSX AST -----------------------------------------------------------------------

/** Extracts static text from string/template/concatenation nodes, substituting `GAP` for dynamic spans. */
function textOf(node: ts.Node): string | null {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isTemplateExpression(node))
    return node.head.text + node.templateSpans.map((span) => GAP + span.literal.text).join("");
  if (ts.isParenthesizedExpression(node)) return textOf(node.expression);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const left = textOf(node.left);
    const right = textOf(node.right);
    if (left === null && right === null) return null;
    return (left ?? GAP) + (right ?? GAP);
  }
  return null;
}

/** Collects candidate string-producing AST nodes across ternaries, `&&`, `||`, and `??`. */
function choices(node: ts.Node): ts.Node[] {
  if (textOf(node) !== null) return [node];
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) return choices(node.expression);
  if (ts.isConditionalExpression(node)) return [...choices(node.whenTrue), ...choices(node.whenFalse)];
  if (ts.isBinaryExpression(node)) {
    const op = node.operatorToken.kind;
    if (op === ts.SyntaxKind.AmpersandAmpersandToken) return choices(node.right);
    if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken)
      return [...choices(node.left), ...choices(node.right)];
  }
  return [];
}

/** Returns whether `text` contains at least two multi-letter words separated by whitespace. */
function prose(text: string): boolean {
  return /\S\s+\S/.test(text) && (text.match(/[A-Za-z']{2,}/g) ?? []).length >= 2;
}

/** Returns whether `text` looks like a complete prose sentence. */
function sentence(text: string): boolean {
  const t = text.trim();
  return prose(t) && (/^[A-Z]/.test(t) || t.startsWith(GAP) || t.startsWith("#")) && /[.?!…]$/.test(t);
}

/** Returns whether `text` is a URL, path, or asset filename rather than player-facing prose. */
function address(text: string): boolean {
  return /^(\/|\.\/|#?[\w-]+:\/\/|mailto:)/.test(text.trim()) || /^[\w./-]*\.(css|js|ts|tsx|json|svg)$/.test(text);
}

/** JSX attributes containing user-visible copy. */
const READ_ATTRIBUTES = new Set(["title", "aria-label", "placeholder", "label", "alt", "valueText"]);
/** JSX attributes containing non-prose identifiers, classes, or URLs (skipped along with their values). */
const SKIPPED_ATTRIBUTES =
  /^(className|key|id|htmlFor|href|src|role|type|autoComplete|inputMode|name|rel|target|ref|style|data-.*|aria-(describedby|labelledby|controls|owns|activedescendant|live|current))$/;

/** Function/constructor names whose string arguments represent player-facing messages. */
const MESSAGE_CALL =
  /^(Error|ApiError|NetworkError|Refusal|refuse|say|tell|alert|confirm|set\w*(Error|Problem|Problems|Status|Refused|Note|Notice|Said|Message|Hint|Saved|Done|Text|Errors))$/;
/** Object property keys containing player-facing copy. */
const MESSAGE_PROPERTY = /^(text|message|error|hint|label|title|description|summary|placeholder|note|help|problem)$/;

/** Returns the unqualified function or method name of a call or `new` expression. */
function called(node: ts.CallExpression | ts.NewExpression): string {
  const callee = node.expression;
  if (ts.isIdentifier(callee)) return callee.text;
  if (ts.isPropertyAccessExpression(callee)) return callee.name.text;
  return "";
}

/** Inline HTML tags merged into surrounding JSX prose, plus code tags wrapped in backticks. */
const INLINE = new Set(["a", "abbr", "b", "cite", "em", "i", "mark", "q", "s", "small", "span", "strong", "sub", "sup", "time", "u", "var"]); // prettier-ignore
const CODE_TAGS = new Set(["code", "kbd", "samp"]);
/** Inline custom components substituted with `GAP` when joining surrounding JSX text. */
const INLINE_COMPONENTS = new Set(["ObjChip", "TermsLink", "Kbd"]);

type Child = ts.JsxChild;
const tagOf = (el: ts.JsxElement | ts.JsxSelfClosingElement) =>
  (ts.isJsxElement(el) ? el.openingElement.tagName : el.tagName).getText();

/** Normalizes JSX text whitespace to match React's rendering behavior. */
function jsxText(raw: string): string {
  const lines = raw.split(/\r?\n/);
  return lines
    .map((line, i) => {
      let l = line.replace(/\t/g, " ");
      if (i > 0) l = l.replace(/^\s+/, "");
      if (i < lines.length - 1) l = l.replace(/\s+$/, "");
      return l;
    })
    .filter((l) => l !== "")
    .join(" ");
}

/** HTML entity map decoded in JSX text and attribute values. */
const ENTITIES: Record<string, string> = {
  amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", rsquo: "’", lsquo: "‘", ldquo: "“", rdquo: "”",
  hellip: "…", mdash: "—", ndash: "–", times: "×", middot: "·", bull: "•", larr: "←", rarr: "→", uarr: "↑",
  darr: "↓", harr: "↔", copy: "©", thinsp: " ",
}; // prettier-ignore

function entities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (whole, name: string) => {
    if (name.startsWith("#x") || name.startsWith("#X")) return String.fromCodePoint(parseInt(name.slice(2), 16));
    if (name.startsWith("#")) return String.fromCodePoint(Number(name.slice(1)));
    return ENTITIES[name] ?? whole;
  });
}

/** Extracts the docstring from a mock Python verb source string (ignoring code). */
function docstring(source: string): string {
  const doc = /"""([\s\S]*?)"""/.exec(source);
  return doc ? doc[1].trim() : "";
}

/** Returns whether a JSX child continues the surrounding inline prose rather than breaking blocks. */
function inline(child: Child): boolean {
  if (ts.isJsxText(child) || ts.isJsxExpression(child)) return true;
  if (ts.isJsxElement(child) || ts.isJsxSelfClosingElement(child)) {
    const tag = tagOf(child);
    if (tag === "br") return false;
    return INLINE.has(tag) || CODE_TAGS.has(tag) || INLINE_COMPONENTS.has(tag);
  }
  return false;
}

/** Joins contiguous inline JSX children into prose runs, wrapping code tags in backticks. */
function runs(children: ts.NodeArray<Child>): string[] {
  const out: string[] = [];
  let run = "";
  let worded = false; // Tracks whether the run contains static source text rather than only gaps.
  const end = () => {
    const text = run.replace(/\s+/g, " ").trim();
    if (worded && text) out.push(text);
    run = "";
    worded = false;
  };
  const add = (child: Child, code: boolean) => {
    if (ts.isJsxText(child)) {
      const text = entities(jsxText(child.text));
      if (/\S/.test(text)) worded = true;
      run += text;
    } else if (ts.isJsxExpression(child)) {
      if (!child.expression) return; // JSX comment (`{/* ... */}`).
      const text = textOf(child.expression);
      if (text !== null && /\S/.test(text)) worded = true;
      run += text ?? GAP;
    } else if (ts.isJsxElement(child) || ts.isJsxSelfClosingElement(child)) {
      const tag = tagOf(child);
      if (ts.isJsxSelfClosingElement(child)) {
        run += INLINE_COMPONENTS.has(tag) ? GAP : "";
        return;
      }
      const isCode = code || CODE_TAGS.has(tag);
      if (isCode && !code) run += "`";
      for (const c of child.children) each(c, isCode);
      if (isCode && !code) run += "`";
    }
  };
  const each = (child: Child, code: boolean) => (inline(child) ? add(child, code) : end());
  for (const child of children) each(child, false);
  end();
  return out;
}

interface Found {
  where: string;
  text: string;
}

/** Extracts all player-facing strings and their `file:line` locations from TypeScript/JSX source. */
function stringsIn(file: string, text: string): Found[] {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: Found[] = [];
  const counted = new Set<ts.Node>();
  const at = (node: ts.Node) => `${file}:${source.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
  const take = (node: ts.Node, always: boolean) => {
    for (const choice of choices(node)) {
      if (counted.has(choice)) continue;
      let text = textOf(choice)!;
      if (ts.isJsxAttribute(choice.parent)) text = entities(text);
      if (/^def \w+\(/.test(text)) text = docstring(text); // Check only docstrings on mock Python verb sources.
      if (address(text)) continue;
      if (always ? prose(text) || /[A-Za-z]{2,}/.test(text) : sentence(text)) {
        counted.add(choice);
        found.push({ where: at(choice), text });
      }
    }
  };
  /** Returns whether a JSX element is inline inside a parent JSX element/fragment and already merged into its run. */
  const inSentence = (node: ts.JsxElement) =>
    (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent)) && inline(node);

  const visit = (node: ts.Node): void => {
    // Skip non-prose nodes: module specifiers, bracket keys, regex literals, and console calls.
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) return;
    if (ts.isElementAccessExpression(node)) return visit(node.expression);
    if (ts.isRegularExpressionLiteral(node)) return;
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const target = node.expression.expression;
      if (ts.isIdentifier(target) && target.text === "console") return;
    }
    if (ts.isJsxAttribute(node)) {
      const name = node.name.getText();
      if (SKIPPED_ATTRIBUTES.test(name)) return;
      if (READ_ATTRIBUTES.has(name) && node.initializer) {
        const value = ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer;
        if (value) take(value, true);
      }
    }
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      if (!(ts.isJsxElement(node) && inSentence(node)))
        for (const text of runs(node.children)) found.push({ where: at(node), text });
      for (const child of node.children)
        if (ts.isJsxExpression(child) && child.expression) take(child.expression, true);
    }
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      if (MESSAGE_CALL.test(called(node)))
        for (const arg of node.arguments ?? []) {
          take(arg, true);
          if (ts.isObjectLiteralExpression(arg)) takeProperties(arg);
        }
    }
    if (ts.isObjectLiteralExpression(node)) takeProperties(node);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && /^[A-Z][A-Z0-9_]+$/.test(node.name.text)) {
      // Check SCREAMING_SNAKE_CASE string constants and string lookup tables.
      let value = node.initializer;
      while (
        value &&
        (ts.isAsExpression(value) || ts.isSatisfiesExpression(value) || ts.isParenthesizedExpression(value))
      )
        value = value.expression;
      if (value && ts.isObjectLiteralExpression(value)) {
        for (const property of value.properties)
          if (ts.isPropertyAssignment(property)) take(property.initializer, true);
      } else if (value && ts.isArrayLiteralExpression(value)) {
        for (const element of value.elements) take(element, true);
      } else if (value) take(value, true);
    }
    if (ts.isReturnStatement(node) && node.expression) {
      const fn = ts.findAncestor(node, ts.isFunctionLike);
      const name = fn && "name" in fn && fn.name && ts.isIdentifier(fn.name) ? fn.name.text : "";
      if (/(Text|Label|Refusal|Rule|Hint|Message|Title|Said|Why)$/.test(name)) take(node.expression, true);
    }
    if (textOf(node) !== null) take(node, false);
    ts.forEachChild(node, visit);
  };
  const takeProperties = (object: ts.ObjectLiteralExpression) => {
    for (const property of object.properties)
      if (ts.isPropertyAssignment(property) && MESSAGE_PROPERTY.test(property.name.getText().replace(/["']/g, "")))
        take(property.initializer, true);
  };
  visit(source);
  // Deduplicate identical strings extracted both as a JSX run and as a string expression on the same line.
  const seen = new Set<string>();
  return found.filter((f) => {
    const key = `${f.where}\n${f.text}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

// Patterns stripped as non-prose code before punctuation checks (JSON shapes, quoted tokens, backticks, URLs).
const CODE = /\{[^{}]*\}|"[^"]*"|“[^”]*”|'[^'\s]*'|`[^`]*`|\w+:\/\/\S+/g;

function proseOnly(text: string): string {
  let was = "";
  while (was !== text) {
    was = text;
    text = text.replace(CODE, " ");
  }
  return text;
}

/** Returns all `docs/writing.md` mechanical rule violations found across lines of `text`. */
function problems(text: string): string[] {
  const found: string[] = [];
  for (const line of text.split("\n")) {
    const plain = proseOnly(line);
    if (plain.includes(";")) found.push("a semicolon");
    if ((plain.match(/:/g) ?? []).length > 1) found.push("more than one colon");
    if (line.length > LONGEST) found.push(`${line.length} characters, over ${LONGEST}`);
    const lowered = line.toLowerCase();
    for (const phrase of BANNED) if (lowered.includes(phrase)) found.push(`'${phrase.replace(/^[ ,]+|[ ,]+$/g, "")}'`);
  }
  return found;
}

// -- Source file discovery -------------------------------------------------------------------------------------------

interface Fs {
  readFileSync: (path: string, encoding: "utf8") => string;
  readdirSync: (path: string, options?: { recursive?: boolean }) => string[];
}
const fsName = "node:fs"; // Dynamic string avoids requiring @types/node in browser tsconfig.
const fs = (await import(/* @vite-ignore */ fsName)) as Fs;
const here = (import.meta as unknown as { dirname: string }).dirname; // web/src

/** Non-test TypeScript files under `web/src/<dir>`, recursively. */
function sourcesUnder(dir: string): string[] {
  const root = dir ? `${here}/${dir}` : here;
  return fs
    .readdirSync(root, { recursive: true })
    .map((name) => name.replaceAll("\\", "/"))
    .filter((name) => /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name))
    .sort()
    .map((name) => (dir ? `${dir}/${name}` : name));
}

/** All client sources a player reads from (excluding tests, test helpers, and the mock server). */
function clientSources(): string[] {
  return sourcesUnder("").filter((path) => !path.startsWith("mock/") && !path.startsWith("test/"));
}

function read(path: string): Found[] {
  return stringsIn(path, fs.readFileSync(`${here}/${path}`, "utf8"));
}

const clientStrings = () => clientSources().flatMap(read);
const mockStrings = () => sourcesUnder("mock").flatMap(read);

// Explicit allowlist of strings intentionally exempted from the mechanical rules, mapped to rationale.
const ALLOWED: Record<string, string> = {};

function refused(found: Found[]): string[] {
  return found
    .filter((f) => problems(f.text).length > 0 && !(f.text in ALLOWED))
    .map((f) => `${f.where}: ${JSON.stringify(f.text)}: ${problems(f.text).join(", ")}`);
}

// -- Tests -----------------------------------------------------------------------------------------------------------

describe("Reading strings from source", () => {
  const read = (source: string) => stringsIn("x.tsx", source).map((f) => f.text);

  it("reads a string whole as its pieces join it, with a gap for each not written out", () => {
    expect(read("throw new Error(`You can't lock ${name}. It is not yours.`);")).toEqual([
      "You can't lock …. It is not yours.",
    ]);
    expect(read('setStatus({ text: "Saved " + count + " verbs", tone: "ok" });')).toEqual(["Saved … verbs"]);
    expect(read('const NOTE = "Not a sentence but a name"; const key = "not read";')).toEqual([
      "Not a sentence but a name",
    ]);
    expect(read('const s = "A sentence anywhere is read."; const t = "not one";')).toEqual([
      "A sentence anywhere is read.",
    ]);
  });

  it("reads JSX text joined across inline elements, and the attributes and children a player reads", () => {
    expect(read("const a = <p>\n  Log in with <b>a passkey</b>,{' '}\n  or <ObjChip id={1} /> here.\n</p>;")).toEqual([
      "Log in with a passkey, or … here.",
    ]);
    expect(read('const a = <div><h2>Title</h2><p>Body text.</p><button title="Does it">Go</button></div>;')).toEqual([
      "Title",
      "Body text.",
      "Go",
      "Does it",
    ]);
    expect(read('const a = <p>{busy ? "Saving…" : "Save the verb"}{ok && "All done"}</p>;')).toEqual([
      "Saving…",
      "Save the verb",
      "All done",
    ]);
    expect(read("const a = <p>Type <code>@dig north; @dig south</code> to dig.</p>;")).toEqual([
      "Type `@dig north; @dig south` to dig.",
    ]);
  });

  it("skips imports, class names, keys, addresses, data values and comments", () => {
    const source = [
      'import x from "./A sentence.";',
      "// A comment is no message.",
      'const a = <a className="a b c" key="k k" href="/guide/a b" data-tone="no such thing">Guide</a>;',
      'const u = "https://example.com/A sentence.";',
    ].join("\n");
    expect(read(source)).toEqual(["Guide"]);
  });

  it("refuses what the sheet's rules refuse, and leaves code alone", () => {
    expect(problems("Its name: the device's, say")).toEqual(["'say'"]);
    expect(problems("A list: this; or that: the other")).toEqual(["a semicolon", "more than one colon"]);
    expect(problems('Send {"to": id}, or {"to": null} for nowhere.')).toEqual([]);
    expect(problems("Try: `@dig north: south; east`")).toEqual([]);
    expect(problems("x".repeat(161))).toEqual(["161 characters, over 160"]);
    expect(problems("Whatever it is, of its own.")).toEqual(["'whatever'", "'of its own'"]);
  });
});

describe("The client says what it says by the style sheet", () => {
  it("in every string a player reads from it", () => {
    const found = clientStrings();
    const texts = found.map((f) => f.text);
    expect(texts).toContain("Log in");
    // Spot-check copy extracted from CommandLine, Help link title, and read-only CodeEditor labels.
    expect(texts).toEqual(
      expect.arrayContaining([
        "This line is too long. The most is … characters.",
        "Not sent. This line has … characters, and the most is ….",
        "Open the guides in another tab",
        "… in full",
      ]),
    );
    expect(found.length).toBeGreaterThan(500);
    expect(refused(found)).toEqual([]);
  });

  it("in every message of the mock's server", () => {
    const found = mockStrings();
    expect(found.length).toBeGreaterThan(150);
    expect(refused(found)).toEqual([]);
  });

  it("keeps an allowed string only while the client or the mock says it", () => {
    const said = new Set([...clientStrings(), ...mockStrings()].map((f) => f.text));
    expect(Object.keys(ALLOWED).filter((text) => !said.has(text))).toEqual([]);
  });
});
