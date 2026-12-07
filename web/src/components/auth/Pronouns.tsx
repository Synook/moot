// AccountMenu pronoun selector backed by the player's `pronouns` object
// property. Supports standard sets (she, he, they, it) or custom 5-form input;
// renders nothing if the property is missing or unreadable.

import { useEffect, useId, useState, type FormEvent } from "react";
import { api, errorText, type ObjId } from "../../moot";
import {
  customProblem,
  customValue,
  PRONOUN_FIELDS,
  PRONOUN_SETS,
  pronounSet,
  pronounsLabel,
  pronounWords,
  SET_NAMES,
  type PronounSet,
} from "../../pronouns";
import styles from "./AccountMenu.module.css";

/** Player object property storing pronoun settings. */
export const PRONOUNS = "pronouns";

interface Props {
  player: ObjId;
  /** Report saved changes in the parent menu's status notice. */
  onSaid: (text: string, tone: "ok" | "error") => void;
}

type Choice = PronounSet | "own";

export function PronounsEntry({ player, onSaid }: Props) {
  const id = useId();
  const [value, setValue] = useState<string | null | undefined>(undefined); // undefined while loading; null when unavailable
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState<Choice>("they");
  const [own, setOwn] = useState<string[]>(["", "", "", "", ""]);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api.prop(player, PRONOUNS).then(
      (p) => !cancelled && setValue(p.readable && typeof p.value === "string" ? p.value : null),
      () => !cancelled && setValue(null), // hide chooser if server or player lacks the property
    );
    return () => {
      cancelled = true;
    };
  }, [player]);

  if (typeof value !== "string") return null;

  function start() {
    const set = pronounSet(value);
    setChoice(set ?? "own");
    setOwn([...(pronounWords(value) ?? PRONOUN_SETS.they)]);
    setProblem(null);
    setOpen((o) => !o);
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (choice === "own") {
      const wrong = customProblem(own);
      if (wrong) {
        setProblem(wrong);
        return;
      }
    }
    const next = choice === "own" ? customValue(own) : choice;
    setBusy(true);
    setProblem(null);
    try {
      const saved = await api.setProp(player, PRONOUNS, next);
      const now = typeof saved?.value === "string" ? saved.value : next;
      setValue(now);
      setOpen(false);
      onSaid(`Your pronouns are ${pronounsLabel(now)} now.`, "ok");
    } catch (error) {
      setProblem(`Not changed: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={styles.pronouns}>
      <button
        type="button"
        className={`link ${styles.pronounsToggle}`}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        title="The pronouns messages use for you, which @pronouns sets too"
        onClick={start}
      >
        Pronouns: {pronounsLabel(value)}
      </button>
      {open && (
        <form id={id} className={styles.password} aria-label="Pronouns" onSubmit={(e) => void save(e)}>
          <fieldset className={styles.choices}>
            <legend>Messages about you say</legend>
            {SET_NAMES.map((set) => (
              <label key={set}>
                <input
                  type="radio"
                  name={`${id}-set`}
                  checked={choice === set}
                  onChange={() => setChoice(set)}
                />
                {pronounsLabel(set)}
              </label>
            ))}
            <label>
              <input type="radio" name={`${id}-set`} checked={choice === "own"} onChange={() => setChoice("own")} />
              Five of your own
            </label>
          </fieldset>
          {choice === "own" &&
            PRONOUN_FIELDS.map((field, i) => (
              <span key={field} className={styles.word}>
                <label htmlFor={`${id}-${i}`}>
                  {field} <span className={styles.hint}>({PRONOUN_SETS.they[i]})</span>
                </label>
                <input
                  id={`${id}-${i}`}
                  className="field"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  maxLength={20}
                  value={own[i]}
                  onChange={(e) => setOwn((words) => words.map((w, j) => (j === i ? e.target.value : w)))}
                />
              </span>
            ))}
          {problem && (
            <p className="problem" role="alert">
              {problem}
            </p>
          )}
          <span className={styles.buttons}>
            <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
              Save pronouns
            </button>
            <button type="button" className="button" disabled={busy} onClick={() => setOpen(false)}>
              Cancel
            </button>
          </span>
        </form>
      )}
    </div>
  );
}
