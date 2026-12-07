// Workspace subcomponents: pane tabs, editor tabs/panels, loading fallback, and terms banner.

import { useCallback, useState } from "react";
import { reloadPage } from "../../buildChunk";
import { api, errorText, IN_GUIDE_TAB, TERMS_PATH, type Builtin, type ObjId, type OpenGuide } from "../../moot";
import { IconButton } from "../common/icons";
import { TextEditor } from "../editor/TextEditor";
import { VerbEditor, type EditorState, type SavedVerb, type VerbEditorHandle } from "../editor/VerbEditor";
import styles from "./Workspace.module.css";
import { reportsLabel, type OpenTab } from "./workspaceHelpers";

/** Loading placeholder and error/reload fallback shown while `buildChunk` is fetching. */
export function PaneLoading({ pane, failed }: { pane: string; failed: boolean }) {
  if (!failed) return <p className={styles.loading}>Opening…</p>;
  return (
    <div className={`${styles.loading} ${styles.notLoaded}`}>
      <p className="problem" role="alert">
        The {pane} pane did not load. Reload the page to try again.
      </p>
      <button type="button" className="button" onClick={reloadPage}>
        Reload
      </button>
    </div>
  );
}

/** Pending report count badge, exposed to assistive tech via `aria-describedby`. */
export function Count({ id, n }: { id: string; n: number }) {
  return (
    <span id={id} className={styles.count} title={reportsLabel(n)}>
      <span aria-hidden="true">{n}</span>
      <span className="visually-hidden">{reportsLabel(n)}</span>
    </span>
  );
}

/** Tab bar switching views within a pane, with optional count badges. */
export function PaneTabs<T extends string>({
  label,
  tabs,
  current,
  onChoose,
}: {
  label: string;
  tabs: { id: T; label: string; count?: number }[];
  current: T;
  onChoose: (id: T) => void;
}) {
  return (
    <div className={styles.paneTabs} role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          id={`tab-${t.id}`}
          aria-controls={`panel-${t.id}`}
          aria-selected={current === t.id}
          className={styles.paneTab}
          onClick={() => onChoose(t.id)}
          {...(t.count ? { "aria-label": t.label, "aria-describedby": `tab-${t.id}-count` } : {})}
        >
          {t.label}
          {t.count ? <Count id={`tab-${t.id}-count`} n={t.count} /> : null}
        </button>
      ))}
    </div>
  );
}

/** Horizontally scrollable tab bar for open verbs and properties, showing unsaved dots and close buttons. */
export function EditorTabs({
  tabs,
  active,
  states,
  onChoose,
  onClose,
}: {
  tabs: readonly OpenTab[];
  active: number | null;
  states: ReadonlyMap<number, EditorState>;
  onChoose: (key: number) => void;
  onClose: (key: number) => void;
}) {
  return (
    <div
      id="editor-tabs"
      className={`${styles.paneTabs} ${styles.editorTabs}`}
      role="tablist"
      aria-label="Open in the editor"
    >
      {tabs.map((t) => {
        const label = states.get(t.key)?.label ?? t.label;
        const dirty = states.get(t.key)?.dirty === true;
        return (
          <span key={t.key} className={styles.editorTab} data-active={t.key === active || undefined}>
            <button
              type="button"
              role="tab"
              id={`editor-tab-${t.key}`}
              aria-controls={`editor-panel-${t.key}`}
              aria-selected={t.key === active}
              className={styles.paneTab}
              onClick={() => onChoose(t.key)}
            >
              {label}
              {dirty && " ●"}
            </button>
            <IconButton
              icon="close"
              className={styles.tabClose}
              label={`Close ${label}`}
              title="Close this tab"
              onClick={() => onClose(t.key)}
            />
          </span>
        );
      })}
    </div>
  );
}

/**
 * Mounted panel for a single open verb or property tab, kept hidden when inactive to preserve unsaved drafts.
 * Restored tabs wire `onGone` to auto-close on 404; verb tabs also wire `onDeleted`, completions, and guide links.
 */
export function EditorTabPanel({
  tab,
  active,
  onView,
  viewer,
  wizard,
  builtins,
  onGuide,
  maximized,
  onMaximize,
  onState,
  onSaved,
  onTabSaved,
  onVerbSaved,
  onClose,
  onGone,
  onDeleted,
  register,
}: {
  tab: OpenTab;
  active: boolean;
  /** Whether the enclosing Editor pane is visible; combined with `active` to gate schedule polling. */
  onView: boolean;
  viewer: ObjId;
  wizard: boolean;
  builtins: readonly Builtin[];
  onGuide: OpenGuide;
  maximized: boolean;
  onMaximize?: () => void;
  onState: (key: number, state: EditorState) => void;
  onSaved: () => void;
  onTabSaved: (key: number) => void;
  /** Called when this verb's source is saved so sibling tabs can recheck stale diagnostics. */
  onVerbSaved: (key: number, saved: SavedVerb) => void;
  onClose: (key: number) => void;
  onGone: (key: number) => void;
  onDeleted: (key: number) => void;
  register: (key: number, handle: VerbEditorHandle | null) => void;
}) {
  const { key } = tab;
  const state = useCallback((now: EditorState) => onState(key, now), [onState, key]);
  const close = useCallback(() => onClose(key), [onClose, key]);
  const gone = useCallback(() => onGone(key), [onGone, key]);
  const deleted = useCallback(() => onDeleted(key), [onDeleted, key]);
  const savedHere = useCallback(() => {
    onTabSaved(key);
    onSaved();
  }, [onTabSaved, onSaved, key]);
  const own = useCallback((handle: VerbEditorHandle | null) => register(key, handle), [register, key]);
  const verbSaved = useCallback((saved: SavedVerb) => onVerbSaved(key, saved), [onVerbSaved, key]);
  const shared = { onStateChange: state, onSaved: savedHere, onClose: close, maximized, onMaximize };
  return (
    <div
      id={`editor-panel-${key}`}
      role="tabpanel"
      aria-labelledby={`editor-tab-${key}`}
      className={styles.editorPanel}
      hidden={!active}
    >
      {tab.kind === "text" ? (
        <TextEditor
          ref={own}
          target={tab.target}
          wizard={wizard}
          {...shared}
          onGone={tab.restored ? gone : undefined}
        />
      ) : (
        <VerbEditor
          ref={own}
          target={tab.target}
          viewer={viewer}
          wizard={wizard}
          builtins={builtins}
          onGuide={onGuide}
          onView={active && onView}
          {...shared}
          onVerbSaved={verbSaved}
          onGone={tab.restored ? gone : undefined}
          onDeleted={deleted}
        />
      )}
    </div>
  );
}

/** Banner prompting the player to review and accept updated terms of service. */
export function TermsChanged({ onAccepted }: { onAccepted: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function accept() {
    setBusy(true);
    setProblem(null);
    try {
      await api.acceptTerms();
      await onAccepted(); // refresh session so the banner clears once accepted
    } catch (error) {
      setProblem(`Not accepted: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={styles.terms} role="region" aria-label="The terms">
      <p>
        The terms have changed.{" "}
        <a href={TERMS_PATH} {...IN_GUIDE_TAB}>
          Read them
        </a>
      </p>
      <button type="button" className={`button primary${busy ? " busy" : ""}`} disabled={busy} onClick={accept}>
        Accept
      </button>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
