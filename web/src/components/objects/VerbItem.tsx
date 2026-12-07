// Verb list row inside the object inspector: name, commands, overrides, and permissions.

import { useState } from "react";
import { api, countLabel, errorText, type ObjId, type VerbInfo } from "../../moot";
import { MoreMenu } from "../common/MoreMenu";
import { ObjChip } from "./ObjChip";
import styles from "./ObjectBrowser.module.css";
import type { VerbRequest } from "./ObjectBrowser";
import { PermsEditor, PermsLabel, saveVerbPerms } from "./Perms";

export function VerbItem({
  objectId,
  objectName,
  verb: v,
  canOverride = false,
  schedulable = false,
  onOpenVerb,
  onSaved,
}: {
  objectId: ObjId;
  objectName: string;
  verb: VerbInfo;
  /** Whether the viewer can define verbs on this object (enables overriding inherited verbs). */
  canOverride?: boolean;
  /** Whether the viewer can schedule verbs on this object (passes `on: objectId` for inherited verbs). */
  schedulable?: boolean;
  onOpenVerb: (request: VerbRequest) => void;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [overriding, setOverriding] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const inherited = v.defined_on !== objectId;
  // Include the object name in perms/menu labels so they stay distinct from the verb editor pane's controls.
  const label = `#${v.defined_on}.${v.name}`;
  const moreFor = `More for ${label}`;

  /** Creates an override verb on `objectId` forwarding to the inherited verb, then opens it in the editor. */
  async function override() {
    setOverriding(true);
    setProblem(null);
    try {
      const result = await api.overrideVerb(objectId, v.name);
      if (result.saved === false) {
        setProblem(`Not overridden: its source has ${countLabel(result.diagnostics ?? [])}.`);
        return;
      }
      onOpenVerb({ object: objectId, verb: v.name });
      onSaved();
    } catch (error) {
      setProblem(`Not overridden: ${errorText(error)}`);
    } finally {
      setOverriding(false);
    }
  }

  return (
    <li>
      {/* Verb link, inheritance chip, permissions label, and optional Override menu. */}
      <div className={styles.verbLine}>
        <button
          type="button"
          className="link"
          disabled={!v.readable}
          aria-label={label}
          title={v.readable ? `Open ${label}` : "You can't read this verb"}
          onClick={() =>
            onOpenVerb({ object: v.defined_on, verb: v.name, ...(inherited && schedulable ? { on: objectId } : {}) })
          }
        >
          {v.name}
        </button>
        <span className={styles.verbMeta}>
          {inherited && (
            <>
              on <ObjChip id={v.defined_on} compact />
            </>
          )}{" "}
          <PermsLabel
            subject={`${label} on ${objectName}`}
            perms={v.perms}
            plain
            canChange={v.editable}
            open={editing}
            onToggle={() => setEditing((open) => !open)}
          />
        </span>
        {inherited && canOverride && v.readable && (
          <MoreMenu
            label={`${moreFor} on ${objectName}`}
            title={`${moreFor}: Override`}
            group={`${moreFor} on ${objectName}`}
          >
            {(close) => (
              <button
                type="button"
                className="menu-item"
                disabled={overriding}
                aria-label={`Override ${label}`}
                title={`Give ${objectName} a verb of yours here that passes everything on to this one`}
                onClick={() => {
                  close();
                  void override();
                }}
              >
                Override
              </button>
            )}
          </MoreMenu>
        )}
      </div>
      {v.commands.length > 0 && (
        <ul className={styles.commands} aria-label={`Commands of ${label}`}>
          {v.commands.map((c) => (
            <li key={c}>
              <code>{c}</code>
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <PermsEditor
          kind="verb"
          subject={`${label} on ${objectName}`}
          perms={v.perms}
          onSave={async (perms) => {
            await saveVerbPerms(v.defined_on, v.name, perms, v.commands);
            onSaved();
          }}
          onClose={() => setEditing(false)}
        />
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </li>
  );
}

