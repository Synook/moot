// Typed settings form for an object's declared properties.
// Writes only changed fields via PUT, supports opening text/list/dict properties in the editor pane,
// and folds `*_msg` properties into a collapsible Messages section that auto-expands on non-default
// values, validation errors, or newly added/declared message properties.

import { useEffect, useId, useState, type FormEvent } from "react";
import { api, errorText, type ObjectInfo, type ObjId, type PropInfo, type Value } from "../../moot";
import {
  canonical,
  changes,
  draftsOf,
  isMessage,
  liveError,
  MessagesSection,
  sameDraft,
  toDraft,
  TypedField,
  type Draft,
  type FieldSpec,
} from "./Fields";
import fieldStyles from "./Fields.module.css";
import { IconButton } from "../common/icons";
import { ObjChip } from "./ObjChip";
import type { TextRequest } from "./ObjectBrowser";
import styles from "./ObjectBrowser.module.css";
import { PermsEditor, PermsLabel } from "./Perms";

/** Returns declared properties on `info` in their declared order. */
export function declaredProps(info: ObjectInfo): PropInfo[] {
  const order = info.declared ?? [];
  const rank = (p: PropInfo) => {
    const i = order.indexOf(p.name);
    return i < 0 ? order.length : i;
  };
  return info.props.filter((p) => p.declared).sort((a, b) => rank(a) - rank(b));
}

const spec = (p: PropInfo): FieldSpec & { value?: Value } => ({ name: p.name, type: p.declared!.type, value: p.value });

/** Returns true if any readable `*_msg` property differs from its declared default. */
export function messagesChanged(props: readonly PropInfo[]): boolean {
  return props.some(
    (p) =>
      isMessage(p.name) &&
      p.readable &&
      p.declared?.default !== undefined &&
      canonical(p.value) !== canonical(p.declared.default),
  );
}

/**
 * Builds a `TextRequest` for opening a declared property in the editor pane, or `null` if unsupported.
 * Lists, dicts, and non-string values stored in string properties open in JSON mode.
 */
export function editorRequest(object: ObjId, p: PropInfo): TextRequest | null {
  const type = p.declared?.type;
  if (!p.readable) return null;
  if (type === "list" || type === "dict") return { object, prop: p.name, json: true };
  if (type === "str" || type === "text") {
    return typeof p.value === "string" ? { object, prop: p.name } : { object, prop: p.name, json: true };
  }
  return null;
}

interface Status {
  text: string;
  tone: "ok" | "error" | "busy";
}

/**
 * Tracks properties just added or declared after a given `ObjectInfo` snapshot so the form
 * can scroll to and focus the first newly added field once the refreshed object arrives.
 */
export interface JustAdded {
  names: readonly string[];
  after: ObjectInfo;
  seq: number;
}

interface Props {
  info: ObjectInfo;
  /** Returns whether the viewer can edit permissions on a given property. */
  canChangePerms: (prop: PropInfo) => boolean;
  /** Called after one or more properties save so the parent reloads the object. */
  onSaved: () => void;
  /** Optional handler to open a property in the editor pane. */
  onOpenText?: (request: TextRequest) => void;
  /** Recently added or declared properties to reveal and focus once loaded. */
  added?: JustAdded | null;
}

export function DeclaredForm({ info, canChangePerms, onSaved, onOpenText, added = null }: Props) {
  const formId = useId();
  const props = declaredProps(info);
  const [shown, setShown] = useState(info); // Snapshot the current form values were initialized from.
  const [base, setBase] = useState<Record<string, Draft>>(() => draftsOf(props.map(spec)));
  const [drafts, setDrafts] = useState(base);
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);
  const [permsOpen, setPermsOpen] = useState<string | null>(null);
  const [messagesOpen, setMessagesOpen] = useState(() => messagesChanged(props));

  // On object refresh, adopt updated server values for untouched fields while keeping dirty drafts.
  if (info !== shown) {
    const fresh = draftsOf(declaredProps(info).map(spec));
    if (messagesChanged(declaredProps(info))) setMessagesOpen(true);
    setShown(info);
    setBase(fresh);
    setDrafts(
      Object.fromEntries(
        Object.entries(fresh).map(([name, draft]) => [
          name,
          sameDraft(drafts[name], base[name]) ? draft : drafts[name],
        ]),
      ),
    );
  }

  // When newly added or declared properties arrive in a newer snapshot, expand Messages if needed
  // and scroll/focus the first matching field once.
  const [broughtIn, setBroughtIn] = useState(0); // Last handled `added.seq`.
  const [focus, setFocus] = useState<{ name: string } | null>(null); // Object wrapper forces re-focus on repeat.
  if (added && added.seq !== broughtIn && info !== added.after) {
    setBroughtIn(added.seq);
    const newcomer = props.find((p) => added.names.includes(p.name));
    if (newcomer) {
      if (isMessage(newcomer.name)) setMessagesOpen(true);
      setFocus({ name: newcomer.name });
    }
  }
  useEffect(() => {
    const control = focus && document.getElementById(`${formId}-${focus.name}`);
    if (!control) return;
    control.scrollIntoView?.({ block: "center" });
    control.focus({ preventScroll: true });
  }, [focus, formId]);

  const editable = props.filter((p) => p.readable && p.writable);
  const dirty = editable.some((p) => !sameDraft(drafts[p.name], base[p.name]));

  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    const found = changes(editable.map(spec), base, drafts);
    if (Object.keys(found.errors).length > 0) {
      if (Object.keys(found.errors).some(isMessage)) setMessagesOpen(true); // Reveal invalid message fields.
      setErrors(found.errors);
      setStatus({ text: "Not saved. Fix what is marked.", tone: "error" });
      return;
    }
    const names = Object.keys(found.values);
    setErrors({});
    if (names.length === 0) {
      setBase(drafts);
      setStatus(null);
      return;
    }
    setBusy(true);
    setStatus({ text: "Saving…", tone: "busy" });
    const failed: Record<string, string> = {};
    const saved: Record<string, Draft> = {};
    for (const name of names) {
      try {
        await api.setProp(info.id, name, found.values[name]);
        saved[name] = drafts[name];
      } catch (error) {
        failed[name] = errorText(error);
      }
    }
    setBusy(false);
    setErrors(failed);
    const failures = Object.keys(failed);
    if (failures.some(isMessage)) setMessagesOpen(true);
    if (failures.length === 0) {
      setBase(drafts);
      setStatus({ text: "Saved.", tone: "ok" });
    } else {
      setBase((b) => ({ ...b, ...saved }));
      setStatus({ text: `Not saved: ${failures.join(", ")}.`, tone: "error" });
    }
    if (failures.length < names.length) onSaved();
  }

  const plain = props.filter((p) => !isMessage(p.name));
  const messages = props.filter((p) => isMessage(p.name));

  function field(p: PropInfo) {
    const declared = p.declared!;
    const inherited =
      p.defined_on !== info.id ? (
        <span className={styles.inheritedNote}>
          from <ObjChip id={p.defined_on} compact />
        </span>
      ) : null;
    const request = onOpenText ? editorRequest(info.id, p) : null;
    // Perms label with an optional open-in-editor button on the right.
    const perms = (
      <div className={fieldStyles.permsLine}>
        <span>
          perms{" "}
          <PermsLabel
            subject={p.name}
            perms={p.perms}
            canChange={canChangePerms(p)}
            open={permsOpen === p.name}
            onToggle={() => setPermsOpen((open) => (open === p.name ? null : p.name))}
          />
          {p.readable && !p.writable && <> · you can&rsquo;t change it</>}
        </span>
        {request && (
          <IconButton
            icon="open"
            label={`Open ${p.name} in the editor`}
            title={request.json ? "Open it in the editor, as JSON" : "Open it in the editor"}
            onClick={() => onOpenText?.(request)}
          />
        )}
      </div>
    );
    const editor = permsOpen === p.name && (
      <PermsEditor
        kind="prop"
        subject={p.name}
        perms={p.perms}
        onSave={async (next) => {
          await api.setProp(info.id, p.name, p.value ?? null, next);
          onSaved();
        }}
        onClose={() => setPermsOpen(null)}
      />
    );
    if (!p.readable) {
      return (
        <div key={p.name} className={fieldStyles.field}>
          <div className={fieldStyles.head}>
            <span className={fieldStyles.name}>{p.name}</span>
            {inherited}
          </div>
          <p className={fieldStyles.help}>{declared.description}</p>
          <p className="muted">You can&rsquo;t read it.</p>
          {perms}
          {editor}
        </div>
      );
    }
    return (
      <TypedField
        key={p.name}
        id={`${formId}-${p.name}`}
        name={p.name}
        type={declared.type}
        description={declared.description}
        draft={drafts[p.name] ?? toDraft(declared.type, p.value)}
        error={errors[p.name]}
        disabled={!p.writable || busy}
        note={inherited}
        onChange={(draft) => {
          setDrafts((all) => ({ ...all, [p.name]: draft }));
          setErrors((all) => ({ ...all, [p.name]: liveError(declared.type, draft) }));
        }}
      >
        {perms}
        {editor}
      </TypedField>
    );
  }

  return (
    <form className={styles.declared} aria-label={`Settings of ${info.name}`} onSubmit={save} noValidate>
      <div className={fieldStyles.fields}>
        {plain.map(field)}
        {messages.length > 0 && (
          <MessagesSection count={messages.length} open={messagesOpen} onToggle={() => setMessagesOpen((o) => !o)}>
            {messages.map(field)}
          </MessagesSection>
        )}
      </div>
      {editable.length > 0 && (
        <span className={styles.formButtons}>
          <button type="submit" className={`button primary large${busy ? " busy" : ""}`} disabled={busy || !dirty}>
            Save settings
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || !dirty}
            onClick={() => {
              setDrafts(base);
              setErrors({});
              setStatus(null);
            }}
          >
            Undo changes
          </button>
        </span>
      )}
      {status && (
        <p className={styles.formStatus} data-tone={status.tone} role="status">
          {status.text}
        </p>
      )}
    </form>
  );
}
