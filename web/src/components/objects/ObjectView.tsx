// Single-object inspector view: facts, movement, exits, features, settings, properties, and verbs.

import { useId, useRef, useState, type FormEvent } from "react";
import {
  api,
  CORE_LOCKED,
  DECLARATIONS,
  errorText,
  isDeclarableName,
  isExit,
  isObjValue,
  verbsByName,
  type Connection,
  type ObjectInfo,
  type ObjId,
  type PropInfo,
  type Ref,
} from "../../moot";
import { ChipRow } from "../common/ChipRow";
import { Icon, IconButton } from "../common/icons";
import { MoreMenu } from "../common/MoreMenu";
import { schedulesOn } from "../editor/ScheduleControl";
import { AddProp, AddVerb } from "./AddForms";
import { DeclarationsEditor, type Declaring } from "./DeclarationsEditor";
import { DeclaredForm, declaredProps, type JustAdded } from "./DeclaredForm";
import { ObjectPicker, type Draft } from "./Fields";
import { ObjChip } from "./ObjChip";
import type { TextRequest, VerbRequest } from "./ObjectBrowser";
import styles from "./ObjectBrowser.module.css";
import {
  EXITS,
  EXITS_HINT,
  ExitsSection,
  FEATURES,
  FeaturesSection,
  KEY,
  LockLine,
  OwnerForm,
  ParentForm,
} from "./ObjectControls";
import { PropRow, ROW_ACTIONS, rowActions } from "./PropRow";
import { VerbItem } from "./VerbItem";

interface ViewProps {
  info: ObjectInfo;
  viewer: ObjId;
  wizard: boolean;
  /** Whether the viewer can write verbs (programmer or wizard), enabling verb overrides. */
  programmer?: boolean;
  canGoBack: boolean;
  onBack: () => void;
  onReload: () => void;
  onOpenVerb: (request: VerbRequest) => void;
  onOpenText?: (request: TextRequest) => void;
  onRecycled: (gone: ObjectInfo) => void;
  /** Opens `CreateForm` for this object. */
  onCreateFrom: () => void;
  /** Called with the updated snapshot after move, connect, chparent, or chown. */
  onChanged: (now: ObjectInfo) => void;
  /** Called after ownership transfer so quota displays can refresh. */
  onQuotaChanged?: () => void;
  /** Keeps the view mounted but hidden while `CreateForm` is open. */
  hidden?: boolean;
  /** Whether inherited properties are expanded for this object. */
  inheritedOpen?: boolean;
  /** Persists inherited-property fold state per object ID. */
  onInheritedOpen?: (open: boolean) => void;
}

/** Inline metadata form currently open under the facts list. */
type FactForm = "move" | "parent" | "owner";

/** Section IDs (`data-section`) available as quick-jump links in the sticky header. */
export type SectionId = "exits" | "features" | "settings" | "properties" | "verbs";

/** Labels for section jump buttons. */
export const SECTION_NAMES: Record<SectionId, string> = {
  exits: "Exits",
  features: "Features",
  settings: "Settings",
  properties: "Properties",
  verbs: "Verbs",
};

/** Visual gap (px) left below the sticky header when scrolling to a section. */
const SECTION_GAP = 8;

/** Formats the count label inside the inherited-properties fold button. */
export const propertiesLabel = (n: number): string => `${n} ${n === 1 ? "property" : "properties"}`;

/**
 * Scrolls `section` into view just beneath the sticky header and focuses its heading
 * for keyboard navigation.
 */
function scrollToSection(article: HTMLElement, header: HTMLElement | null, section: SectionId): void {
  const target = article.querySelector<HTMLElement>(`[data-section="${section}"]`);
  const scroller = article.parentElement; // Scrollable pane body.
  if (!target || !scroller) return;
  // Account for sticky header height and top offset so the target heading is not obscured.
  const style = header ? getComputedStyle(header) : null;
  const covered =
    header && style?.position === "sticky"
      ? (parseFloat(getComputedStyle(scroller).paddingTop) || 0) +
        (parseFloat(style.top) || 0) +
        header.getBoundingClientRect().height
      : 0;
  const down = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  const top = Math.max(0, down - covered - SECTION_GAP);
  const still =
    typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (typeof scroller.scrollTo === "function") scroller.scrollTo({ top, behavior: still ? "auto" : "smooth" });
  else scroller.scrollTop = top;
  target.querySelector<HTMLElement>("h3")?.focus({ preventScroll: true });
}

/** Quick-jump navigation pills for sections present on this object. */
function SectionLinks({ sections, onJump }: { sections: readonly SectionId[]; onJump: (section: SectionId) => void }) {
  return (
    <nav className={styles.sections} aria-label="Sections">
      {sections.map((s) => (
        <button key={s} type="button" className="button pill" onClick={() => onJump(s)}>
          {SECTION_NAMES[s]}
        </button>
      ))}
    </nav>
  );
}

/** Determines whether the viewer can create from `info` (uses server flag with local fallback). */
function canCreateFrom(info: ObjectInfo, viewer: ObjId, wizard: boolean): boolean {
  return info.can_create ?? (info.fertile || wizard || info.owner.id === viewer);
}

export function ObjectView(props: ViewProps) {
  const { info, viewer, wizard, canGoBack, onBack, onReload, onOpenVerb, onOpenText, onRecycled } = props;
  const { onCreateFrom, onChanged, onQuotaChanged, hidden = false, programmer = false } = props;
  const { inheritedOpen = false, onInheritedOpen } = props;
  const article = useRef<HTMLElement>(null);
  const head = useRef<HTMLElement>(null);
  const foldId = useId();
  const [problem, setProblem] = useState<string | null>(null);
  const [form, setForm] = useState<FactForm | null>(null);
  const moving = form === "move";
  const parenting = form === "parent";
  const giving = form === "owner";
  const [busy, setBusy] = useState(false);
  const [fertile, setFertile] = useState<boolean | null>(null); // Optimistic value while saving.
  const [flagProblem, setFlagProblem] = useState<string | null>(null);
  // Recently added or declared properties to reveal and focus in DeclaredForm after reload.
  const [added, setAdded] = useState<JustAdded | null>(null);
  const justAdded = (names: readonly string[]) => {
    setAdded((a) => ({ names, after: info, seq: (a?.seq ?? 0) + 1 }));
    onReload();
  };
  const [shown, setShown] = useState(info);
  if (shown !== info) {
    // Reset optimistic flag state when fresh object data arrives.
    setShown(info);
    setFertile(null);
  }
  // Locked core objects cannot be modified even by wizards until unlocked.
  const locked = info.locked === true;
  const canEdit = !locked && (wizard || info.owner.id === viewer);
  const canRecycle = !locked && info.owner.id === viewer && info.id !== viewer;
  // Owners and wizards can move objects with a parent (excludes #0, root, and the viewer themself).
  const canMove = canEdit && info.id !== viewer && info.parent !== null;
  // Owners and wizards can reparent any object that has a parent.
  const canChparent = canEdit && info.parent !== null;
  // Wizards can transfer ownership of non-system, non-player objects.
  const canGive = !locked && wizard && info.id !== SYS && !(info.kinds ?? []).includes("player");
  const creatable = canCreateFrom(info, viewer, wizard);
  // Show Lock editor for undeclared readable `key` props, and Features section for players.
  const keyProp = info.props.find((p) => p.name === KEY);
  const lockShown = canEdit && keyProp !== undefined && keyProp.readable && !keyProp.declared;
  const featuresProp = info.props.find((p) => p.name === FEATURES);
  const featuresShown =
    (info.id === viewer || wizard) &&
    featuresProp !== undefined &&
    featuresProp.readable &&
    (info.kinds === undefined || info.kinds.includes("player"));
  // Show Exits section on rooms with a readable `exits` property.
  const room = (info.kinds ?? []).includes("room");
  const exitsShown = room && info.props.some((p) => p.name === EXITS && p.readable);
  // Property permissions are editable only on the defining object by its owner or a wizard.
  const canChangePerms = (p: PropInfo) =>
    !locked && p.defined_on === info.id && p.readable && (wizard || p.owner.id === viewer);
  const declared = declaredProps(info);
  const others = info.props.filter((p) => !p.declared);
  // Own properties show immediately; inherited properties start collapsed unless expanded.
  const own = others.filter((p) => p.defined_on === info.id);
  const inherited = others.filter((p) => p.defined_on !== info.id);
  // Sections present on this object, shown as header jump links.
  const sections = (
    [
      ["exits", exitsShown],
      ["features", featuresShown],
      ["settings", declared.length > 0],
      ["properties", others.length > 0],
      ["verbs", info.verbs.length > 0],
    ] as const
  ).flatMap(([id, has]) => (has ? [id] : []));
  // Owners and wizards can edit declarations when the property is writable or not yet defined.
  const declarationsProp = info.props.find((p) => p.name === DECLARATIONS) ?? null;
  const canDeclare = canEdit && (declarationsProp === null || (declarationsProp.readable && declarationsProp.writable));
  const [declaring, setDeclaring] = useState<{ seed: Declaring | null; seq: number } | null>(null);
  const declare = (seed: Declaring | null) => setDeclaring((d) => ({ seed, seq: (d?.seq ?? 0) + 1 }));
  const declarationsEditor = declaring && (
    <DeclarationsEditor
      objectId={info.id}
      objectName={info.name}
      prop={declarationsProp}
      seed={declaring.seed}
      seedSeq={declaring.seq}
      onSaved={justAdded}
      onClose={() => setDeclaring(null)}
    />
  );

  /** Toggles the object's fertile flag optimistically and reloads on success. */
  async function changeFertile(next: boolean) {
    setFertile(next);
    setFlagProblem(null);
    try {
      await api.setFertile(info.id, next);
      onReload();
    } catch (error) {
      setFlagProblem(`Not changed: ${errorText(error)}`);
      setFertile(null);
    }
  }

  async function recycle() {
    if (!window.confirm(`Recycle ${info.name} #${info.id}? You can't undo this.`)) return;
    setBusy(true);
    setProblem(null);
    try {
      await api.recycle(info.id);
      onRecycled(info);
    } catch (error) {
      setProblem(`Not recycled: ${errorText(error)}`);
      setBusy(false);
    }
  }

  const link = (ref: Ref | null) =>
    ref ? <ObjChip id={ref.id} name={ref.name} /> : <span className="muted">none</span>;
  /** Inline action link placed beside a metadata value to open its edit form. */
  const factLink = (text: string, label: string, title: string, opens: FactForm) => (
    <button type="button" className="link" aria-label={label} title={title} onClick={() => setForm(opens)}>
      {text}
    </button>
  );
  const links = (refs: Ref[], label: string) =>
    refs.length === 0 ? (
      <span className="muted">none</span>
    ) : (
      <ChipRow items={refs} label={label}>
        {(r) => <li key={r.id}>{link(r)}</li>}
      </ChipRow>
    );
  // Only readable, writable properties with valid names (other than `declarations`) can be declared.
  const declarable = (p: PropInfo) =>
    canDeclare && p.name !== DECLARATIONS && p.readable && p.writable && isDeclarableName(p.name);
  // Room `exits` is managed via ExitsSection or each exit's Leads editor.
  const fixedHint = (p: PropInfo) => (room && p.name === EXITS ? EXITS_HINT : undefined);
  // Compute active action columns across both own and inherited rows so icon columns never shift on unfold.
  const rowContext = (p: PropInfo) => ({
    pane: onOpenText !== undefined,
    fixed: fixedHint(p) !== undefined,
    declarable: declarable(p),
  });
  const slots = ROW_ACTIONS.filter((action) => others.some((p) => rowActions(p, rowContext(p))[action]));
  const propRow = (p: PropInfo) => (
    <PropRow
      key={p.name}
      objectId={info.id}
      prop={p}
      fertile={info.fertile}
      creatable={creatable}
      canChangePerms={canChangePerms(p)}
      onSaved={onReload}
      onOpenText={onOpenText}
      onDeclare={declarable(p) ? declare : undefined}
      onEditDeclarations={canDeclare && p.name === DECLARATIONS ? () => declare(null) : undefined}
      below={p.name === DECLARATIONS ? declarationsEditor : null}
      fixed={fixedHint(p)}
      slots={slots}
    />
  );

  return (
    <article ref={article} className={styles.object} aria-label={`${info.name} (#${info.id})`} hidden={hidden}>
      <header ref={head} className={styles.objectHead}>
        <div className={styles.headTitle}>
          <IconButton
            icon="back"
            label="Back"
            title="Back to what the pane showed before"
            bordered
            onClick={onBack}
            disabled={!canGoBack}
          />
          <h2>
            {info.name} <span className="muted">#{info.id}</span>
          </h2>
        </div>
        <span className={styles.headButtons}>
          <IconButton
            icon="refresh"
            label={`Refresh ${info.name}`}
            title="Show it again as it is now"
            bordered
            onClick={onReload}
          />
          {canRecycle && (
            <MoreMenu
              label="More actions"
              title={`More for ${info.name}: Recycle`}
              group={`More for ${info.name}`}
              bordered
            >
              {(close) => (
                <button
                  type="button"
                  className="menu-item danger"
                  disabled={busy}
                  onClick={() => {
                    close();
                    void recycle();
                  }}
                  title="Recycle it for good"
                >
                  Recycle
                </button>
              )}
            </MoreMenu>
          )}
        </span>
        {sections.length > 0 && (
          <SectionLinks
            sections={sections}
            onJump={(s) => article.current && scrollToSection(article.current, head.current, s)}
          />
        )}
      </header>
      {/* Primary action bar below the header: Create from this and core-lock notice. */}
      <div className={styles.makeLine}>
        {creatable ? (
          <button
            type="button"
            className="button"
            onClick={onCreateFrom}
            title={`Make a new object from ${info.name}, with a form`}
          >
            Create from this
          </button>
        ) : (
          <p className="muted">Not fertile. Only its owner can make things from it.</p>
        )}
        {locked && wizard && (
          <p className={styles.lockedNote} role="note">
            {CORE_LOCKED}
          </p>
        )}
      </div>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}

      <dl className={styles.facts}>
        <dt>Parent</dt>
        <dd>
          <span className={styles.factLine}>
            {link(info.parent)}
            {canChparent &&
              !parenting &&
              factLink("change", `Change the parent of ${info.name}`, "Make it a child of another object", "parent")}
          </span>
          {parenting && (
            <ParentForm
              info={info}
              onChanged={(now) => {
                setForm(null);
                onChanged(now);
              }}
              onCancel={() => setForm(null)}
            />
          )}
        </dd>
        <dt>Owner</dt>
        <dd>
          <span className={styles.factLine}>
            {link(info.owner)}
            {canGive &&
              !giving &&
              factLink("give to…", `Give ${info.name} to…`, "Make someone else its owner, as @chown does", "owner")}
          </span>
          {giving && (
            <OwnerForm
              info={info}
              onGiven={(now) => {
                setForm(null);
                onChanged(now);
                onQuotaChanged?.();
              }}
              onCancel={() => setForm(null)}
            />
          )}
        </dd>
        <dt>Location</dt>
        <dd>
          <span className={styles.factLine}>
            {link(info.location)}
            {canMove &&
              !moving &&
              factLink(
                "move",
                `Move ${info.name}`,
                "Move it: into your inventory, here, nowhere, or into something else",
                "move",
              )}
          </span>
          {moving && (
            <MoveForm
              info={info}
              viewer={viewer}
              onMoved={(now) => {
                setForm(null);
                onChanged(now);
              }}
              onCancel={() => setForm(null)}
            />
          )}
        </dd>
        {isExit(info) && (
          <>
            <dt>Leads</dt>
            <dd>
              <Leads info={info} canChange={canEdit} onChanged={onChanged} />
            </dd>
          </>
        )}
        {lockShown && (
          <>
            <dt>Lock</dt>
            <dd>
              <LockLine info={info} onChanged={onReload} />
            </dd>
          </>
        )}
        <dt>Flags</dt>
        <dd>
          {canEdit ? (
            <span className={styles.flags}>
              <label className={styles.flag} title="Whether anyone can make things from it, in the gallery too">
                <input
                  type="checkbox"
                  checked={fertile ?? info.fertile}
                  disabled={fertile !== null}
                  onChange={(e) => void changeFertile(e.target.checked)}
                />
                Fertile
              </label>
              {info.wizard && <span>wizard</span>}
            </span>
          ) : (
            [info.fertile && "fertile", info.wizard && "wizard"].filter(Boolean).join(", ") || (
              <span className="muted">none</span>
            )
          )}
          {flagProblem && (
            <p className={styles.flagNote} role="alert">
              {flagProblem}
            </p>
          )}
        </dd>
        <dt>Contents</dt>
        <dd>{links(info.contents, `Contents of ${info.name}`)}</dd>
        <dt>Children</dt>
        <dd>{links(info.children, `Children of ${info.name}`)}</dd>
      </dl>

      {exitsShown && <ExitsSection info={info} canChange={canEdit} onChanged={onReload} />}

      {featuresShown && <FeaturesSection info={info} viewer={viewer} onChanged={onReload} />}

      {declared.length > 0 && (
        <section aria-labelledby="settings-heading" data-section="settings">
          <h3 id="settings-heading" className={styles.sectionHead} tabIndex={-1}>
            Settings
          </h3>
          <DeclaredForm
            info={info}
            canChangePerms={canChangePerms}
            onSaved={onReload}
            onOpenText={onOpenText}
            added={added}
          />
        </section>
      )}

      <section aria-labelledby="props-heading" data-section="properties">
        <h3 id="props-heading" className={styles.sectionHead} tabIndex={-1}>
          {declared.length > 0 ? "Other properties" : "Properties"}
        </h3>
        {others.length === 0 ? (
          <p className="muted">None.</p>
        ) : (
          <table className={styles.props}>
            {/* Keep table headers rendered even when collapsed so toggling the fold does not shift its position. */}
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Value</th>
                <th scope="col">Perms</th>
              </tr>
            </thead>
            {own.length > 0 && <tbody>{own.map(propRow)}</tbody>}
            {inherited.length > 0 && (
              // Collapsible toggle row for inherited properties.
              <tbody className={styles.foldBody}>
                <tr>
                  <td colSpan={3}>
                    <button
                      type="button"
                      className={styles.foldToggle}
                      aria-expanded={inheritedOpen}
                      aria-controls={inheritedOpen ? foldId : undefined}
                      title="Properties defined on an object it is made from"
                      onClick={() => onInheritedOpen?.(!inheritedOpen)}
                    >
                      <Icon name="chevron" />
                      Inherited <span className={styles.foldCount}>{propertiesLabel(inherited.length)}</span>
                    </button>
                  </td>
                </tr>
              </tbody>
            )}
            {inheritedOpen && inherited.length > 0 && <tbody id={foldId}>{inherited.map(propRow)}</tbody>}
          </table>
        )}
        {/* Render DeclarationsEditor below the table when no `declarations` row is visible to anchor it. */}
        {!(inheritedOpen ? others : own).some((p) => p.name === DECLARATIONS) && declarationsEditor}
        {canEdit && <AddProp objectId={info.id} onAdded={(name) => justAdded([name])} />}
      </section>

      <section aria-labelledby="verbs-heading" data-section="verbs">
        <h3 id="verbs-heading" className={styles.sectionHead} tabIndex={-1}>
          Verbs
        </h3>
        {info.verbs.length === 0 ? (
          <p className="muted">None.</p>
        ) : (
          <ul className={styles.verbs}>
            {verbsByName(info.verbs).map((v) => (
              <VerbItem
                key={`${v.defined_on}:${v.name}`}
                objectId={info.id}
                objectName={info.name}
                verb={v}
                // Matches server verb-creation permission: owner or wizard with programmer flag.
                canOverride={canEdit && programmer}
                // Pass target object ID for inherited verbs when the viewer can manage their schedule here.
                schedulable={schedulesOn(v, info.owner.id, viewer, wizard)}
                onOpenVerb={onOpenVerb}
                onSaved={onReload}
              />
            ))}
          </ul>
        )}
        {canEdit && <AddVerb info={info} onOpenVerb={onOpenVerb} onSaved={onReload} />}
      </section>
    </article>
  );
}

/** System object ID (`#0`), which cannot change ownership. */
const SYS = 0;

/** Destination choice in `MoveForm`. */
type MoveTo = "inventory" | "here" | "nowhere" | "elsewhere";

type ObjChoice = Extract<Draft, { kind: "obj" }>;

const NO_CHOICE: ObjChoice = { kind: "obj", id: null };

/** Reads an object-reference property from `info` as an initial `ObjectPicker` value. */
function heldObject(info: ObjectInfo, name: string): ObjChoice {
  const value = info.props.find((p) => p.name === name)?.value;
  return isObjValue(value) ? { kind: "obj", id: value.__obj__ } : NO_CHOICE;
}

/** Inline form for moving an object via `api.move`, matching `move()` verb semantics. */
function MoveForm({
  info,
  viewer,
  onMoved,
  onCancel,
}: {
  info: ObjectInfo;
  viewer: ObjId;
  onMoved: (now: ObjectInfo) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [to, setTo] = useState<MoveTo>(info.location?.id === viewer ? "here" : "inventory");
  const [choice, setChoice] = useState<ObjChoice>(NO_CHOICE);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  /** Resolves the selected destination to a target object ID (or `null` for nowhere). */
  async function place(): Promise<ObjId | null> {
    switch (to) {
      case "inventory":
        return viewer;
      case "nowhere":
        return null;
      case "here": {
        const where = (await api.object(viewer)).location;
        if (!where) throw new Error("you are nowhere, so there is no here to move it to.");
        return where.id;
      }
      case "elsewhere":
        if (choice.id === null) throw new Error("choose where, by its name or #number.");
        return choice.id;
    }
  }

  async function move(e: FormEvent) {
    e.preventDefault();
    setProblem(null);
    setBusy(true);
    try {
      onMoved(await api.move(info.id, await place()));
    } catch (error) {
      setProblem(`Not moved: ${errorText(error)}`);
      setBusy(false);
    }
  }

  const option = (value: MoveTo, label: string) => (
    <label>
      <input type="radio" name={`${id}-to`} value={value} checked={to === value} onChange={() => setTo(value)} />
      {label}
    </label>
  );

  return (
    <form className={styles.moveForm} aria-label={`Move ${info.name}`} onSubmit={(e) => void move(e)}>
      <fieldset className={styles.moveTo}>
        <legend>Move {info.name} to</legend>
        {option("inventory", "In my inventory")}
        {option("here", "Here, in this room")}
        {option("nowhere", "Nowhere")}
        {option("elsewhere", "Somewhere else")}
      </fieldset>
      {to === "elsewhere" && (
        <div className={styles.moveInto}>
          <label htmlFor={`${id}-into`}>Into</label>
          <ObjectPicker
            id={`${id}-into`}
            name="where to move it"
            choice={choice}
            onChange={(d) => d.kind === "obj" && setChoice(d)}
          />
        </div>
      )}
      <span className={styles.formButtons}>
        <button type="submit" className="button primary" disabled={busy}>
          Move
        </button>
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
      </span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}

/**
 * Displays and edits an exit's `source` and `destination` rooms via `api.connect` (`@connect`).
 * Only sends `from` when the source room changed.
 */
function Leads({
  info,
  canChange,
  onChanged,
}: {
  info: ObjectInfo;
  canChange: boolean;
  onChanged: (now: ObjectInfo) => void;
}) {
  const id = useId();
  const source = heldObject(info, "source");
  const destination = heldObject(info, "destination");
  const [editing, setEditing] = useState(false);
  const [from, setFrom] = useState<ObjChoice>(source);
  const [to, setTo] = useState<ObjChoice>(destination);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const room = (choice: ObjChoice) =>
    choice.id === null ? <span className="muted">nowhere</span> : <ObjChip id={choice.id} name={choice.name} />;

  function open() {
    setFrom(source);
    setTo(destination);
    setProblem(null);
    setEditing(true);
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (to.id === null) {
      setProblem("Choose the room it leads to.");
      return;
    }
    const connection: Connection =
      from.id !== null && from.id !== source.id ? { from: from.id, to: to.id } : { to: to.id };
    setBusy(true);
    setProblem(null);
    try {
      const now = await api.connect(info.id, connection);
      setEditing(false);
      onChanged(now);
    } catch (error) {
      setProblem(`Not connected: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  const line = (
    <span className={styles.leads}>
      from {room(source)} to {room(destination)}
      {canChange && !editing && (
        <button
          type="button"
          className="link"
          onClick={open}
          aria-label={`Change where ${info.name} leads`}
          title="Connect it from a room to another"
        >
          change
        </button>
      )}
    </span>
  );
  if (!editing) return line;
  return (
    <>
      {line}
      <form className={styles.addForm} aria-label={`Where ${info.name} leads`} onSubmit={(e) => void save(e)}>
        <div className={styles.moveInto}>
          <label htmlFor={`${id}-from`}>From</label>
          <ObjectPicker
            id={`${id}-from`}
            name="the room it leads from"
            choice={from}
            onChange={(d) => d.kind === "obj" && setFrom(d)}
          />
        </div>
        <div className={styles.moveInto}>
          <label htmlFor={`${id}-to`}>To</label>
          <ObjectPicker
            id={`${id}-to`}
            name="the room it leads to"
            choice={to}
            onChange={(d) => d.kind === "obj" && setTo(d)}
          />
        </div>
        <span className={styles.formButtons}>
          <button type="submit" className="button primary" disabled={busy}>
            Save
          </button>
          <button type="button" className="button" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </span>
        {problem && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </form>
    </>
  );
}

