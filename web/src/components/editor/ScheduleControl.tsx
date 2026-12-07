// Periodic verb schedule control (interval seconds or 5-field cron) shown inside the
// verb editor for owners and wizards, refreshing automatically after each due run.

import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  errorText,
  noSuchRoute,
  toDate,
  untilLabel,
  whenLabel,
  type ObjId,
  type Schedule,
  type ScheduleChange,
  type Verb,
  type VerbInfo,
} from "../../moot";
import styles from "./ScheduleControl.module.css";

/**
 * Polling interval (ms) for active task views (Tasks pane and verb schedule).
 * Defined here rather than in the lazy-loaded Tasks pane (`buildChunk`) so the editor does not pull in that chunk.
 */
export const TASKS_INTERVAL = 5000;

interface Props {
  object: ObjId;
  verb: string;
  /** Whether the viewer can edit this schedule. */
  editable: boolean;
  /** True when scheduling an inherited verb on a child instance rather than its defining object. */
  inherited?: boolean;
  /** Whether this control is visible; polling runs only while active and the page is visible. */
  active?: boolean;
  /** Polling interval in milliseconds while active. */
  interval?: number;
}

type Found =
  | { state: "asking" }
  | { state: "none" } // server does not support schedules or denied access
  | { state: "known"; schedule: Schedule | null }
  | { state: "failed"; text: string };

/** Delay (ms) after `next_run` before re-fetching, allowing the server to execute the task. */
export const DUE_AFTER = 1000;
/** Maximum 32-bit signed delay for setTimeout; farther runs are picked up by periodic polling. */
const LONGEST_WAIT = 2 ** 31 - 1;

/** Formats an interval in seconds (e.g. "every 90 s", "every 5 min", "every 2 h"). */
export function everyLabel(seconds: number): string {
  if (seconds >= 3600 && seconds % 3600 === 0) return `every ${seconds / 3600} h`;
  if (seconds >= 60 && seconds % 60 === 0) return `every ${seconds / 60} min`;
  return `every ${seconds} s`;
}

/**
 * Returns true if the viewer can see the verb's schedule (verb owner, wizard, or anyone with edit permission).
 * Matches server authorization, which returns 403 for other players even on readable verbs.
 */
export function seesSchedule(verb: Pick<Verb, "owner" | "editable">, viewer?: ObjId, wizard?: boolean): boolean {
  const owner = typeof verb.owner === "number" ? verb.owner : verb.owner.id;
  return verb.editable || wizard === true || (viewer !== undefined && viewer === owner);
}

/**
 * Returns true if the viewer can schedule an inherited verb on a child object:
 * allowed for wizards, the verb owner, or the object owner when the verb has `x` permission.
 */
export function schedulesOn(
  verb: Pick<VerbInfo, "owner" | "perms">,
  thingOwner: ObjId,
  viewer: ObjId,
  wizard: boolean,
): boolean {
  return wizard || verb.owner.id === viewer || (thingOwner === viewer && verb.perms.includes("x"));
}

/** Hint directing players to the Tasks pane for schedules on derived child objects. */
export const childrenNote = (object: ObjId) =>
  `The Tasks pane lists your schedules on what is made from #${object}.`;

/** Section heading for the schedule, including the target object ID when inherited. */
export const scheduleLabel = (object: ObjId, inherited: boolean) => (inherited ? `Schedule on #${object}` : "Schedule");

/** Returns the schedule if it defines `every` or `cron`, or null otherwise. */
function scheduled(schedule: Schedule | null): Schedule | null {
  return schedule && (schedule.every !== null || schedule.cron !== null) ? schedule : null;
}

/** Validates form inputs and builds a ScheduleChange payload, or returns an error message. */
function changeOf(how: "every" | "cron", every: string, cron: string): ScheduleChange | { error: string } {
  if (how === "cron") {
    return cron.trim() ? { cron: cron.trim() } : { error: "Enter a cron expression, such as */5 * * * *." };
  }
  const text = every.trim();
  return /^\d+$/.test(text) && Number(text) >= 1 && Number.isSafeInteger(Number(text))
    ? { every: Number(text) }
    : { error: "Enter a whole number of seconds, 1 or more." };
}

/** Extracts the current schedule's interval or cron payload for re-submitting on resume. */
function again(schedule: Schedule): ScheduleChange {
  return schedule.cron !== null ? { cron: schedule.cron } : { every: schedule.every! };
}

export function ScheduleControl({
  object,
  verb,
  editable,
  inherited = false,
  active = true,
  interval = TASKS_INTERVAL,
}: Props) {
  const id = useId();
  const [found, setFound] = useState<Found>({ state: "asking" });
  const [editing, setEditing] = useState(false);
  const [how, setHow] = useState<"every" | "cron">("every");
  const [every, setEvery] = useState("");
  const [cron, setCron] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  // Track whether the object has derived children so we can show the Tasks pane hint.
  const [children, setChildren] = useState<{ of: ObjId; any: boolean } | null>(null);
  const hasChildren = children !== null && children.of === object && children.any;
  const label = `#${object}.${verb}`;
  // Monotonic sequence counter to ignore stale responses after newer fetches or mutations.
  const seq = useRef(0);

  /** Fetches the current schedule and updates state if no newer request or mutation occurred. */
  const ask = useCallback(() => {
    const n = ++seq.current;
    api.schedule(object, verb).then(
      (schedule) => {
        if (n !== seq.current) return;
        setFound({ state: "known", schedule: scheduled(schedule) });
        setNow(Date.now());
      },
      (error) => {
        if (n !== seq.current) return;
        // Hide the control silently if scheduling is unsupported or forbidden (403).
        if (noSuchRoute(error) || (error instanceof ApiError && error.status === 403)) setFound({ state: "none" });
        else if (error instanceof ApiError && error.status === 404) setFound({ state: "known", schedule: null });
        else setFound({ state: "failed", text: `Could not ask for its schedule: ${errorText(error)}` });
      },
    );
  }, [object, verb]);

  useEffect(() => {
    let cancelled = false;
    api.object(object).then(
      (info) => {
        if (!cancelled) setChildren({ of: object, any: info.children.length > 0 });
      },
      () => undefined, // ignore errors; omit children hint when unknown
    );
    return () => {
      cancelled = true;
    };
  }, [object]);

  // Fetch immediately and poll while active and visible; stop polling after 403/missing route to avoid repeated console errors.
  const refused = found.state === "none";
  useEffect(() => {
    if (!active || refused) return;
    ask();
    const timer = setInterval(() => {
      if (!document.hidden) ask();
    }, interval);
    return () => clearInterval(timer);
  }, [active, refused, interval, ask]);

  const schedule = found.state === "known" ? found.schedule : null;
  // Schedule a one-shot refresh shortly after the next due run.
  const due = schedule?.enabled && schedule.next_run !== null ? toDate(schedule.next_run)?.getTime() : undefined;
  useEffect(() => {
    if (!active || due === undefined) return;
    const wait = Math.max(0, due + DUE_AFTER - Date.now());
    if (wait > LONGEST_WAIT) return;
    const timer = setTimeout(() => {
      if (!document.hidden) ask();
    }, wait);
    return () => clearTimeout(timer);
  }, [active, due, ask]);

  if (found.state === "asking" || found.state === "none") return null;

  function edit() {
    setHow(schedule?.cron ? "cron" : "every");
    setEvery(schedule?.every ? String(schedule.every) : "");
    setCron(schedule?.cron ?? "");
    setProblem(null);
    setEditing(true);
  }

  /** Submits a schedule update to the server, prefixing any error message with `refused`. */
  async function send(change: ScheduleChange, refused: string): Promise<boolean> {
    setBusy(true);
    setProblem(null);
    seq.current++; // invalidate in-flight fetches
    try {
      const saved = await api.setSchedule(object, verb, change);
      seq.current++;
      setFound({ state: "known", schedule: scheduled(saved) });
      setNow(Date.now());
      return true;
    } catch (error) {
      setProblem(`${refused}: ${errorText(error)}`);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    const change = changeOf(how, every, cron);
    if ("error" in change) {
      setProblem(change.error);
      return;
    }
    if (await send(change, "Not scheduled")) setEditing(false);
  }

  async function remove() {
    if (!window.confirm(`Remove the schedule of ${label}? It won't run again until you schedule it.`)) return;
    setBusy(true);
    setProblem(null);
    seq.current++;
    try {
      await api.unschedule(object, verb);
      seq.current++;
      setFound({ state: "known", schedule: null });
    } catch (error) {
      setProblem(`Not removed: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  const named = scheduleLabel(object, inherited);
  return (
    <section className={styles.schedule} aria-label={named}>
      <div className={styles.line}>
        <span className={styles.label}>{named}</span>
        {found.state === "failed" ? (
          <span className="problem">{found.text}</span>
        ) : schedule ? (
          <span className={styles.what}>
            {schedule.cron !== null ? (
              <>
                cron <code>{schedule.cron}</code>
              </>
            ) : (
              everyLabel(schedule.every!)
            )}
            <span className="muted">
              {" · "}
              {!schedule.enabled
                ? "paused"
                : schedule.next_run === null
                  ? "next run not known"
                  : `next run ${untilLabel(schedule.next_run, now)} (${whenLabel(schedule.next_run)})`}
            </span>
          </span>
        ) : (
          <span className="muted">Not scheduled.</span>
        )}
        {editable && found.state === "known" && !editing && (
          <span className={styles.buttons}>
            {schedule && !schedule.enabled && (
              <button
                type="button"
                className="link"
                disabled={busy}
                title="Schedule it again as it was"
                onClick={() => void send(again(schedule), "Not resumed")}
              >
                Resume
              </button>
            )}
            <button type="button" className="link" disabled={busy} onClick={edit}>
              {schedule ? "Change" : "Schedule…"}
            </button>
            {schedule && (
              <button type="button" className="link" disabled={busy} onClick={() => void remove()}>
                Remove
              </button>
            )}
          </span>
        )}
      </div>
      {editing && (
        <form className={styles.form} aria-label={`Schedule of ${label}`} onSubmit={save} noValidate>
          <label className={styles.choice}>
            <input
              type="radio"
              name={`${id}-how`}
              checked={how === "every"}
              onChange={() => setHow("every")}
              aria-label="Every so many seconds"
            />
            Every
            <input
              className={`field ${styles.seconds}`}
              type="number"
              min={1}
              step={1}
              inputMode="numeric"
              aria-label="Seconds between runs"
              value={every}
              autoFocus={how === "every"}
              onFocus={() => setHow("every")}
              onChange={(e) => setEvery(e.target.value)}
            />
            seconds
          </label>
          <label className={styles.choice}>
            <input
              type="radio"
              name={`${id}-how`}
              checked={how === "cron"}
              onChange={() => setHow("cron")}
              aria-label="By a cron expression"
            />
            Cron
            <input
              className={`field mono ${styles.cron}`}
              aria-label="Cron expression"
              placeholder="*/5 * * * *"
              spellCheck={false}
              autoCapitalize="none"
              autoCorrect="off"
              value={cron}
              autoFocus={how === "cron"}
              onFocus={() => setHow("cron")}
              onChange={(e) => setCron(e.target.value)}
            />
          </label>
          <span className={styles.buttons}>
            <button type="submit" className={`button primary${busy ? " busy" : ""}`} disabled={busy}>
              Save schedule
            </button>
            <button type="button" className="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </span>
        </form>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {hasChildren && <p className="muted">{childrenNote(object)}</p>}
    </section>
  );
}
