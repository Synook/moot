// Collapsible list of object chips (contents, children, features, lock keys, or
// one-per-line room exits). Lists longer than CHIPS_SHOWN fold behind an expand
// toggle; fold state is local to the mounted row.

import { useId, useState, type ReactNode } from "react";
import styles from "../objects/ObjectBrowser.module.css";

/** Maximum chips shown while folded. */
export const CHIPS_SHOWN = 12;

interface Props<T> {
  /** Items to render in order. */
  items: readonly T[];
  /** Render function returning an `<li>` element with a key for each item. */
  children: (item: T) => ReactNode;
  /** Accessible label for the list (for example, "Exits of The First Room"). */
  label?: string;
  /** Render each item on its own line instead of wrapping inline chips. */
  lines?: boolean;
}

export function ChipRow<T>({ items, children, label, lines = false }: Props<T>) {
  const id = useId();
  const [unfolded, setUnfolded] = useState(false);
  const folds = items.length > CHIPS_SHOWN;
  const shown = folds && !unfolded ? items.slice(0, CHIPS_SHOWN) : items;
  const list = (
    <ul id={id} className={lines ? styles.lines : styles.inline} aria-label={label}>
      {shown.map((item) => children(item))}
    </ul>
  );
  if (!folds) return list;
  return (
    <div className={styles.chipRow}>
      {list}
      <button
        type="button"
        className={`link ${styles.fold}`}
        aria-expanded={unfolded}
        aria-controls={id}
        onClick={() => setUnfolded(!unfolded)}
      >
        {unfolded ? "Show fewer" : `… and ${items.length - CHIPS_SHOWN} more`}
      </button>
    </div>
  );
}
