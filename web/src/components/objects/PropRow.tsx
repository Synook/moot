// Property table row, inline editor, gallery status note, and row action helpers.

import { useEffect, useState, type ReactNode } from "react";
import { api, DECLARATIONS, type ObjId, type PropInfo, type Value } from "../../moot";
import { IconButton } from "../common/icons";
import { MoreMenu } from "../common/MoreMenu";
import { declarationsSummary, declaredTypeOf, type Declaring } from "./DeclarationsEditor";
import { ObjChip } from "./ObjChip";
import type { TextRequest } from "./ObjectBrowser";
import styles from "./ObjectBrowser.module.css";
import { PermsEditor, PermsLabel } from "./Perms";
import { isLongText, kindOf, ValueEditor, ValueView } from "./ValueEditor";

/** Property name that lists a fertile object in the gallery when set to `true` on the object itself. */
export const GALLERY_PROP = "gallery";

/**
 * Builds the explanatory note under `gallery`.
 * Only an object's own `gallery` value counts (not an inherited one); `own` is `null` if unknown.
 */
export function galleryNote(value: Value | undefined, fertile: boolean, own: boolean | null): string {
  const what = "A fertile object with gallery true appears in the gallery.";
  if (value !== true) return what;
  if (own === null) return `${what} Only its own value counts.`;
  if (!own) {
    return fertile
      ? `${what} This one inherits true, which doesn't count. Set it to true here to offer it.`
      : `${what} This one inherits true, which doesn't count. To offer it, set it to true here and make it fertile.`;
  }
  return fertile
    ? `${what} This one does.`
    : `${what} This one is not fertile, so only its owner and wizards find it there.`;
}

/**
 * Displays gallery eligibility status beneath the `gallery` property.
 * Queries `api.gallery()` when `value === true` and the viewer can create from the object to
 * distinguish an own value from an inherited one, re-checking whenever `prop` refreshes.
 */
export function GalleryNote({
  objectId,
  prop,
  value,
  fertile,
  creatable,
}: {
  objectId: ObjId;
  prop: PropInfo;
  value: Value | undefined;
  fertile: boolean;
  creatable: boolean;
}) {
  const [own, setOwn] = useState<{ for: PropInfo; own: boolean } | null>(null);
  const asks = value === true && creatable;
  useEffect(() => {
    if (!asks) return;
    let cancelled = false;
    api.gallery().then(
      (found) => {
        if (!cancelled) setOwn({ for: prop, own: found.some((p) => p.id === objectId) });
      },
      () => undefined, // Fall back to the generic rule when the gallery request fails.
    );
    return () => {
      cancelled = true;
    };
  }, [asks, objectId, prop]);
  const known = asks && own !== null && own.for === prop ? own.own : null;
  return <p className={styles.propNote}>{galleryNote(value, fertile, known)}</p>;
}

/** Fixed action columns for property rows, in display order: edit, open in editor, and overflow menu. */
export const ROW_ACTIONS = ["edit", "open", "more"] as const;
export type RowAction = (typeof ROW_ACTIONS)[number];

/** Capabilities governing which action buttons a property row renders. */
interface RowContext {
  /** Whether an editor pane callback is available. */
  pane: boolean;
  /** Whether the property is managed elsewhere (for example, a room's `exits`). */
  fixed: boolean;
  /** Whether the viewer can declare this property for settings forms. */
  declarable: boolean;
}

/** Returns how a property opens in the editor pane (`"text"` or `"json"`), or `null` if unsupported. */
function paneKindOf(prop: PropInfo, { pane, fixed }: RowContext): "text" | "json" | null {
  if (!pane || fixed || !prop.readable) return null;
  const kind = kindOf(prop.value ?? null);
  return kind === "string" ? "text" : kind === "list" || kind === "dict" ? "json" : null;
}

/** Determines which row actions (`edit`, `open`, `more`) apply to `prop`; unreadable properties have none. */
export function rowActions(prop: PropInfo, context: RowContext): Record<RowAction, boolean> {
  const readable = prop.readable;
  return {
    edit: readable && prop.writable && !context.fixed,
    open: paneKindOf(prop, context) !== null,
    more: readable && context.declarable && !context.fixed,
  };
}

export function PropRow({
  objectId,
  prop,
  fertile,
  creatable,
  canChangePerms,
  onSaved,
  onOpenText,
  onDeclare,
  onEditDeclarations,
  below,
  fixed,
  slots = ROW_ACTIONS,
}: {
  objectId: ObjId;
  prop: PropInfo;
  /** Whether the object is fertile (used by `GalleryNote`). */
  fertile: boolean;
  /** Whether the viewer can create from this object (used by `GalleryNote`). */
  creatable: boolean;
  canChangePerms: boolean;
  onSaved: () => void;
  onOpenText?: (request: TextRequest) => void;
  /** Opens `DeclarationsEditor` seeded with this property. */
  onDeclare?: (declaring: Declaring) => void;
  /** Custom edit handler for `declarations` (opens `DeclarationsEditor` instead of `ValueEditor`). */
  onEditDeclarations?: () => void;
  /** Optional full-width content rendered in an extra row below (for example, `DeclarationsEditor`). */
  below?: ReactNode;
  /** Explanatory note for properties managed elsewhere (disables edit/open actions). */
  fixed?: string;
  /** Action columns active in this table, keeping icons vertically aligned across rows. */
  slots?: readonly RowAction[];
}) {
  const [editing, setEditing] = useState(false);
  const [editingPerms, setEditingPerms] = useState(false);
  const value = prop.readable ? (prop.value ?? null) : undefined;
  const kind = value === undefined ? null : kindOf(value);
  const where = { pane: onOpenText !== undefined, fixed: fixed !== undefined, declarable: onDeclare !== undefined };
  const paneKind = paneKindOf(prop, where);
  const has = rowActions(prop, where);
  const writable = prop.writable && fixed === undefined;
  // Multi-line or long strings open in the editor pane by default; other values edit inline.
  const inPane = paneKind === "text" && isLongText(value);
  const openPane = () =>
    onOpenText?.({ object: objectId, prop: prop.name, ...(paneKind === "json" ? { json: true } : {}) });
  // Lists and dicts edit row-by-row in a full-width row beneath the current value.
  const wide = kind === "list" || kind === "dict";
  const editor = editing && value !== undefined && (
    <ValueEditor
      name={prop.name}
      value={value}
      onSave={async (next) => {
        await api.setProp(objectId, prop.name, next);
        setEditing(false);
        onSaved();
      }}
      onCancel={() => setEditing(false)}
    />
  );

  const inherited = prop.defined_on !== objectId;
  const open = Boolean((editor && wide) || below); // True when a full-width editor is open below this row.
  // Row action icons aligned to `slots`. Long text opens in the editor pane by default, with inline edit secondary.
  const actions: Record<RowAction, ReactNode> = {
    edit: has.edit &&
      (inPane ? (
        <IconButton
          icon="edit"
          label={`Edit ${prop.name} here`}
          title="Edit it here, in place"
          onClick={() => setEditing(true)}
        />
      ) : (
        <IconButton
          icon="edit"
          label={`Edit ${prop.name}`}
          title={onEditDeclarations ? "Edit what it declares" : "Edit it here"}
          onClick={onEditDeclarations ?? (() => setEditing(true))}
        />
      )),
    open: has.open && (
      <IconButton
        icon="open"
        label={inPane ? `${writable ? "Edit" : "Read"} ${prop.name}` : `Open ${prop.name} in the editor`}
        title={paneKind === "json" ? "Open it in the editor, as JSON" : "Open it in the editor"}
        onClick={openPane}
      />
    ),
    // Overflow menu for less frequent actions ("Declare").
    more: has.more && onDeclare && value !== undefined && (
      <MoreMenu
        label={`More for ${prop.name}`}
        title={`More for ${prop.name}: Declare`}
        group={`More for ${prop.name}`}
      >
        {(close) => (
          <button
            type="button"
            className="menu-item"
            aria-label={`Declare ${prop.name}`}
            title="Declare its type and what it is for, so a form offers it"
            onClick={() => {
              close();
              onDeclare({ name: prop.name, type: declaredTypeOf(value) });
            }}
          >
            Declare
          </button>
        )}
      </MoreMenu>
    ),
  };

  return (
    <>
      <tr data-open={open || editingPerms || undefined}>
        <th scope="row">
          {/* Property name followed by an inheritance chip that wraps below on narrow panes. */}
          <span className={styles.propName}>
            <code title={inherited ? `${prop.name}, from #${prop.defined_on}` : undefined}>{prop.name}</code>
            {inherited && (
              <span className={styles.inherited}>
                {" "}
                <span className={styles.from}>from </span>
                <ObjChip id={prop.defined_on} compact />
              </span>
            )}
          </span>
        </th>
        <td className={styles.value}>
          {editor && !wide ? (
            editor
          ) : (
            <div className={styles.valueRow}>
              {value === undefined ? (
                <span className="muted">unreadable</span>
              ) : (
                <div className={styles.valueText} data-kind={kind}>
                  {/* Summarize `declarations` as name-to-type pairs; full details live in DeclarationsEditor. */}
                  <ValueView value={prop.name === DECLARATIONS ? declarationsSummary(value) : value} />
                </div>
              )}
              {/* Action slots stay in fixed order with empty placeholders so icons align in columns across rows. */}
              {!open && ROW_ACTIONS.some((a) => has[a]) && (
                <span className={styles.valueLinks}>
                  {ROW_ACTIONS.filter((a) => has[a] || slots.includes(a)).map((slot) => (
                    <span key={slot} className={styles.slot} data-action={slot}>
                      {actions[slot] || null}
                    </span>
                  ))}
                </span>
              )}
            </div>
          )}
          {prop.name === GALLERY_PROP && (
            <GalleryNote objectId={objectId} prop={prop} value={value} fertile={fertile} creatable={creatable} />
          )}
          {fixed && <p className={styles.propNote}>{fixed}</p>}
        </td>
        <td className={styles.perms} title={`Owner ${prop.owner.name} (#${prop.owner.id})`}>
          <PermsLabel
            subject={prop.name}
            perms={prop.perms}
            canChange={canChangePerms}
            open={editingPerms}
            onToggle={() => setEditingPerms((open) => !open)}
          />
        </td>
      </tr>
      {((editor && wide) || below) && (
        <tr className={styles.editRow}>
          <td colSpan={3}>{(wide && editor) || below}</td>
        </tr>
      )}
      {editingPerms && (
        <tr className={styles.permsRow}>
          <td colSpan={3}>
            <PermsEditor
              kind="prop"
              subject={prop.name}
              perms={prop.perms}
              onSave={async (perms) => {
                await api.setProp(objectId, prop.name, prop.value ?? null, perms);
                onSaved();
              }}
              onClose={() => setEditingPerms(false)}
            />
          </td>
        </tr>
      )}
    </>
  );
}
