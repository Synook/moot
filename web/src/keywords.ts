// Python reserved keywords that cannot be used as verb names (since `obj.<kw>()`
// is invalid syntax), plus fallback naming suggestions matching the server.

/** Python reserved keywords (`keyword.kwlist`); soft keywords like `match` are allowed. */
export const PYTHON_KEYWORDS: readonly string[] = [
  "False",
  "None",
  "True",
  "and",
  "as",
  "assert",
  "async",
  "await",
  "break",
  "class",
  "continue",
  "def",
  "del",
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
  "yield",
];

/** Returns whether `name` is a Python reserved keyword. */
export const isKeyword = (name: string): boolean => PYTHON_KEYWORDS.includes(name);

/** Returns a safe fallback verb name and command pattern for keyword `name`. */
export function keywordInstead(name: string): { verb: string; command: string } {
  return { verb: `${name}_it`, command: `${name} <this>` };
}

/** Returns the server-matching validation message for a keyword verb name. */
export function keywordVerbProblem(name: string): string {
  const { verb, command } = keywordInstead(name);
  return `Python keeps ${name} for itself, so a verb can't be named ${name}. Name it ${verb}, and give it the command ${command}.`;
}
