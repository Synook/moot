// Clickable object reference chip (`#6 The First Room`) that lazily resolves missing object names.
// Renders as a button inside an `OpenObject` context and blurs after touch taps (`blurAfterTap`).

import { createContext, useContext } from "react";
import type { ObjId } from "../../moot";
import { useObjectName } from "../../names";
import { blurAfterTap } from "../../tap";
import styles from "./ObjChip.module.css";

/** Callback context for opening an object in the browser; chips render as buttons when provided. */
export const OpenObject = createContext<((id: ObjId) => void) | null>(null);

interface Props {
  id: ObjId;
  /** Known display name; fetched asynchronously if omitted. */
  name?: string;
  /** Renders a smaller chip that truncates long names (full text stays in the tooltip). */
  compact?: boolean;
}

/** Builds the tooltip string for an object chip (for example, "The First Room (#6)" or "#6"). */
export function chipTitle(id: ObjId, name: string | null | undefined): string {
  if (name === null) return `There is no #${id}`;
  return name === undefined ? `#${id}` : `${name} (#${id})`;
}

export function ObjChip({ id, name, compact = false }: Props) {
  const known = useObjectName(id, name);
  const open = useContext(OpenObject);
  const className = compact ? `${styles.chip} ${styles.compact}` : styles.chip;
  // Remount when the ID or resolved name changes so browsers recompute layout width cleanly.
  const key = `${id} ${known ?? ""}`;
  const content = (
    <>
      <span className={styles.id}>#{id}</span>
      {known && (
        <>
          {" "}
          <span className={styles.name}>{known}</span>
        </>
      )}
    </>
  );
  if (!open || known === null) {
    return (
      <span key={key} className={className} title={chipTitle(id, known)} data-gone={known === null || undefined}>
        {content}
      </span>
    );
  }
  return (
    <button
      key={key}
      type="button"
      className={className}
      title={chipTitle(id, known)}
      onClick={(e) => {
        blurAfterTap(e);
        open(id);
      }}
    >
      {content}
    </button>
  );
}
