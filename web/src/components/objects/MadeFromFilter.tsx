// Prototype ancestry filter ("Made from" / "Not made from") for the object browser search bar.
// Offers quick buttons for core prototypes looked up on `#0` (`sys`), plus an `ObjectPicker`
// for any object. Displays an active filter chip with a clear button and restores focus to
// the toggle when closed.

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { api, isObjValue, type MadeFrom, type ObjId } from "../../moot";
import { useObjectName } from "../../names";
import { ObjectPicker } from "./Fields";
import { IconButton } from "../common/icons";
import styles from "./ObjectBrowser.module.css";

/** Core prototype property names on `#0` (`sys`), in display order. */
export const COMMON_PROTOTYPES = ["room", "exit", "thing", "player"] as const;

const SYS = 0;

/** Selected ancestry filter, including the cached display name when known. */
export interface MadeFromChoice extends MadeFrom {
  name?: string;
}

/** Formats the active filter chip label (for example, "Made from generic room"). */
export function madeFromLabel(not: boolean | undefined, name: string): string {
  return `${not ? "Not made from" : "Made from"} ${name}`;
}

/**
 * Fetches object IDs for `COMMON_PROTOTYPES` from `#0` (`sys`) once `wanted` becomes true.
 * Returns `null` while loading and skips any missing or unreadable entries.
 */
function useCommonPrototypes(wanted: boolean): ObjId[] | null {
  const [found, setFound] = useState<ObjId[] | null>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (!wanted || asked.current) return;
    asked.current = true;
    api.object(SYS).then(
      (sys) => {
        const value = (name: string) => sys.props.find((p) => p.name === name)?.value;
        setFound(COMMON_PROTOTYPES.map(value).flatMap((v) => (isObjValue(v) ? [v.__obj__] : [])));
      },
      () => setFound([]), // Fall back to the object picker if #0 cannot be read.
    );
  }, [wanted]);
  return found;
}

/** Quick-select pill button for one core prototype. */
function CommonChoice({ id, not, onChoose }: { id: ObjId; not: boolean; onChoose: (c: MadeFromChoice) => void }) {
  const name = useObjectName(id);
  const shown = name ?? `#${id}`;
  return (
    <button
      type="button"
      className="button pill"
      aria-label={madeFromLabel(not, shown)}
      title={not ? `Everything but what is made from ${shown}` : `Only ${shown} and what is made from it`}
      onClick={() => onChoose({ id, name: name ?? undefined, not })}
    >
      {shown}
    </button>
  );
}

interface Props {
  /** Active ancestry filter, or `null` when unfiltered. */
  choice: MadeFromChoice | null;
  /** Called when the user selects a prototype, toggles polarity, or clears the filter. */
  onChoose: (choice: MadeFromChoice | null) => void;
}

/** Filter toggle button, active chip, and collapsible prototype picker panel. */
export function MadeFromFilter({ choice, onChoose }: Props) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [notNext, setNotNext] = useState(false); // Polarity for the next selection when unfiltered.
  const toggle = useRef<HTMLButtonElement | null>(null);
  const common = useCommonPrototypes(open);
  const not = choice ? choice.not === true : notNext;
  const label = choice ? madeFromLabel(choice.not, choice.name ?? `#${choice.id}`) : null;

  /** Applies a filter change, closes the panel, and returns focus to the toggle button. */
  function choose(next: MadeFromChoice | null) {
    onChoose(next);
    setOpen(false);
    toggle.current?.focus();
  }

  function setWay(nextNot: boolean) {
    setNotNext(nextNot);
    if (choice && choice.not !== nextNot) onChoose({ ...choice, not: nextNot });
  }

  function onPanelKeys(e: KeyboardEvent) {
    if (e.key !== "Escape") return;
    e.stopPropagation(); // Close this panel without dismissing the search list.
    setOpen(false);
    toggle.current?.focus();
  }

  return (
    <>
      <button
        ref={toggle}
        type="button"
        className="button pill"
        aria-expanded={open}
        aria-controls={`${id}-panel`}
        aria-describedby={label ? `${id}-chosen` : undefined}
        title="Only what is made from an object, or all else"
        onClick={() => setOpen(!open)}
      >
        Made from…
      </button>
      {label && (
        <span className={styles.madeFromChip}>
          <span id={`${id}-chosen`} className={styles.madeFromText}>
            {label}
          </span>
          <IconButton
            icon="close"
            label={`Clear ${label.charAt(0).toLowerCase()}${label.slice(1)}`}
            title="Show what is made from anything"
            onClick={() => choose(null)}
          />
        </span>
      )}
      <div
        id={`${id}-panel`}
        className={styles.madeFromPanel}
        role="group"
        aria-label="Made from"
        hidden={!open}
        onKeyDown={onPanelKeys}
      >
        <fieldset className={styles.madeFromWay}>
          <legend>Show what is</legend>
          <label>
            <input type="radio" name={`${id}-way`} checked={!not} onChange={() => setWay(false)} />
            made from
          </label>
          <label>
            <input type="radio" name={`${id}-way`} checked={not} onChange={() => setWay(true)} />
            not made from
          </label>
        </fieldset>
        {common && common.length > 0 && (
          <div className={styles.madeFromCommon} role="group" aria-label="The core's prototypes">
            {common.map((proto) => (
              <CommonChoice key={proto} id={proto} not={not} onChoose={choose} />
            ))}
          </div>
        )}
        <div className={styles.moveInto}>
          <label htmlFor={`${id}-other`}>Another object</label>
          <ObjectPicker
            id={`${id}-other`}
            name="what they are made from"
            choice={{ kind: "obj", id: choice?.id ?? null, name: choice?.name }}
            onChange={(d) => d.kind === "obj" && choose(d.id === null ? null : { id: d.id, name: d.name, not })}
          />
        </div>
      </div>
    </>
  );
}
