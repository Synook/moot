// Admin invitations section: form to create single-use, multi-use, or unlimited
// invites and list existing invites with copy-link and confirmed revoke actions.
// Hidden automatically when the server does not support invites (404).

import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  api,
  englishList,
  errorText,
  inviteLink,
  noSuchRoute,
  toDate,
  whenLabel,
  type Invite,
  type InviteId,
  type NewInvite,
} from "../../moot";
import { useConfirm } from "../common/Confirm";
import styles from "./Invites.module.css";
import { ObjChip } from "../objects/ObjChip";

interface Props {
  /** Whether the section is visible; reloads when activated. */
  active: boolean;
  /** Counter incremented to trigger a manual refresh. */
  refresh?: number;
}

/** Maximum invitee logins shown before collapsing the remainder into "and N more". */
export const USED_BY_SHOWN = 3;

type Uses = "single" | "some" | "unlimited";

/** Format remaining uses ("2 uses left", "1 use left", "used up", or "unlimited"). */
export function usesLabel(left: number | null): string {
  if (left === null) return "unlimited";
  if (left <= 0) return "used up";
  return `${left} ${left === 1 ? "use" : "uses"} left`;
}

/** Format invite expiration ("never expires", "expires …", or "expired …"). */
export function expiryLabel(when: Invite["expires_at"], now = Date.now()): string {
  if (when === null || when === undefined) return "never expires";
  const date = toDate(when);
  if (date && date.getTime() <= now) return `expired ${whenLabel(when)}`;
  return `expires ${whenLabel(when)}`;
}

/** Format the list of logins that redeemed an invite. */
export function usedByLabel(logins: readonly string[], shown = USED_BY_SHOWN): string {
  if (logins.length === 0) return "nobody yet";
  if (logins.length <= shown) return englishList(logins);
  return `${logins.slice(0, shown).join(", ")} and ${logins.length - shown} more`;
}

/** Maximum uses and expiration days accepted by the server. */
export const MAX_USES = 1000;
export const MAX_DAYS = 3650;

/** Parse a positive integer in [1, max], or return null if invalid. */
function wholeNumber(text: string, max: number): number | null {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) && Number(trimmed) >= 1 && Number(trimmed) <= max ? Number(trimmed) : null;
}

export function Invites({ active, refresh = 0 }: Props) {
  const [invites, setInvites] = useState<Invite[] | null>(null);
  const [missing, setMissing] = useState(false); // server returned 404 for invites
  const [problem, setProblem] = useState<string | null>(null);
  const seq = useRef(0);

  const load = useCallback(() => {
    const n = ++seq.current;
    return api.invites().then(
      (found) => {
        if (n !== seq.current) return;
        setInvites(Array.isArray(found) ? found : []);
        setProblem(null);
      },
      (error) => {
        if (n !== seq.current) return;
        if (noSuchRoute(error)) setMissing(true);
        else setProblem(`Could not list the invites: ${errorText(error)}`);
      },
    );
  }, []);

  useEffect(() => {
    if (active && !missing) void load();
  }, [active, refresh, missing, load]);

  if (missing) return null;

  return (
    <section className={styles.invites} aria-labelledby="invites-heading">
      <h3 id="invites-heading" className={styles.sectionHead}>
        Invites
      </h3>
      {/* Prepend newly created invites to match the server's newest-first ordering. */}
      <NewInviteForm onMade={(made) => setInvites((all) => [made, ...(all ?? [])])} />
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {invites &&
        (invites.length === 0 ? (
          <p className="muted">There are no invites.</p>
        ) : (
          <ul className={styles.list} aria-label="Invites">
            {invites.map((invite) => (
              <InviteItem
                key={invite.id}
                invite={invite}
                onRevoked={(id) => setInvites((all) => all && all.filter((i) => i.id !== id))}
              />
            ))}
          </ul>
        ))}
    </section>
  );
}

function NewInviteForm({ onMade }: { onMade: (invite: Invite) => void }) {
  const id = useId();
  const [uses, setUses] = useState<Uses>("single");
  const [count, setCount] = useState("5");
  const [days, setDays] = useState("7");
  const [note, setNote] = useState("");
  const [status, setStatus] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [busy, setBusy] = useState(false);

  async function make(e: FormEvent) {
    e.preventDefault();
    const many = uses === "some" ? wholeNumber(count, MAX_USES) : null;
    if (uses === "some" && many === null) {
      setStatus({ text: `The number of uses is a whole number from 1 to ${MAX_USES}.`, tone: "error" });
      return;
    }
    const lasts = days.trim() === "" ? null : wholeNumber(days, MAX_DAYS);
    if (days.trim() !== "" && lasts === null) {
      setStatus({
        text: `It expires after a whole number of days from 1 to ${MAX_DAYS}. Leave it empty for never.`,
        tone: "error",
      });
      return;
    }
    const invite: NewInvite = {
      uses: uses === "single" ? 1 : uses === "some" ? many : null,
      expires_in_days: lasts,
      note: note.trim(),
    };
    setBusy(true);
    try {
      const made = await api.createInvite(invite);
      onMade(made);
      setNote("");
      setStatus({ text: `Made ${made.code}. Copy its link below.`, tone: "ok" });
    } catch (error) {
      setStatus({ text: `Not made: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className={styles.form} aria-label="New invite" onSubmit={make} noValidate>
      <fieldset className={styles.uses}>
        <legend>Sign-ups it admits</legend>
        <label className={styles.choice}>
          <input type="radio" name={`${id}-uses`} checked={uses === "single"} onChange={() => setUses("single")} />
          Single use
        </label>
        <span className={styles.choice}>
          <label className={styles.choice}>
            <input type="radio" name={`${id}-uses`} checked={uses === "some"} onChange={() => setUses("some")} />A
            number of uses
          </label>
          <input
            className={`field ${styles.number}`}
            type="number"
            min={1}
            max={MAX_USES}
            step={1}
            inputMode="numeric"
            aria-label="Number of uses"
            value={count}
            disabled={uses !== "some"}
            onChange={(e) => setCount(e.target.value)}
          />
        </span>
        <label className={styles.choice}>
          <input
            type="radio"
            name={`${id}-uses`}
            checked={uses === "unlimited"}
            onChange={() => setUses("unlimited")}
          />
          Unlimited
        </label>
      </fieldset>
      <label htmlFor={`${id}-days`}>Days until it expires, empty for never</label>
      <input
        id={`${id}-days`}
        className={`field ${styles.number}`}
        type="number"
        min={1}
        max={MAX_DAYS}
        step={1}
        inputMode="numeric"
        value={days}
        onChange={(e) => setDays(e.target.value)}
      />
      <label htmlFor={`${id}-note`}>Note for whoever follows the link</label>
      <input
        id={`${id}-note`}
        className="field"
        maxLength={200}
        placeholder="Who it is for"
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
          Make invite
        </button>
      </span>
      {status && (
        <p className={styles.status} data-tone={status.tone} role={status.tone === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
    </form>
  );
}

function InviteItem({ invite, onRevoked }: { invite: Invite; onRevoked: (id: InviteId) => void }) {
  const [status, setStatus] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const [confirm, dialog] = useConfirm();
  const link = inviteLink(invite);
  const spent = invite.uses_left !== null && invite.uses_left <= 0;
  const expired = expiryLabel(invite.expires_at).startsWith("expired");
  const done = invite.valid === false || spent || expired; // no longer redeemable

  async function copy() {
    try {
      if (!navigator.clipboard) throw new Error("no clipboard");
      await navigator.clipboard.writeText(link);
      setStatus({ text: "Copied.", tone: "ok" });
    } catch {
      field.current?.focus(); // select the link so the user can copy with Ctrl+C
      field.current?.select();
      setStatus({ text: "Not copied. The link is selected, so press Ctrl+C.", tone: "error" });
    }
  }

  async function revoke() {
    const yes = await confirm({
      title: `Revoke the invite ${invite.code}?`,
      text: "Its link stops working. No one else can sign up with it.",
      action: "Revoke",
    });
    if (!yes) return;
    setBusy(true);
    try {
      await api.revokeInvite(invite.id);
      onRevoked(invite.id);
    } catch (error) {
      setStatus({ text: `Not revoked: ${errorText(error)}`, tone: "error" });
      setBusy(false);
    }
  }

  return (
    <li className={styles.item} aria-label={`Invite ${invite.code}`} data-done={done || undefined}>
      <div className={styles.itemHead}>
        <code className={styles.code}>{invite.code}</code>
        {invite.note && <span className={styles.itemNote}>{invite.note}</span>}
      </div>
      <div className={styles.linkRow}>
        <input
          ref={field}
          className="field mono"
          readOnly
          aria-label={`Link of ${invite.code}`}
          value={link}
          onFocus={(e) => e.target.select()}
        />
        <button type="button" className="button" onClick={() => void copy()}>
          Copy link
        </button>
      </div>
      <p className={styles.facts}>
        <span data-tone={spent ? "bad" : undefined}>{usesLabel(invite.uses_left)}</span>
        <span data-tone={expired ? "bad" : undefined}>{expiryLabel(invite.expires_at)}</span>
        <span>
          made
          {invite.created_at !== undefined && invite.created_at !== null && ` ${whenLabel(invite.created_at)}`} by{" "}
          <ObjChip id={invite.created_by.id} name={invite.created_by.name} compact />
        </span>
      </p>
      <p
        className={styles.usedBy}
        title={invite.used_by.length > USED_BY_SHOWN ? invite.used_by.join(", ") : undefined}
      >
        Used by {usedByLabel(invite.used_by)}
      </p>
      <span className={styles.buttons}>
        <button
          type="button"
          className="button danger"
          disabled={busy}
          aria-label={`Revoke ${invite.code}`}
          aria-haspopup="dialog"
          onClick={() => void revoke()}
        >
          Revoke
        </button>
      </span>
      {status && (
        <p className={styles.status} data-tone={status.tone} role={status.tone === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
      {dialog}
    </li>
  );
}
