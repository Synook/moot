// Admin players table row: grants, quotas, boot/disable/delete controls, and export link.

import { useRef, useState, type FormEvent } from "react";
import {
  api,
  errorText,
  MAX_REASON,
  playerExportPath,
  whenLabel,
  type AdminPlayer,
  type Grant,
  type ObjectsFate,
  type PlayerDeleted,
  type QuotaKind,
} from "../../moot";
import { DeleteAccount } from "../auth/DeleteAccount";
import { StatusDot } from "../common/StatusDot";
import { ObjChip } from "../objects/ObjChip";
import styles from "./AdminPane.module.css";
import { identityLabel, parseQuota, QUOTA_NAMES, withGrant } from "./adminHelpers";
import { GrantBoxes } from "./SettingsForm";

function QuotaCell({
  player,
  kind,
  used,
  own,
  defaultLimit,
  unbound,
  onSaved,
}: {
  player: AdminPlayer;
  kind: QuotaKind;
  /** Current count owned or scheduled, if reported by the server. */
  used?: number;
  /** Per-player override limit, or null to use the world default. */
  own: number | null;
  defaultLimit?: number;
  unbound: boolean;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const limit = unbound ? undefined : (own ?? defaultLimit);
  const full = limit !== undefined && used !== undefined && used >= limit;
  const names = QUOTA_NAMES[kind];

  async function save(e: FormEvent) {
    e.preventDefault();
    const parsed = parseQuota(text, kind);
    if ("error" in parsed) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    try {
      await api.setPlayerQuota(player.id, kind, parsed.value);
      setEditing(false);
      setError(null);
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <td className={styles.objects}>
      {editing ? (
        <form className={styles.quotaForm} onSubmit={save} aria-label={`${names.form} ${player.login}`} noValidate>
          <span>
            {used !== undefined && `${used} of `}
            <input
              className={`field ${styles.number}`}
              type="number"
              min={0}
              step={1}
              inputMode="numeric"
              aria-label={names.field.replace("{login}", player.login)}
              placeholder={defaultLimit === undefined ? "default" : `default, ${defaultLimit}`}
              value={text}
              autoFocus
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setEditing(false);
              }}
            />
          </span>
          <span className={styles.buttons}>
            <button type="submit" className="button primary" disabled={busy}>
              Save
            </button>
            <button type="button" className="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </span>
          <span className={styles.hint}>Empty for the default.</span>
          {error && (
            <p className="problem" role="alert">
              {error}
            </p>
          )}
        </form>
      ) : (
        <span className={styles.quota}>
          {(used !== undefined || limit !== undefined) && (
            <span data-full={full}>
              {used !== undefined ? `${used}${limit !== undefined ? ` of ${limit}` : ""}` : limit}
            </span>
          )}
          {unbound ? (
            <span className="muted">a wizard, no limit</span>
          ) : (
            own === null && <span className="muted">default</span>
          )}
          <button
            type="button"
            className="link"
            aria-label={`${names.change} ${player.login}`}
            onClick={() => {
              setText(own === null ? "" : String(own));
              setError(null);
              setEditing(true);
            }}
          >
            change
          </button>
        </span>
      )}
    </td>
  );
}

export function PlayerRow({
  player,
  defaultQuota,
  defaultSchedules,
  unbound,
  schedulesShown,
  grantsShown,
  identityShown,
  statusShown,
  accountShown,
  wizard,
  onSaved,
  onDeleted,
}: {
  player: AdminPlayer;
  defaultQuota?: number;
  /** World default schedule quota, if supported by the server. */
  defaultSchedules?: number;
  /** True when the player is a wizard and exempt from quotas. */
  unbound: boolean;
  /** Whether the Schedules column is displayed. */
  schedulesShown: boolean;
  /** Whether the Grants column is displayed. */
  grantsShown: boolean;
  /** Whether the external identity ("Logs in with") column is displayed. */
  identityShown: boolean;
  /** Whether the online Status column is displayed. */
  statusShown: boolean;
  /** Whether the Account controls column is displayed. */
  accountShown: boolean;
  /** Whether the current viewer is a wizard. */
  wizard: boolean;
  onSaved: () => void;
  /** Called after deleting the account with the server's deletion summary. */
  onDeleted?: (done: PlayerDeleted | undefined) => void;
}) {
  const [granting, setGranting] = useState<string[] | null>(null); // optimistic grants while saving
  const [grantError, setGrantError] = useState<string | null>(null);
  const held = granting ?? player.grants ?? [];

  async function grant(g: Grant, on: boolean) {
    const next = withGrant(held, g, on);
    setGranting(next);
    setGrantError(null);
    try {
      await api.setPlayerGrants(player.id, next);
      onSaved();
    } catch (err) {
      setGrantError(`Not changed: ${errorText(err)}`);
    } finally {
      setGranting(null);
    }
  }

  return (
    <tr>
      <th scope="row">
        <StatusDot status={player.status} />
        <ObjChip id={player.id} name={player.name} />
        {Array.isArray(player.former_names) && player.former_names.length > 0 && (
          <span className={styles.former}>
            Earlier names:{" "}
            {player.former_names.map((f, i) => (
              <span key={i}>
                {i === 0 ? "" : i === player.former_names!.length - 1 ? " and " : ", "}
                <span title={`Until ${whenLabel(f.until)}`}>{f.name}</span>
              </span>
            ))}
          </span>
        )}
      </th>
      <td>
        <code>{player.login}</code>
      </td>
      <QuotaCell
        player={player}
        kind="objects"
        used={player.objects}
        own={player.quota.objects}
        defaultLimit={defaultQuota}
        unbound={unbound}
        onSaved={onSaved}
      />
      {schedulesShown && (
        <QuotaCell
          player={player}
          kind="schedules"
          used={typeof player.schedules === "number" ? player.schedules : undefined}
          own={player.quota.schedules ?? null}
          defaultLimit={defaultSchedules}
          unbound={unbound}
          onSaved={onSaved}
        />
      )}
      {grantsShown && (
        <td className={styles.grantsCell} aria-label={`Grants of ${player.login}`}>
          {Array.isArray(player.grants) ? (
            <GrantBoxes
              held={held}
              wizard={wizard}
              disabled={granting !== null}
              onChange={(g, on) => void grant(g, on)}
            />
          ) : (
            <span className="muted">unknown</span>
          )}
          {grantError && (
            <p className="problem" role="alert">
              {grantError}
            </p>
          )}
        </td>
      )}
      {identityShown && (
        <td aria-label={`How ${player.login} logs in`}>
          {player.identity ? identityLabel(player.identity) : <span className="muted">a password</span>}
        </td>
      )}
      {statusShown && (
        <td aria-label={`How ${player.login} is`}>
          {player.status ?? <span className="muted">unknown</span>}
        </td>
      )}
      <td title={player.created_at === null ? undefined : `Joined ${whenLabel(player.created_at)}`}>
        {player.last_seen === null ? <span className="muted">never</span> : whenLabel(player.last_seen)}
      </td>
      {accountShown && <AccountCell player={player} onSaved={onSaved} onDeleted={onDeleted} />}
    </tr>
  );
}

/** Format a singular or plural noun count (for example, "1 object", "3 objects"). */
const count = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

/** Summary banner shown after deleting a player account (reassigned toad, recycled count, returned items). */
export function DeletedNotice({ login, done }: { login: string; done?: PlayerDeleted }) {
  return (
    <p className={styles.deleted} role="status">
      Deleted {login}.
      {done?.toad && (
        <>
          {" "}
          What they owned{done.kept > 0 && ` (${count(done.kept, "object")})`} stays with{" "}
          <ObjChip id={done.toad.id} name={done.toad.name} />.
        </>
      )}
      {done && done.recycled > 0 && ` ${count(done.recycled, "object")} recycled.`}
      {done &&
        !done.toad &&
        done.kept > 0 &&
        ` A wizard now owns ${count(done.kept, "object")} that others made things from.`}
      {done && done.returned > 0 && ` ${count(done.returned, "thing")} they carried that others own went home.`}
    </p>
  );
}

/** Account management cell: disable toggle with reason, Boot, Export, and Delete controls. */
function AccountCell({
  player,
  onSaved,
  onDeleted,
}: {
  player: AdminPlayer;
  onSaved: () => void;
  onDeleted?: (done: PlayerDeleted | undefined) => void;
}) {
  const [disabling, setDisabling] = useState<boolean | null>(null); // optimistic disable state while saving
  // Hold the last saved value until the refreshed player row arrives so the checkbox does not flicker back.
  const [saved, setSaved] = useState<{ on: boolean; row: AdminPlayer } | null>(null);
  const [status, setStatus] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [reason, setReason] = useState(player.disabled_reason ?? "");
  const [shownReason, setShownReason] = useState(player.disabled_reason); // last server reason synced into input
  const deleteButton = useRef<HTMLButtonElement>(null);
  if (saved && saved.row !== player) setSaved(null); // clear override once refreshed player arrives
  const disabled = disabling ?? saved?.on ?? player.disabled === true;

  // Sync the reason input when refreshed player data arrives.
  if (player.disabled_reason !== shownReason) {
    setShownReason(player.disabled_reason);
    setReason(player.disabled_reason ?? "");
  }

  /** Toggle the player's disabled state, sending the reason when disabling. */
  async function disable(on: boolean) {
    setDisabling(on);
    setStatus(null);
    try {
      await api.setPlayerDisabled(player.id, on, on && reason.trim() ? reason.trim() : undefined);
      setSaved({ on, row: player });
      onSaved();
    } catch (err) {
      setStatus({ text: `Not changed: ${errorText(err)}`, tone: "error" });
    } finally {
      setDisabling(null);
    }
  }

  /** Save the disable reason on Enter, disabling the account first if still enabled. */
  async function saveReason() {
    if (!player.disabled) return void disable(true);
    if (reason.trim() === (player.disabled_reason ?? "")) return;
    setDisabling(true);
    setStatus(null);
    try {
      await api.setPlayerDisabled(player.id, true, reason.trim());
      setStatus({ text: "Saved why.", tone: "ok" });
      onSaved();
    } catch (err) {
      setStatus({ text: `Not saved: ${errorText(err)}`, tone: "error" });
    } finally {
      setDisabling(null);
    }
  }

  async function boot() {
    setBusy(true);
    setStatus(null);
    try {
      await api.bootPlayer(player.id);
      setStatus({ text: "Booted. They are disconnected everywhere until they reconnect.", tone: "ok" });
    } catch (err) {
      setStatus({ text: `Not booted: ${errorText(err)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  async function remove(objects: ObjectsFate) {
    const done = await api.deletePlayer(player.id, objects);
    setDeleting(false);
    if (onDeleted) onDeleted(done && typeof done === "object" ? done : undefined);
    else onSaved();
  }

  return (
    <td className={styles.account} aria-label={`Account of ${player.login}`}>
      {/* Keep account controls on one line; the table container scrolls horizontally. */}
      <div className={styles.accountLine}>
        <div className={styles.disable}>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={disabled}
              disabled={disabling !== null}
              onChange={(e) => void disable(e.target.checked)}
            />
            Disabled
          </label>
          <input
            className={`field ${styles.reason}`}
            aria-label={`Why ${player.login} is disabled`}
            title="Why they can't log in. Enter saves it."
            placeholder="Why, then Enter"
            maxLength={MAX_REASON}
            value={reason}
            disabled={disabling !== null}
            onChange={(e) => setReason(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
              e.preventDefault();
              void saveReason();
            }}
          />
        </div>
        <span className={styles.buttons}>
          <button
            type="button"
            className="button"
            disabled={busy}
            aria-label={`Boot ${player.login}`}
            title="Disconnect them everywhere until they reconnect"
            onClick={() => void boot()}
          >
            Boot
          </button>
          {/* Direct file download link handled by the browser. */}
          <a className="button" href={playerExportPath(player.id)} download aria-label={`Export ${player.login}`}>
            Export
          </a>
          <button
            ref={deleteButton}
            type="button"
            className="button danger"
            aria-label={`Delete ${player.login}`}
            aria-haspopup="dialog"
            onClick={() => {
              setStatus(null);
              setDeleting(true);
            }}
          >
            Delete
          </button>
        </span>
      </div>
      {status && (
        <p
          className={status.tone === "error" ? "problem" : styles.done}
          role={status.tone === "error" ? "alert" : "status"}
        >
          {status.text}
        </p>
      )}
      {deleting && (
        <DeleteAccount
          own={false}
          name={player.name}
          login={player.login}
          askPassword={false}
          onDelete={remove}
          onClose={() => {
            setDeleting(false);
            deleteButton.current?.focus();
          }}
        />
      )}
    </td>
  );
}
