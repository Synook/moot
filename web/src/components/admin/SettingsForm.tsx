// World settings form, core lock toggle, and new-player prototype/feature selectors.

import { useId, useState, type FormEvent } from "react";
import {
  api,
  coreChangesOf,
  errorText,
  GRANTS,
  IN_GUIDE_TAB,
  TERMS_PATH,
  type AdminSettings,
  type AdminSettingsChange,
  type Grant,
  type NewPlayerChoice,
  type ObjId,
} from "../../moot";
import { ChipRow } from "../common/ChipRow";
import { ObjectPicker, type Draft } from "../objects/Fields";
import { ObjChip } from "../objects/ObjChip";
import { MAX_FEATURES, Removable } from "../objects/ObjectControls";
import styles from "./AdminPane.module.css";
import {
  CORE_HINT,
  coreChangeLabel,
  lofty,
  MAX_AGE,
  MAX_CLASSES,
  MAX_MOTD,
  NEW_PLAYER_GRANTS,
  ONLY_WIZARDS,
  parseAddress,
  parseAge,
  parseQuota,
  parseWhole,
  parseWorldName,
  sameGrants,
  withGrant,
} from "./adminHelpers";

export function CoreLock({ locked, changes }: { locked: boolean; changes: AdminSettings["core_changes"] }) {
  const hint = useId();
  const [shown, setShown] = useState({ locked, changes }); // last props synced from server settings
  const [now, setNow] = useState(locked);
  const [said, setSaid] = useState(() => coreChangesOf(changes));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  if (locked !== shown.locked || changes !== shown.changes) {
    // Sync local state when settings are reloaded.
    setShown({ locked, changes });
    setNow(locked);
    setSaid(coreChangesOf(changes));
  }
  const [last, ...earlier] = said;

  async function change(next: boolean) {
    setBusy(true);
    setStatus(null);
    try {
      const saved = await api.setAdminSettings({ core_locked: next });
      setNow(typeof saved?.core_locked === "boolean" ? saved.core_locked : next);
      if (saved && "core_changes" in saved) setSaid(coreChangesOf(saved.core_changes));
      setStatus(
        next
          ? { text: "The core is locked.", tone: "ok" }
          : { text: "The core is unlocked. Lock it again once you are done.", tone: "ok" },
      );
    } catch (error) {
      setStatus({ text: `Not changed: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={styles.settings}>
      <label className={styles.check}>
        <input
          type="checkbox"
          role="switch"
          checked={now}
          disabled={busy}
          aria-describedby={hint}
          onChange={(e) => void change(e.target.checked)}
        />
        Core locked
      </label>
      <span id={hint} className={styles.hint}>
        {CORE_HINT}
      </span>
      {last && <p className={styles.coreChange}>{coreChangeLabel(last)}</p>}
      {earlier.length > 0 && (
        <details className={styles.earlier}>
          <summary>Earlier changes</summary>
          <ul className={styles.changes} aria-label="Earlier changes">
            {earlier.map((c, i) => (
              <li key={i}>{coreChangeLabel(c)}</li>
            ))}
          </ul>
        </details>
      )}
      {status && (
        <p className={styles.status} data-tone={status.tone} role={status.tone === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
    </div>
  );
}

/** Checkbox list for grants; non-wizards cannot toggle `wizard` or `admin`. */
export function GrantBoxes({
  held,
  wizard,
  offered = GRANTS,
  disabled = false,
  onChange,
}: {
  held: readonly string[];
  wizard: boolean;
  offered?: readonly Grant[];
  disabled?: boolean;
  onChange: (grant: Grant, on: boolean) => void;
}) {
  return (
    <span className={styles.grants}>
      {offered.map((g) => {
        const locked = lofty(g) && !wizard;
        return (
          <label key={g} className={styles.check} title={locked ? ONLY_WIZARDS : undefined}>
            <input
              type="checkbox"
              checked={held.includes(g)}
              disabled={disabled || locked}
              onChange={(e) => onChange(g, e.target.checked)}
            />
            {g}
          </label>
        );
      })}
    </span>
  );
}

export function SettingsForm({
  settings,
  wizard,
  onSaved,
}: {
  settings: AdminSettings;
  wizard: boolean;
  onSaved: (settings: AdminSettings) => void;
}) {
  const id = useId();
  const [shown, setShown] = useState(settings); // last server settings snapshot synced into form fields
  const [quota, setQuota] = useState(String(settings.default_quota));
  const [signup, setSignup] = useState(settings.signup);
  const [grants, setGrants] = useState<string[]>(settings.default_grants ?? []);
  const [address, setAddress] = useState(settings.public_url ?? "");
  const [world, setWorld] = useState(settings.world_name ?? "");
  const [age, setAge] = useState(String(settings.min_age ?? 0));
  const [terms, setTerms] = useState(settings.terms ?? "");
  const [motd, setMotd] = useState(settings.motd ?? "");
  const [schedules, setSchedules] = useState(String(settings.default_schedules ?? ""));
  const [minLength, setMinLength] = useState(String(settings.password_min_length ?? ""));
  const [classes, setClasses] = useState(String(settings.password_classes ?? ""));
  const [prototype, setPrototype] = useState<NewPlayerChoice | null>(settings.new_player_prototype ?? null);
  const [features, setFeatures] = useState<NewPlayerChoice[]>(settings.new_player_features ?? []);
  const [status, setStatus] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [busy, setBusy] = useState(false);
  // Feature flags derived from which optional fields the server returned.
  const hasGrants = Array.isArray(settings.default_grants);
  const hasAddress = "public_url" in settings;
  const hasWorldName = typeof settings.world_name === "string";
  const hasAge = typeof settings.min_age === "number";
  const hasTerms = typeof settings.terms === "string";
  const hasMotd = typeof settings.motd === "string";
  const hasSchedules = typeof settings.default_schedules === "number";
  const hasMinLength = typeof settings.password_min_length === "number";
  const hasClasses = typeof settings.password_classes === "number";
  const hasNewPlayers = Array.isArray(settings.new_player_features);

  // Reset form fields whenever a fresh settings object arrives.
  if (settings !== shown) {
    setShown(settings);
    setQuota(String(settings.default_quota));
    setSignup(settings.signup);
    setGrants(settings.default_grants ?? []);
    setAddress(settings.public_url ?? "");
    setWorld(settings.world_name ?? "");
    setAge(String(settings.min_age ?? 0));
    setTerms(settings.terms ?? "");
    setMotd(settings.motd ?? "");
    setSchedules(String(settings.default_schedules ?? ""));
    setMinLength(String(settings.password_min_length ?? ""));
    setClasses(String(settings.password_classes ?? ""));
    setPrototype(settings.new_player_prototype ?? null);
    setFeatures(settings.new_player_features ?? []);
  }

  const quotaChanged = quota.trim() !== String(settings.default_quota);
  const signupChanged = signup !== settings.signup;
  const grantsChanged = hasGrants && !sameGrants(grants, settings.default_grants ?? []);
  const addressChanged = hasAddress && address.trim() !== (settings.public_url ?? "");
  const worldChanged = hasWorldName && world.trim() !== settings.world_name;
  const ageChanged = hasAge && (age.trim() || "0") !== String(settings.min_age);
  const termsChanged = hasTerms && terms.trim() !== (settings.terms ?? "").trim();
  const motdChanged = hasMotd && motd.trim() !== (settings.motd ?? "").trim();
  const schedulesChanged = hasSchedules && schedules.trim() !== String(settings.default_schedules);
  const minLengthChanged = hasMinLength && minLength.trim() !== String(settings.password_min_length);
  const classesChanged = hasClasses && classes.trim() !== String(settings.password_classes);
  const prototypeChanged = hasNewPlayers && (prototype?.id ?? null) !== (settings.new_player_prototype?.id ?? null);
  const featuresChanged =
    hasNewPlayers && !sameIds(features.map((f) => f.id), (settings.new_player_features ?? []).map((f) => f.id));
  const dirty =
    quotaChanged ||
    signupChanged ||
    grantsChanged ||
    addressChanged ||
    worldChanged ||
    ageChanged ||
    termsChanged ||
    motdChanged ||
    schedulesChanged ||
    minLengthChanged ||
    classesChanged ||
    prototypeChanged ||
    featuresChanged;

  async function save(e: FormEvent) {
    e.preventDefault();
    const parsed = parseQuota(quota);
    if ("error" in parsed || parsed.value === null) {
      setStatus({ text: "The default quota is a whole number of objects, such as 100.", tone: "error" });
      return;
    }
    const url = parseAddress(address);
    if (addressChanged && "error" in url) {
      setStatus({ text: url.error, tone: "error" });
      return;
    }
    const name = parseWorldName(world);
    if (worldChanged && "error" in name) {
      setStatus({ text: name.error, tone: "error" });
      return;
    }
    const minAge = parseAge(age);
    if (ageChanged && "error" in minAge) {
      setStatus({ text: minAge.error, tone: "error" });
      return;
    }
    // Let the server enforce tighter bounds (such as password min/max length).
    const wholes = [
      [schedulesChanged, schedules, 0, Number.MAX_SAFE_INTEGER, "The default quota of schedules is a whole number."],
      [minLengthChanged, minLength, 1, 1024, "A password's minimum length is a whole number of characters."],
      [classesChanged, classes, 0, MAX_CLASSES, `A password's classes are a whole number from 0 to ${MAX_CLASSES}.`],
    ] as const;
    const parsedWholes = wholes.map(([changed, text, min, max, what]) => (changed ? parseWhole(text, min, max, what) : null));
    const refused = parsedWholes.find((p) => p !== null && "error" in p);
    if (refused && "error" in refused) {
      setStatus({ text: refused.error, tone: "error" });
      return;
    }
    const [newSchedules, newMinLength, newClasses] = parsedWholes.map((p) => (p && "value" in p ? p.value : null));
    // Send only modified fields so older servers do not reject unsupported keys.
    const change: AdminSettingsChange = {};
    if (quotaChanged) change.default_quota = parsed.value;
    if (signupChanged) change.signup = signup;
    if (grantsChanged) change.default_grants = grants;
    if (addressChanged && "value" in url) change.public_url = url.value;
    if (worldChanged && "value" in name) change.world_name = name.value;
    if (ageChanged && "value" in minAge) change.min_age = minAge.value;
    if (termsChanged) change.terms = terms.trim();
    if (newSchedules !== null) change.default_schedules = newSchedules;
    if (newMinLength !== null) change.password_min_length = newMinLength;
    if (newClasses !== null) change.password_classes = newClasses;
    if (prototypeChanged) change.new_player_prototype = prototype?.id ?? null;
    if (featuresChanged) change.new_player_features = features.map((f) => f.id);
    if (motdChanged) {
      if (motd.trim().length > MAX_MOTD) {
        setStatus({ text: `The message of the day is ${MAX_MOTD} characters at most.`, tone: "error" });
        return;
      }
      change.motd = motd.trim();
    }
    setBusy(true);
    try {
      const saved = await api.setAdminSettings(change);
      // Fall back to merging changed scalar fields when an older server returns an empty body.
      const { new_player_prototype: _prototype, new_player_features: _features, ...same } = change;
      onSaved(saved && typeof saved.default_quota === "number" ? saved : { ...settings, ...same });
      setStatus({ text: "Saved.", tone: "ok" });
    } catch (error) {
      setStatus({ text: `Not saved: ${errorText(error)}`, tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className={styles.settings} aria-label="Settings" onSubmit={save} noValidate>
      {hasWorldName && (
        <>
          <label htmlFor={`${id}-world`}>World name, on the login page and invites</label>
          <input
            id={`${id}-world`}
            className="field"
            maxLength={60}
            value={world}
            onChange={(e) => setWorld(e.target.value)}
          />
        </>
      )}
      <label htmlFor={`${id}-quota`}>Objects a player can own by default</label>
      <input
        id={`${id}-quota`}
        className={`field ${styles.number}`}
        type="number"
        min={0}
        step={1}
        inputMode="numeric"
        value={quota}
        onChange={(e) => setQuota(e.target.value)}
      />
      {hasSchedules && (
        <>
          <label htmlFor={`${id}-schedules`}>Verbs a player can keep scheduled by default</label>
          <input
            id={`${id}-schedules`}
            className={`field ${styles.number}`}
            type="number"
            min={0}
            step={1}
            inputMode="numeric"
            value={schedules}
            onChange={(e) => setSchedules(e.target.value)}
          />
        </>
      )}
      <label className={styles.check}>
        <input type="checkbox" checked={signup} onChange={(e) => setSignup(e.target.checked)} />
        Anyone can sign up
      </label>
      {hasMinLength && (
        <>
          <label htmlFor={`${id}-min-length`}>Minimum password length, in characters</label>
          <input
            id={`${id}-min-length`}
            className={`field ${styles.number}`}
            type="number"
            min={1}
            step={1}
            inputMode="numeric"
            value={minLength}
            onChange={(e) => setMinLength(e.target.value)}
          />
        </>
      )}
      {hasClasses && (
        <>
          <label htmlFor={`${id}-classes`}>
            How many of lowercase, uppercase, digits and symbols a new password needs, 0 for none
          </label>
          <input
            id={`${id}-classes`}
            className={`field ${styles.number}`}
            type="number"
            min={0}
            max={MAX_CLASSES}
            step={1}
            inputMode="numeric"
            value={classes}
            onChange={(e) => setClasses(e.target.value)}
          />
        </>
      )}
      {hasGrants && (
        <fieldset className={styles.fieldset}>
          <legend>A new player starts with</legend>
          <GrantBoxes
            held={grants}
            wizard={wizard}
            offered={NEW_PLAYER_GRANTS}
            onChange={(g, on) => setGrants((held) => withGrant(held, g, on))}
          />
        </fieldset>
      )}
      {hasNewPlayers && (
        <NewPlayers
          prototype={prototype}
          features={features}
          wizard={wizard}
          onPrototype={setPrototype}
          onFeatures={setFeatures}
        />
      )}
      {hasAddress && (
        <>
          <label htmlFor={`${id}-address`}>The world's public address, which invites link to</label>
          <input
            id={`${id}-address`}
            className="field"
            type="url"
            inputMode="url"
            spellCheck={false}
            autoCapitalize="none"
            placeholder="https://moot.example.org (empty: this page's)"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
          />
        </>
      )}
      {hasAge && (
        <>
          <label htmlFor={`${id}-age`}>Minimum age to sign up, 0 for none</label>
          <input
            id={`${id}-age`}
            className={`field ${styles.number}`}
            type="number"
            min={0}
            max={MAX_AGE}
            step={1}
            inputMode="numeric"
            value={age}
            onChange={(e) => setAge(e.target.value)}
          />
        </>
      )}
      {hasTerms && (
        <>
          <span className={styles.labelRow}>
            <label htmlFor={`${id}-terms`}>Terms in markdown, empty for none</label>
            {settings.terms && (
              <a href={TERMS_PATH} {...IN_GUIDE_TAB} aria-label="View the terms">
                View
              </a>
            )}
          </span>
          <textarea
            id={`${id}-terms`}
            className={`field mono ${styles.terms}`}
            rows={6}
            spellCheck
            value={terms}
            onChange={(e) => setTerms(e.target.value)}
          />
          <span className={styles.hint}>
            Everyone who signs up accepts them. A change asks every player to accept them again, in a banner.
          </span>
        </>
      )}
      {hasMotd && (
        <>
          <label htmlFor={`${id}-motd`}>Message of the day in markdown, shown to each player who connects</label>
          <textarea
            id={`${id}-motd`}
            className={`field ${styles.terms}`}
            rows={4}
            spellCheck
            maxLength={MAX_MOTD}
            value={motd}
            onChange={(e) => setMotd(e.target.value)}
          />
          <span className={styles.hint}>
            Paragraphs, line breaks, *emphasis* and [links](https://example.org) are kept. Empty for none.
          </span>
        </>
      )}
      <span className={styles.buttons}>
        <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy || !dirty}>
          Save world settings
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

const sameIds = (a: readonly ObjId[], b: readonly ObjId[]) => a.length === b.length && a.every((x, i) => x === b[i]);

/** Hint copy for the new-player prototype and starter feature settings. */
export const NEW_PLAYERS_HINT = "These apply to new players only, not to players made before.";
export const PROTOTYPE_HINT = "Every new player has its verbs and messages.";
export const FEATURES_HINT = "Their commands work for every new player anywhere.";
export const NEW_PLAYERS_WIZARDS = "Only a wizard can change these.";
/** Fallback copy appended to server validation warnings for broken choices. */
export const PROTOTYPE_MEANWHILE = "Meanwhile, new players are made from the generic player.";
export const FEATURE_MEANWHILE = "Meanwhile, new players start without it.";

/**
 * Settings fieldset for configuring the new-player prototype and starter
 * features. Surfaces server validation warnings on broken choices and renders
 * read-only for non-wizard admins.
 */
export function NewPlayers({
  prototype,
  features,
  wizard,
  onPrototype,
  onFeatures,
}: {
  prototype: NewPlayerChoice | null;
  features: NewPlayerChoice[];
  wizard: boolean;
  onPrototype: (choice: NewPlayerChoice | null) => void;
  onFeatures: (choices: NewPlayerChoice[]) => void;
}) {
  const id = useId();
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const chosen = (draft: Draft): NewPlayerChoice | null =>
    draft.kind === "obj" && draft.id !== null ? { id: draft.id, name: draft.name ?? null, problem: null } : null;

  function add(draft: Draft) {
    const thing = chosen(draft);
    setProblem(null);
    if (thing === null) return;
    if (features.some((f) => f.id === thing.id)) setProblem(`#${thing.id} is one of them already.`);
    else if (features.length >= MAX_FEATURES) setProblem(`A player has ${MAX_FEATURES} features at most.`);
    else onFeatures([...features, thing]);
  }

  return (
    <fieldset className={`${styles.fieldset} ${styles.newPlayers}`} aria-describedby={`${id}-hint`}>
      <legend>New players</legend>
      <span id={`${id}-hint`} className={styles.hint}>
        {NEW_PLAYERS_HINT}
        {!wizard && ` ${NEW_PLAYERS_WIZARDS}`}
      </span>
      <label htmlFor={`${id}-prototype`}>Made from</label>
      <ObjectPicker
        id={`${id}-prototype`}
        name="what new players are made from"
        none="The generic player"
        choice={{ kind: "obj", id: prototype?.id ?? null, name: prototype?.name ?? undefined }}
        disabled={!wizard}
        aria-describedby={`${id}-prototype-hint`}
        onChange={(draft) => onPrototype(chosen(draft))}
      />
      <span id={`${id}-prototype-hint`} className={styles.hint}>
        {PROTOTYPE_HINT}
      </span>
      {prototype?.problem && (
        <p className={styles.choiceProblem}>
          {prototype.problem} {PROTOTYPE_MEANWHILE}
        </p>
      )}
      <span id={`${id}-features`} className={styles.subhead}>
        Features they start with
      </span>
      {features.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <ChipRow items={features} label="Features new players start with">
          {(f) =>
            wizard ? (
              <Removable
                key={f.id}
                id={f.id}
                from="the features new players start with"
                onRemove={() => onFeatures(features.filter((g) => g.id !== f.id))}
              />
            ) : (
              <li key={f.id}>
                <ObjChip id={f.id} name={f.name ?? undefined} />
              </li>
            )
          }
        </ChipRow>
      )}
      {features
        .filter((f) => f.problem)
        .map((f) => (
          <p key={f.id} className={styles.choiceProblem}>
            {f.problem} {FEATURE_MEANWHILE}
          </p>
        ))}
      {wizard &&
        (adding ? (
          <div className={styles.addFeature}>
            <label htmlFor={`${id}-add`}>Add a feature</label>
            <ObjectPicker
              id={`${id}-add`}
              name="a feature for new players"
              choice={{ kind: "obj", id: null }}
              onChange={add}
            />
            <span className={styles.buttons}>
              <button type="button" className="button" onClick={() => setAdding(false)}>
                Done
              </button>
            </span>
          </div>
        ) : (
          <span className={styles.buttons}>
            <button type="button" className="button" onClick={() => setAdding(true)}>
              Add a feature…
            </button>
          </span>
        ))}
      <span className={styles.hint}>{FEATURES_HINT}</span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </fieldset>
  );
}

