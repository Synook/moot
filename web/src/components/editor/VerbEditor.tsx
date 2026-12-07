// Verb code editor: CodeMirror Python editor, diagnostics, formatting, versioning, and schedules.

import {
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type Ref,
} from "react";
import { CodeEditor, type CodeEditorHandle } from "../../editorChunk";
import {
  api,
  authorLabel,
  CORE_LOCKED,
  countLabel,
  errorText,
  refLabel,
  refusalDiagnostics,
  severity,
  syntaxErrorLine,
  whenLabel,
  type Builtin,
  type Diagnostic,
  type ObjId,
  type OpenGuide,
  type Version,
} from "../../moot";
import { chromeGivesWay, watchKeyboardFlags } from "../../viewport";
import { MoreMenu } from "../common/MoreMenu";
import { mayFocus } from "../console/CommandLine";
import { PermsEditor, PermsLabel, saveVerbPerms } from "../objects/Perms";
import { ScheduleControl, seesSchedule } from "./ScheduleControl";
import {
  ALREADY_FORMATTED,
  CHANGED_WHILE_FORMATTING,
  CloseButton,
  commandsText,
  CommandsToggle,
  diagnosticText,
  EditorControls,
  EditorEmpty,
  FORMATTED,
  FORMATTING,
  foundLabel,
  inheritedLabel,
  isGone,
  load,
  membersOf,
  NOT_YOURS,
  SEVERITY_NAMES,
  splitCommands,
  syntaxDiagnostic,
  verbLabel,
  verbOf,
  type EditorState,
  type EditorTarget,
  type Loaded,
  type SavedVerb,
  type VerbEditorHandle,
} from "./VerbControls";
import styles from "./VerbEditor.module.css";

export {
  ALREADY_FORMATTED,
  CHANGED_WHILE_FORMATTING,
  CloseButton,
  commandsSummary,
  diagnosticText,
  EditorControls,
  EditorEmpty,
  FORMATTED,
  FORMATTING,
  foundLabel,
  inheritedLabel,
  isGone,
  MAXIMIZE_TITLE,
  MaximizeButton,
  NOT_YOURS,
  NOTHING_OPEN,
  RESTORE_TITLE,
  syntaxDiagnostic,
  verbLabel,
  type EditorState,
  type EditorTarget,
  type SavedVerb,
  type VerbEditorHandle,
} from "./VerbControls";

interface Status {
  text: string;
  tone: "ok" | "error" | "busy" | "plain";
}

interface Props {
  target: EditorTarget | null;
  onStateChange?: (state: EditorState) => void;
  /** Called after saving a verb or its permissions on `object`. */
  onSaved?: (object: ObjId) => void;
  /** Called after saving verb source so other open tabs can recheck stale diagnostics. */
  onVerbSaved?: (saved: SavedVerb) => void;
  /** Closes the open verb while keeping the editor pane visible. */
  onClose?: () => void;
  /** Whether the editor is maximized across the workspace. */
  maximized?: boolean;
  /** Toggles full-workspace maximize/restore mode. */
  onMaximize?: () => void;
  /** Current player ID and wizard flag, used to determine schedule visibility when the verb is read-only. */
  viewer?: ObjId;
  wizard?: boolean;
  /** Called on 404 when opening a missing verb so the parent can close the tab. */
  onGone?: () => void;
  /** Called after deleting the verb so the parent can close its tab; omitting this hides Delete. */
  onDeleted?: (object: ObjId) => void;
  /** Builtin definitions for Python autocomplete (from `GET /api/commands`). */
  builtins?: readonly Builtin[];
  /** Opens a builtin's reference entry in the Guide pane. */
  onGuide?: OpenGuide;
  /** Whether this editor tab is currently visible; controls schedule polling. */
  onView?: boolean;
  ref?: Ref<VerbEditorHandle>;
}

const NO_BUILTINS: readonly Builtin[] = [];

export function VerbEditor({
  target,
  onStateChange,
  onSaved,
  onVerbSaved,
  onClose,
  maximized,
  onMaximize,
  viewer,
  wizard,
  onGone,
  onDeleted,
  builtins = NO_BUILTINS,
  onGuide,
  onView = true,
  ref,
}: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [source, setSource] = useState("");
  const [commands, setCommands] = useState(""); // own command patterns edited in the textarea
  const [inherit, setInherit] = useState(false); // whether command patterns are inherited from an ancestor
  const [docKey, setDocKey] = useState(0);
  const [diagnostics, setDiagnostics] = useState<Diagnostic[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [viewing, setViewing] = useState<Version | null>(null);
  const [busy, setBusy] = useState(false);
  const [formatting, setFormatting] = useState(false); // UI state for an in-flight format request
  const formatAsked = useRef(false); // synchronous guard preventing duplicate format requests
  const [editingPerms, setEditingPerms] = useState(false);
  // Explicit user toggle for the commands section; null falls back to automatic expand/collapse.
  const [commandsChosen, setCommandsChosen] = useState<boolean | null>(null);
  const [inCommands, setInCommands] = useState(false); // true while focus is inside the commands textarea
  const commandsId = useId(); // unique textarea ID per mounted editor tab
  const keyboardShort = useSyncExternalStore(watchKeyboardFlags, chromeGivesWay, () => false);

  const [openAt, setOpenAt] = useState<number | undefined>(undefined); // initial line number to scroll to on open

  const code = useRef<CodeEditorHandle | null>(null);
  const shown = useRef<string | null>(null); // currently loaded verb key (e.g. `#12.look`)
  // Reuse an in-flight fetch for the same target across React StrictMode effect re-runs.
  const loading = useRef<{ target: EditorTarget; result: ReturnType<typeof load> } | null>(null);
  const gone = useRef(onGone);
  useEffect(() => {
    gone.current = onGone;
  });

  // Load the target verb, or just jump/focus if the same verb is already open.
  useEffect(() => {
    if (!target) return;
    const requested = verbLabel(target.object, target.verb);
    if (shown.current === requested) {
      if (target.line) code.current?.goTo(target.line);
      else if (mayFocus("control")) code.current?.focus(); // avoid opening the touch keyboard on repeat clicks
      return;
    }
    let cancelled = false;
    const result = loading.current?.target === target ? loading.current.result : load(target);
    loading.current = { target, result };
    result.then(
      (result) => {
        if (cancelled) return;
        shown.current = requested;
        setOpenAt(target.line);
        setLoaded(result.loaded);
        setSource(result.source);
        setCommands(result.commands);
        setInherit(result.loaded.savedInherits);
        setDiagnostics([]);
        setViewing(null);
        setLoadError(null);
        setEditingPerms(false);
        setCommandsChosen(null);
        setStatus(target.isNew ? { text: "New verb, not saved yet.", tone: "plain" } : null);
        setDocKey((k) => k + 1);
      },
      (error) => {
        if (cancelled) return;
        if (isGone(error) && gone.current) gone.current();
        else setLoadError(`Could not open ${requested}: ${errorText(error)}`);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [target]);

  // Locked core objects are read-only for everyone, including wizards.
  const locked = loaded?.info?.locked === true;
  const editable = loaded !== null && !locked && (loaded.info?.editable ?? true);
  const lockedForWizard = locked && wizard === true;
  const readOnlyWhy = lockedForWizard ? CORE_LOCKED : NOT_YOURS;
  // Ancestor command inheritance metadata when overriding a parent verb.
  const inheritable = loaded?.info?.inheritable ?? null;
  const inheritedText = commandsText(inheritable?.commands ?? loaded?.info?.commands ?? []);
  const commandsChanged =
    loaded !== null &&
    editable &&
    (inherit !== loaded.savedInherits || (!inherit && commandsText(splitCommands(commands)) !== loaded.savedCommands));
  const dirty = commandsChanged || (loaded !== null && editable && source !== loaded.savedSource);
  const commandsOpen = commandsChosen ?? (inCommands || commandsChanged || !keyboardShort);
  const label = loaded ? verbLabel(loaded.object, loaded.verb) : null;
  // Target child object for scheduling an inherited verb, if opened from that instance.
  const scheduleOn = target?.on !== undefined && loaded !== null && target.on !== loaded.object ? target.on : null;
  // Lazily fetch `this.` completion members per loaded verb/save.
  const thisMembers = useMemo(() => membersOf(loaded?.object), [loaded]);

  useEffect(() => {
    onStateChange?.({ dirty, label });
  }, [dirty, label, onStateChange]);

  const save = useCallback(async () => {
    if (!loaded || busy) return;
    if (!editable) {
      setStatus({ text: readOnlyWhy, tone: "error" });
      return;
    }
    const restoring = viewing;
    const text = restoring ? restoring.source : source;
    const list = splitCommands(commands);
    const given = inherit ? { inherits: true } : { commands: list };
    setBusy(true);
    setStatus({ text: restoring ? `Restoring version ${restoring.version}…` : "Saving…", tone: "busy" });
    try {
      const result = await api.saveVerb(loaded.object, loaded.verb, { source: text, ...given });
      const found = result.diagnostics ?? [];
      if (result.saved === false) {
        setDiagnostics(restoring ? [] : found);
        setStatus({ text: `Not saved: ${countLabel(found)}.`, tone: "error" });
        return;
      }
      let info = loaded.info;
      try {
        info = await api.verb(loaded.object, loaded.verb); // refresh verb metadata, history, and saved command inheritance
      } catch {
        // Save succeeded even if refreshing metadata failed.
      }
      // New overrides saved without commands default to inheriting parent commands on the server.
      const inherits = info?.inherits === true;
      const saved = inherits ? commandsText(info?.commands ?? []) : commandsText(list);
      setLoaded({ ...loaded, info, savedSource: text, savedCommands: saved, savedInherits: inherits });
      if (inherits !== inherit) setInherit(inherits);
      if (inherits) setCommands(saved);
      if (restoring) {
        setSource(text);
        setViewing(null);
        setOpenAt(undefined);
        setDocKey((k) => k + 1);
      }
      setDiagnostics(found);
      const what = restoring ? `Restored version ${restoring.version}` : "Saved";
      setStatus({ text: foundLabel(what, found), tone: "ok" });
      onSaved?.(loaded.object);
      onVerbSaved?.({ object: loaded.object, verb: loaded.verb });
    } catch (error) {
      const found = refusalDiagnostics(error);
      if (found && !restoring) setDiagnostics(found);
      setStatus({ text: `Not saved: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }, [loaded, busy, editable, readOnlyWhy, viewing, source, commands, inherit, onSaved, onVerbSaved]);

  /** Runs server-side type/syntax checks without saving; `after` names the saved verb that triggered a recheck. */
  const check = useCallback(
    async (after?: string) => {
      if (!loaded || busy) return;
      setBusy(true);
      setStatus({ text: "Checking…", tone: "busy" });
      try {
        const draft = inherit ? { inherits: true } : { commands: splitCommands(commands) };
        const result = await api.check(loaded.object, loaded.verb, source, draft);
        const found = result.diagnostics ?? [];
        setDiagnostics(found);
        const what = after ? `Checked again after ${after} was saved` : "Checked";
        setStatus({ text: foundLabel(what, found), tone: found.length ? "plain" : "ok" });
      } catch (error) {
        setStatus({ text: `Could not check: ${errorText(error)}`, tone: "error" });
      } finally {
        setBusy(false);
      }
    },
    [loaded, busy, source, inherit, commands],
  );

  /** Formats the current source on the server as a single undoable edit, dropping stale results if edited meanwhile. */
  const format = useCallback(async () => {
    if (!loaded || !editable || viewing !== null || busy || formatAsked.current) return;
    const asked = code.current?.view()?.state.doc.toString() ?? source; // read live CodeMirror text rather than possibly stale React state
    formatAsked.current = true;
    setFormatting(true);
    setBusy(true);
    setStatus({ text: FORMATTING, tone: "busy" });
    try {
      const formatted = (await api.format(asked)).source;
      if (!code.current?.reformat(asked, formatted)) {
        setStatus({ text: CHANGED_WHILE_FORMATTING, tone: "plain" });
      } else if (formatted === asked) {
        setStatus({ text: ALREADY_FORMATTED, tone: "ok" });
      } else {
        setDiagnostics([]); // clear diagnostics whose line/column positions are invalidated by reformatting
        setStatus({ text: FORMATTED, tone: "ok" });
      }
    } catch (error) {
      const line = syntaxErrorLine(error);
      if (line === null) {
        setStatus({ text: `Not formatted: ${errorText(error)}`, tone: "error" });
      } else if (code.current?.view()?.state.doc.toString() !== asked) {
        setStatus({ text: CHANGED_WHILE_FORMATTING, tone: "plain" }); // error line number may have shifted after local edits
      } else {
        setDiagnostics([syntaxDiagnostic(asked, line, errorText(error))]);
        setStatus({ text: errorText(error), tone: "error" });
      }
    } finally {
      formatAsked.current = false;
      setFormatting(false);
      setBusy(false);
    }
  }, [loaded, editable, viewing, busy, source]);

  /**
   * Re-runs diagnostics when another tab saves `saved`, if this verb currently has diagnostics
   * and could call `saved` (same object or inherited directly from `saved.object`).
   */
  const recheck = useCallback(
    async (saved: SavedVerb) => {
      if (!loaded || busy || viewing !== null || diagnostics.length === 0) return;
      if (saved.object === loaded.object && saved.verb === loaded.verb) return;
      if (saved.object !== loaded.object) {
        const view = await api.object(loaded.object).catch(() => null);
        if (!view?.verbs.some((v) => v.name === saved.verb && v.defined_on === saved.object)) return;
      }
      await check(verbLabel(saved.object, saved.verb));
    },
    [loaded, busy, viewing, diagnostics, check],
  );
  useImperativeHandle(ref, () => ({ focus: () => code.current?.focus(), recheck: (saved) => void recheck(saved) }), [
    recheck,
  ]);

  /** Confirms and deletes the verb on the server, then notifies the workspace to close its tab. */
  async function deleteVerb() {
    if (!loaded?.info || busy) return;
    const { object, verb } = loaded;
    if (!window.confirm(`Delete ${verbLabel(object, verb)}? You can't undo this.`)) return;
    setBusy(true);
    setStatus({ text: "Deleting…", tone: "busy" });
    try {
      await api.deleteVerb(object, verb);
    } catch (error) {
      setStatus({ text: `Not deleted: ${errorText(error)}`, tone: "error" });
      setBusy(false);
      return;
    }
    onDeleted?.(object);
  }

  /**
   * Replaces editor source with the overridden parent verb's source as a single undoable edit.
   * Skips confirmation if the current source still matches the server's auto-generated pass-through stub.
   */
  async function copyFromParent() {
    const over = loaded?.info?.overrides;
    if (!loaded || !over || busy) return;
    const untouched = over.pass_through !== null && source === over.pass_through;
    const asked = `Replace your code with ${over.object.name}'s ${loaded.verb}? You can undo this before you save.`;
    if (!untouched && !window.confirm(asked)) return;
    setBusy(true);
    try {
      const parent = await api.verb(over.object.id, loaded.verb);
      code.current?.replace(parent.source);
      setStatus({ text: `Copied from ${over.object.name}. Save to keep it.`, tone: "plain" });
    } catch (error) {
      setStatus({ text: `Not copied: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  /** Saves updated verb permissions independently of source/commands and notifies the object view. */
  async function savePerms(perms: string) {
    if (!loaded?.info) return;
    const { object, verb } = loaded;
    const info = await saveVerbPerms(object, verb, perms, loaded.info.commands);
    setLoaded((now) => (now && now.object === object && now.verb === verb ? { ...now, info } : now));
    onSaved?.(object);
  }

  async function showVersion(value: string) {
    if (!loaded) return;
    if (value === "") {
      setViewing(null);
      setStatus(null);
      return;
    }
    const version = Number(value);
    try {
      const found = await api.version(loaded.object, loaded.verb, version);
      setViewing(found);
      setStatus(null);
    } catch (error) {
      setStatus({ text: `Could not load version ${version}: ${errorText(error)}`, tone: "error" });
    }
  }

  /** Toggles command inheritance, seeding own commands from the inherited text when switching off. */
  function toggleInherit() {
    if (inherit) setCommands(inheritedText);
    setInherit(!inherit);
  }

  if (!target && !loaded) return <EditorEmpty />;
  if (!loaded) {
    return (
      <div className={styles.empty}>
        {loadError && onClose && <CloseButton onClose={onClose} />}
        <p className={loadError ? "problem" : "muted"} role={loadError ? "alert" : undefined}>
          {loadError ?? "Opening…"}
        </p>
      </div>
    );
  }

  const history = [...(loaded.info?.history ?? [])].sort((a, b) => b.version - a.version);
  const owner = loaded.info ? refLabel(loaded.info.owner) : null;
  // Show Delete only for saved, unlocked verbs defined directly on the requested object
  // when permitted (`deletable`, falling back to `editable` on older servers).
  const deletable =
    onDeleted !== undefined &&
    loaded.info !== null &&
    !locked &&
    (loaded.info.deletable ?? editable) &&
    target?.object === loaded.object;
  // Offer "Copy from" when overriding a readable parent verb and viewing the live draft.
  const over = loaded.info?.overrides;
  const copyFrom = editable && viewing === null && over?.readable === true ? `Copy from ${over.object.name}` : null;
  // Overflow menu for secondary header actions ("Copy from" and "Delete").
  const actions = [copyFrom, deletable && "Delete"].filter(Boolean).join(", ");
  const menu = actions && (
    <MoreMenu label={`More for ${label}`} title={`More for ${label}: ${actions}`} group={`More for ${label}`}>
      {(close) => (
        <>
          {copyFrom && (
            <button
              type="button"
              className="menu-item"
              disabled={busy}
              title="Replace this code with the code of the verb it overrides"
              onClick={() => {
                close();
                void copyFromParent();
              }}
            >
              {copyFrom}
            </button>
          )}
          {deletable && (
            <button
              type="button"
              className="menu-item danger"
              disabled={busy}
              title="Delete this verb for good"
              onClick={() => {
                close();
                void deleteVerb();
              }}
            >
              Delete
            </button>
          )}
        </>
      )}
    </MoreMenu>
  );

  return (
    <div className={styles.editor}>
      <header className={styles.head}>
        <EditorControls onClose={onClose} maximized={maximized} onMaximize={onMaximize} more={menu} />
        <h2 className={styles.title}>
          <code>{label}</code>
          {dirty && (
            <span className={styles.dirty} title="Not saved">
              {" "}
              ●<span className="visually-hidden">(unsaved changes)</span>
            </span>
          )}
        </h2>
        <p className={styles.meta}>
          {owner && loaded.info ? (
            <>
              Owner {owner}, perms{" "}
              <PermsLabel
                subject={label!}
                perms={loaded.info.perms}
                canChange={editable}
                open={editingPerms}
                onToggle={() => setEditingPerms((open) => !open)}
              />
            </>
          ) : (
            "A new verb"
          )}
          {lockedForWizard ? (
            <span className={styles.badge} title={CORE_LOCKED}>
              locked core
            </span>
          ) : (
            !editable && <span className={styles.badge}>read-only</span>
          )}
        </p>
        {editingPerms && loaded.info && (
          <PermsEditor
            kind="verb"
            subject={label!}
            perms={loaded.info.perms}
            onSave={savePerms}
            onClose={() => setEditingPerms(false)}
          />
        )}
        {loadError && (
          <p className="problem" role="alert">
            {loadError}
          </p>
        )}
      </header>

      <CommandsToggle
        id={commandsId}
        verb={label!}
        open={commandsOpen}
        commands={inherit ? inheritedText : commands}
        inherited={inherit ? inheritedLabel(inheritable?.from ?? loaded.info?.commands_from, loaded.verb) : null}
        onToggle={() => setCommandsChosen(!commandsOpen)}
        inherit={
          inheritable &&
          editable &&
          viewing === null && (
            <button
              type="button"
              className={`button pill ${styles.inherit}`}
              aria-pressed={inherit}
              title={
                inherit
                  ? "Give this verb its own commands, starting from a copy of these"
                  : inheritable.from
                    ? `Inherit the commands of ${verbOf(inheritable.from, loaded.verb)} again, and any change to them`
                    : "Inherit the commands of the verb it overrides again"
              }
              onClick={toggleInherit}
            >
              Inherit <span className="visually-hidden">commands for {label}</span>
            </button>
          )
        }
      />
      <textarea
        id={commandsId}
        className={`field mono ${styles.commands}`}
        hidden={!commandsOpen}
        value={inherit ? inheritedText : commands}
        rows={Math.min(6, Math.max(2, (inherit ? inheritedText : commands).split("\n").length))}
        readOnly={!editable || viewing !== null || inherit}
        spellCheck={false}
        autoCapitalize="none"
        autoCorrect="off"
        onChange={(e) => setCommands(e.target.value)}
        onFocus={() => setInCommands(true)}
        onBlur={() => setInCommands(false)}
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
            e.preventDefault();
            void save();
          }
        }}
      />

      {viewing && (
        <div className={styles.viewing} role="status">
          <span>
            Version {viewing.version}, saved by {authorLabel(viewing.author)} on {whenLabel(viewing.saved_at)}.
            It is read-only. Save it to restore it.
          </span>
          <span className={styles.viewingButtons}>
            <button
              type="button"
              className="button primary"
              disabled={editable && busy}
              aria-disabled={!editable || undefined}
              onClick={() => void save()}
              title={editable ? undefined : readOnlyWhy}
            >
              Restore by saving <span className="visually-hidden">{label}</span>
            </button>
            <button type="button" className="button" onClick={() => void showVersion("")}>
              Back to the current version <span className="visually-hidden">of {label}</span>
            </button>
          </span>
        </div>
      )}

      <div className={styles.code} hidden={viewing !== null}>
        <CodeEditor
          ref={code}
          doc={source}
          docKey={docKey}
          initialLine={openAt}
          autoFocus
          readOnly={!editable}
          completion={viewing === null ? { builtins, members: thisMembers, onGuide } : undefined}
          diagnostics={diagnostics}
          label={`Source of ${label}`}
          onChange={setSource}
          onSave={() => void save()}
          onFormat={editable ? () => void format() : undefined}
        />
      </div>
      {viewing && (
        <div className={styles.code}>
          <CodeEditor
            doc={viewing.source}
            docKey={`version-${viewing.version}`}
            readOnly
            diagnostics={[]}
            label={`Version ${viewing.version} of ${label}`}
            onSave={() => void save()}
          />
        </div>
      )}

      <div className={styles.toolbar}>
        <button
          type="button"
          className={`button primary large${busy ? " busy" : ""}`}
          disabled={editable && (busy || viewing !== null)}
          aria-disabled={!editable || undefined}
          onClick={() => void save()}
          title={editable ? "Save (Ctrl+Enter)" : readOnlyWhy}
        >
          Save verb <span className="visually-hidden">{label}</span>
        </button>
        {editable && (
          <button
            type="button"
            className={`button${formatting ? " busy" : ""}`}
            disabled={viewing !== null || (busy && !formatting)}
            aria-disabled={formatting || undefined}
            onClick={() => void format()}
            title="Format the code (Shift+Alt+F)"
          >
            {formatting && <span className="spinner" aria-hidden="true" />}
            Format <span className="visually-hidden">{label}</span>
          </button>
        )}
        <button
          type="button"
          className="button"
          disabled={busy || viewing !== null}
          onClick={() => void check()}
          title="Check without saving"
        >
          Check <span className="visually-hidden">{label}</span>
        </button>
        <label className={styles.history}>
          <span className="visually-hidden">History of {label}</span>
          <select
            className="field"
            aria-label={`History of ${label}`}
            value={viewing ? String(viewing.version) : ""}
            disabled={history.length === 0}
            onChange={(e) => void showVersion(e.target.value)}
          >
            <option value="">{history.length ? "Current version" : "No history"}</option>
            {history.map((h) => (
              <option key={h.version} value={String(h.version)}>
                v{h.version}, {authorLabel(h.author)}, {whenLabel(h.saved_at)}
              </option>
            ))}
          </select>
        </label>
        <span className={styles.hint}>
          <kbd>Ctrl</kbd>+<kbd>Enter</kbd> saves, <kbd>Shift</kbd>+<kbd>Alt</kbd>+<kbd>F</kbd> formats, <kbd>Esc</kbd>{" "}
          returns to the console
        </span>
      </div>

      {loaded.info &&
        (scheduleOn !== null ? (
          // Opened from an inheriting instance: let the server decide whether the viewer can schedule it there.
          <ScheduleControl
            key={`${label} on #${scheduleOn}`}
            object={scheduleOn}
            verb={loaded.verb}
            editable
            inherited
            active={onView}
          />
        ) : (
          seesSchedule(loaded.info, viewer, wizard) && (
            <ScheduleControl
              key={label}
              object={loaded.object}
              verb={loaded.verb}
              editable={editable}
              active={onView}
            />
          )
        ))}

      {status && (
        <p className={styles.status} data-tone={status.tone} role="status">
          {status.text}
        </p>
      )}

      {diagnostics.length > 0 && !viewing && (
        <ul className={styles.diagnostics} aria-label={`Diagnostics of ${label}`}>
          {diagnostics.map((d, i) => {
            const kind = severity(d.severity);
            return (
              <li key={i} data-severity={kind}>
                {/* Hidden punctuation makes copied/read text format as "Error, line 2, column 23: message (code)",
                    while the visual `2:23` badge renders via CSS attr(data-where) and is excluded from selection. */}
                <button
                  type="button"
                  className={styles.diagnostic}
                  aria-label={diagnosticText(d)}
                  onClick={() => code.current?.goTo(d.line, d.col)}
                >
                  <span className={styles.severity}>{SEVERITY_NAMES[kind]}</span>
                  <span className="visually-hidden">, </span>
                  <span className={styles.where} data-where={`${d.line}:${d.col}`} aria-hidden="true" />
                  <span className="visually-hidden">
                    line {d.line}, column {d.col}:{" "}
                  </span>
                  <span className={styles.message}>{d.message}</span>
                  {d.code && (
                    <>
                      <span className="visually-hidden"> (</span>
                      <span className={styles.codeName}>{d.code}</span>
                      <span className="visually-hidden">)</span>
                    </>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
