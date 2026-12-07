// Parsing, validation, and display formatting for a player's `pronouns`
// property, matching `moot.core.system`: either a preset name (`she`, `he`,
// `they`, `it`) or five `/`-separated custom forms. Invalid values fall back
// to `they`.

/** Built-in pronoun presets supported by `@pronouns`, each with five forms. */
export const PRONOUN_SETS = {
  she: ["she", "her", "her", "hers", "herself"],
  he: ["he", "him", "his", "his", "himself"],
  they: ["they", "them", "their", "theirs", "themself"],
  it: ["it", "it", "its", "its", "itself"],
} as const;

export type PronounSet = keyof typeof PRONOUN_SETS;
export const SET_NAMES = Object.keys(PRONOUN_SETS) as PronounSet[];

/** Labels for the five custom pronoun form fields, in order. */
export const PRONOUN_FIELDS = ["Subject", "Object", "Possessive", "Possessive noun", "Reflexive"] as const;

/** Short display labels for built-in pronoun sets. */
const SHORT: Record<PronounSet, string> = { she: "she/her", he: "he/him", they: "they/them", it: "it/its" };

/** Maximum length and allowed characters for each custom pronoun form, matching the server. */
export const PRONOUN_LONGEST = 20;
const LETTERS = /^[a-z'-]+$/;

const isSet = (name: string): name is PronounSet => Object.hasOwn(PRONOUN_SETS, name);

/** Parses a `pronouns` value into five forms, or returns null if invalid (matches server `_pronoun_words`). */
export function pronounWords(value: unknown): string[] | null {
  if (typeof value !== "string") return null;
  const parts = value
    .trim()
    .toLowerCase()
    .split("/")
    .map((p) => p.trim());
  if (isSet(parts[0])) {
    const known = PRONOUN_SETS[parts[0]];
    if (parts.length <= 5 && parts.every((p, i) => p === known[i])) return [...known];
  }
  if (parts.length !== 5) return null;
  return parts.every((p) => p && p.length <= PRONOUN_LONGEST && LETTERS.test(p)) ? parts : null;
}

/** Returns the built-in `PronounSet` name for `value`, or null for custom pronouns. */
export function pronounSet(value: unknown): PronounSet | null {
  const words = pronounWords(value) ?? PRONOUN_SETS.they;
  const name = words[0];
  return isSet(name) && PRONOUN_SETS[name].every((w, i) => w === words[i]) ? name : null;
}

/** Formats a `pronouns` value for display ("she/her" for presets, all five forms for custom, "they/them" if invalid). */
export function pronounsLabel(value: unknown): string {
  const set = pronounSet(value);
  return set ? SHORT[set] : (pronounWords(value) ?? PRONOUN_SETS.they).join("/");
}

/** Validates five custom pronoun inputs and returns an error message, or null if valid. */
export function customProblem(words: readonly string[]): string | null {
  const trimmed = words.map((w) => w.trim().toLowerCase());
  const missing = trimmed.findIndex((w) => !w);
  if (missing >= 0) return `Enter all five words. The ${PRONOUN_FIELDS[missing].toLowerCase()} is missing.`;
  const bad = trimmed.find((w) => w.length > PRONOUN_LONGEST || !LETTERS.test(w));
  if (bad !== undefined) {
    return `"${bad}" won't do. Each word is letters, ' and -, at most ${PRONOUN_LONGEST} of them.`;
  }
  return null;
}

/** Normalizes five custom pronoun inputs for storage, collapsing built-in sets to their preset name. */
export function customValue(words: readonly string[]): string {
  const value = words.map((w) => w.trim().toLowerCase()).join("/");
  return pronounSet(value) ?? value;
}
