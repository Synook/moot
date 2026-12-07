// Listbox components rendered below the object browser search input: `GalleryList` (default
// prototype listing, capped at `GALLERY_FIRST` until expanded) and `ResultList` (search hits).
// Keyboard navigation and active-row state are controlled by `ObjectBrowser`.

import type { ReactNode } from "react";
import type { Found, ObjId, Prototype } from "../../moot";
import styles from "./ObjectList.module.css";

/** Number of gallery prototypes shown before clicking "Show all". */
export const GALLERY_FIRST = 12;

/** Formats a prototype's child count for list rows. */
export function madeLabel(children: number): string {
  return children === 0 ? "none made yet" : `${children} made`;
}

/** Extracts the first trimmed line of a description for compact list display. */
export function firstLine(text: string): string {
  return text.trim().split("\n")[0].trim();
}

/** Slices `prototypes` to `GALLERY_FIRST` unless `all` is true. */
export function galleryShown(prototypes: readonly Prototype[], all: boolean): readonly Prototype[] {
  return all ? prototypes : prototypes.slice(0, GALLERY_FIRST);
}

/** Builds a listbox option ID for the search combobox's `aria-activedescendant`. */
export const optionId = (listbox: string, id: ObjId) => `${listbox}-${id}`;

/** Badge indicating that an object is fertile. */
export function FertileMark() {
  return (
    <span className={styles.fertile} title="Fertile. Anyone can make things from it.">
      fertile
    </span>
  );
}

interface ListboxProps {
  /** Listbox element ID referenced by the search combobox's `aria-controls`. */
  id: string;
  /** Index of the highlighted row, or `-1` if none. */
  active: number;
  onChoose: (id: ObjId) => void;
  /** Called when the pointer moves over row `index`. */
  onHover: (index: number) => void;
}

interface Row {
  id: ObjId;
  name: string;
  /** Trailing badges rendered beside the name (fertile mark, child count). */
  marks?: ReactNode;
  /** Secondary single-line summary (description excerpt, location, or owner). */
  line?: ReactNode;
}

/** Renders an accessible listbox of object option rows. */
function Options({
  id: listbox,
  label,
  rows,
  active,
  onChoose,
  onHover,
}: ListboxProps & { label: string; rows: Row[] }) {
  return (
    <ul id={listbox} role="listbox" aria-label={label} className={styles.list}>
      {rows.map((r, i) => {
        const id = optionId(listbox, r.id);
        const about = [r.marks ? `${id}-marks` : "", r.line ? `${id}-line` : ""].filter(Boolean).join(" ");
        return (
          <li
            key={r.id}
            id={id}
            role="option"
            aria-selected={i === active}
            aria-labelledby={`${id}-name`}
            aria-describedby={about || undefined}
            className={styles.row}
            onClick={() => onChoose(r.id)}
            onMouseMove={() => i !== active && onHover(i)}
          >
            <span className={styles.head}>
              <span id={`${id}-name`} className={styles.name}>
                {r.name} <span className={styles.number}>#{r.id}</span>
              </span>
              {r.marks && (
                <span id={`${id}-marks`} className={styles.marks}>
                  {r.marks}
                </span>
              )}
            </span>
            {r.line && (
              <span id={`${id}-line`} className={styles.line}>
                {r.line}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function GalleryList({
  prototypes,
  all,
  onShowAll,
  ...listbox
}: ListboxProps & {
  /** Gallery prototypes, or `null` while loading. */
  prototypes: readonly Prototype[] | null;
  /** Whether all prototypes are shown instead of the initial `GALLERY_FIRST`. */
  all: boolean;
  onShowAll: (all: boolean) => void;
}) {
  const rows = galleryShown(prototypes ?? [], all).map((p) => {
    const line = firstLine(p.description);
    return {
      id: p.id,
      name: p.name,
      marks: (p.fertile || p.children !== undefined) && (
        <>
          {p.fertile && <FertileMark />}
          {p.children !== undefined && (
            <span className={styles.count} title="How many objects have been made from it">
              {madeLabel(p.children)}
            </span>
          )}
        </>
      ),
      line,
    };
  });
  return (
    <>
      <Options {...listbox} label="Prototypes" rows={rows} />
      {prototypes?.length === 0 && <p className="muted">The gallery is empty.</p>}
      {prototypes && prototypes.length > GALLERY_FIRST && (
        <button type="button" className={`link ${styles.more}`} onClick={() => onShowAll(!all)}>
          {all ? "Show fewer" : `Show all ${prototypes.length}`}
        </button>
      )}
    </>
  );
}

export function ResultList({
  results,
  searched,
  failed = false,
  ...listbox
}: ListboxProps & {
  /** Search matches, or `null` while the initial request is in flight. */
  results: readonly Found[] | null;
  /** True when a text query is active (changes the empty-state message). */
  searched: boolean;
  /** Suppresses the "Searching…" message when the search request failed. */
  failed?: boolean;
}) {
  const rows = (results ?? []).map((r) => ({
    id: r.id,
    name: r.name,
    marks: r.fertile && <FertileMark />,
    line: (r.location || r.owner) && (
      <>
        {r.location && <>in {r.location.name}</>}
        {r.location && r.owner && " · "}
        {r.owner && <>owned by {r.owner.name}</>}
      </>
    ),
  }));
  return (
    <>
      <Options {...listbox} label="Objects found" rows={rows} />
      {results === null ? (
        !failed && <p className="muted">Searching…</p>
      ) : (
        results.length === 0 && <p className="muted">{searched ? "Nothing is called that." : "Nothing."}</p>
      )}
    </>
  );
}
