// Tasks pane displaying waiting (suspended, forked, and scheduled) tasks with periodic polling.
// Clicking a task opens its defining verb in the editor; owners can resume their own paused schedules
// (resuming reassigns schedule ownership on the server, so wizards/admins cannot resume others' schedules).
// Wizards and admins also see per-owner filtering and connected-player quota usage when supported.

import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  api,
  ApiError,
  errorText,
  noSuchRoute,
  refLabel,
  untilLabel,
  whenLabel,
  type Allowance,
  type ObjId,
  type PlayerUsage,
  type ScheduleChange,
  type Task,
  type TaskId,
  type TaskKind,
  type When,
} from "../../moot";
import type { VerbRequest } from "../objects/ObjectBrowser";
import { useConfirm } from "../common/Confirm";
import { IconButton } from "../common/icons";
import { TASKS_INTERVAL } from "../editor/ScheduleControl";
import { StatusDot } from "../common/StatusDot";
import styles from "./TasksPane.module.css";

const GROUPS: readonly { kind: TaskKind; label: string }[] = [
  { kind: "suspended", label: "Suspended" },
  { kind: "forked", label: "Forked" },
  { kind: "schedule", label: "Scheduled" },
];

/** Visibility scope for the task list: own tasks only, wizard (all players), or admin (non-staff players). */
export type Oversight = "own" | "wizard" | "admin";

/** Explanatory banner shown in wizard and admin oversight modes. */
const OVERSIGHT_TEXT: Record<Exclude<Oversight, "own">, string> = {
  wizard: "You see every player's tasks and can stop any of them.",
  admin: "You see the tasks of every player who is not a wizard or an admin. You can stop them.",
};

interface Props {
  /** Poll for task updates only while the pane is visible. */
  active: boolean;
  /** Current player's task quota from `/api/me`. */
  quota?: Allowance;
  /** Oversight mode controlling whether other players' tasks and usage are displayed. */
  oversight?: Oversight;
  /** Current player ID, used to restrict schedule Resume to the schedule's owner. */
  viewer?: ObjId;
  onOpenVerb: (request: VerbRequest) => void;
  /** Called after killing or removing a task so the parent can refresh quotas. */
  onChanged?: () => void;
  interval?: number;
}

const when = (task: Task): When | null | undefined => (task.kind === "schedule" ? task.next_run : task.resume_at);

/** Reconstruct the `ScheduleChange` payload needed to re-enable a paused schedule. */
function again(task: Task): ScheduleChange | null {
  if (typeof task.cron === "string" && task.cron) return { cron: task.cron };
  return typeof task.every === "number" ? { every: task.every } : null;
}

/**
 * Resolve the defining object for a task's verb so the editor opens the same tab as the Objects pane.
 * For schedules, preserves `on` so the editor displays the schedule attached to the target object.
 */
async function verbOf(task: Task): Promise<VerbRequest> {
  const on = task.kind === "schedule" ? { on: task.object.id } : {};
  try {
    const found = await api.verb(task.object.id, task.verb);
    if (typeof found.defined_on === "number") return { object: found.defined_on, verb: task.verb, ...on };
  } catch {
    // Fall back to the target object; the editor will fetch and surface any error.
  }
  return { object: task.object.id, verb: task.verb, ...on };
}

/** Format an allowance as `"used of limit"`, or `"used"` when unlimited. */
const usedLabel = ({ used, limit }: Allowance) => (limit === null ? String(used) : `${used} of ${limit}`);
const full = ({ used, limit }: Allowance) => limit !== null && used >= limit;

/** Sort connected players by descending tasks, schedules, and objects used, then alphabetically. */
function heaviest(a: PlayerUsage, b: PlayerUsage): number {
  const weigh = (u: PlayerUsage) => [u.quota.tasks.used, u.quota.schedules?.used ?? 0, u.quota.objects.used];
  const [x, y] = [weigh(a), weigh(b)];
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return y[i] - x[i];
  return a.name.localeCompare(b.name);
}

export function TasksPane({
  active,
  quota,
  oversight = "own",
  viewer,
  onOpenVerb,
  onChanged,
  interval = TASKS_INTERVAL,
}: Props) {
  const id = useId();
  const overseeing = oversight !== "own";
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [usage, setUsage] = useState<PlayerUsage[] | null>(null); // Connected-player quota usage for wizard/admin views.
  const [noUsage, setNoUsage] = useState(false); // Set when the server returns 404 for the admin usage endpoint.
  const [whose, setWhose] = useState<ObjId | null>(null); // Selected owner ID filter in oversight mode, or null for all.
  const [problem, setProblem] = useState<string | null>(null); // Error loading the task list.
  const [refused, setRefused] = useState<string | null>(null); // Error killing a task or resuming a schedule.
  const [resuming, setResuming] = useState<ReadonlySet<TaskId>>(() => new Set()); // Task IDs awaiting a resume request.
  const [now, setNow] = useState(() => Date.now());
  const [confirm, dialog] = useConfirm();
  const seq = useRef(0);

  /** Fetch tasks (and admin usage when overseeing), ignoring stale responses. */
  const load = useCallback(
    (wanted: () => boolean = () => true) => {
      const n = ++seq.current;
      const latest = () => n === seq.current && wanted();
      const used =
        overseeing && !noUsage
          ? api.adminUsage().then(
              (found) => latest() && setUsage(Array.isArray(found) ? found : []),
              (error) => {
                if (latest() && noSuchRoute(error)) setNoUsage(true);
              },
            )
          : null;
      const listed = api.tasks().then(
        (found) => {
          if (!latest()) return;
          setTasks(found);
          setNow(Date.now());
          setProblem(null);
        },
        (error) => {
          if (!latest()) return;
          setProblem(
            error instanceof ApiError && error.status === 404
              ? "This server does not list tasks yet."
              : `Could not list the tasks: ${errorText(error)}`,
          );
        },
      );
      return Promise.all([listed, used]);
    },
    [overseeing, noUsage],
  );

  useEffect(() => {
    if (!active) return;
    let shown = true;
    const stillShown = () => shown;
    void load(stillShown);
    const timer = setInterval(() => {
      if (!document.hidden) void load(stillShown);
    }, interval);
    return () => {
      shown = false;
      clearInterval(timer);
    };
  }, [active, interval, load]);

  async function kill(task: Task) {
    const schedule = task.kind === "schedule";
    const verb = `#${task.object.id}.${task.verb}`;
    const owner = refLabel(task.owner);
    const yes = await confirm(
      schedule
        ? {
            title: `Remove the schedule of ${verb}?`,
            text: `${owner} owns it. It won't run again until it is scheduled.`,
            action: "Remove",
          }
        : { title: `Kill ${verb}?`, text: `${owner} owns task ${task.id}. Killed, it won't run.`, action: "Kill" },
    );
    if (!yes) return;
    setRefused(null);
    try {
      await api.killTask(task.id);
      setTasks((all) => all && all.filter((t) => t.id !== task.id));
      onChanged?.();
    } catch (error) {
      setRefused(`Could not ${schedule ? "remove" : "kill"} task ${task.id}: ${errorText(error)}`);
    }
    void load();
  }

  /** Re-schedule a paused schedule, optimistically updating its row before refreshing the list. */
  async function resume(task: Task, change: ScheduleChange) {
    setRefused(null);
    setResuming((was) => new Set(was).add(task.id));
    try {
      const saved = await api.setSchedule(task.object.id, task.verb, change);
      const resumed = { enabled: saved.enabled, next_run: saved.next_run, failures: 0 };
      setTasks((all) => all && all.map((t) => (t.id === task.id ? { ...t, ...resumed } : t)));
    } catch (error) {
      setRefused(`Could not resume task ${task.id}: ${errorText(error)}`);
    } finally {
      setResuming((was) => {
        const left = new Set(was);
        left.delete(task.id);
        return left;
      });
    }
    void load();
  }

  /** Return true if `task` is a paused schedule owned by the viewer with a restorable schedule spec. */
  const resumable = (task: Task) =>
    task.kind === "schedule" &&
    task.enabled === false &&
    again(task) !== null &&
    (oversight === "own" || (viewer !== undefined && task.owner.id === viewer));

  // Build owner filter options from currently listed tasks and reset the filter if the chosen owner disappears.
  const owners = new Map<ObjId, string>();
  for (const t of tasks ?? []) owners.set(t.owner.id, refLabel(t.owner));
  const chosen = whose !== null && owners.has(whose) ? whose : null;
  const shown = tasks && (chosen === null ? tasks : tasks.filter((t) => t.owner.id === chosen));
  const usageShown = overseeing && !noUsage && usage !== null;

  return (
    <div className={styles.tasks}>
      <header className={styles.head}>
        <h2>Tasks</h2>
        {quota && (
          <span className={styles.quota} title={overseeing ? "Your own quota of tasks" : undefined}>
            {overseeing && "You have "}
            {quota.limit === null ? `${quota.used} tasks` : `${quota.used} of ${quota.limit} tasks`}
          </span>
        )}
        <IconButton
          icon="refresh"
          label="Refresh tasks"
          title="Ask again for the tasks"
          bordered
          onClick={() => void load()}
        />
      </header>
      {overseeing && <p className="muted">{OVERSIGHT_TEXT[oversight]}</p>}
      {[problem, refused].map(
        (text, i) =>
          text && (
            <p key={i} className="problem" role="alert">
              {text}
            </p>
          ),
      )}
      {usageShown && <Usage usage={usage} heading={`${id}-usage`} />}
      {overseeing && owners.size > 1 && (
        <div className={styles.whose}>
          <label htmlFor={`${id}-whose`}>Owner</label>
          <select
            id={`${id}-whose`}
            className="field"
            value={chosen === null ? "" : String(chosen)}
            onChange={(e) => setWhose(e.target.value === "" ? null : Number(e.target.value))}
          >
            <option value="">Everyone</option>
            {[...owners]
              .sort(([, a], [, b]) => a.localeCompare(b))
              .map(([owner, label]) => (
                <option key={owner} value={String(owner)}>
                  {label}
                </option>
              ))}
          </select>
        </div>
      )}
      {tasks && tasks.length === 0 && <p className="muted">No tasks are waiting to run.</p>}
      {shown &&
        GROUPS.map(({ kind, label }) => {
          const group = shown.filter((t) => t.kind === kind);
          if (group.length === 0) return null;
          return (
            <section key={kind} aria-labelledby={`tasks-${kind}`}>
              <h3 id={`tasks-${kind}`} className={styles.groupHead}>
                {label} <span className="muted">({group.length})</span>
              </h3>
              <ul className={styles.list}>
                {group.map((t) => (
                  <TaskItem
                    key={String(t.id)}
                    task={t}
                    now={now}
                    onOpen={() => void verbOf(t).then(onOpenVerb)}
                    onKill={() => void kill(t)}
                    onResume={resumable(t) ? () => void resume(t, again(t)!) : undefined}
                    resuming={resuming.has(t.id)}
                  />
                ))}
              </ul>
            </section>
          );
        })}
      {dialog}
    </div>
  );
}

/** Quota usage table for connected players, sorted heaviest first. */
function Usage({ usage, heading }: { usage: PlayerUsage[]; heading: string }) {
  const rows = [...usage].sort(heaviest);
  const schedules = rows.some((u) => u.quota.schedules);
  const cell = (allowance: Allowance) => <td data-full={full(allowance) || undefined}>{usedLabel(allowance)}</td>;
  return (
    <section aria-labelledby={heading}>
      <h3 id={heading} className={styles.groupHead}>
        Usage <span className="muted">({rows.length})</span>
      </h3>
      {rows.length === 0 ? (
        <p className="muted">No player is connected.</p>
      ) : (
        <div className={styles.usageBox}>
          <table className={styles.usage} aria-label="Usage of each player connected">
            <thead>
              <tr>
                <th scope="col">Player</th>
                <th scope="col">Tasks</th>
                {schedules && <th scope="col">Schedules</th>}
                <th scope="col">Objects</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((u) => (
                <tr key={u.id}>
                  <th scope="row">
                    <StatusDot status={u.status} />
                    {refLabel(u)}
                  </th>
                  {cell(u.quota.tasks)}
                  {schedules && (u.quota.schedules ? cell(u.quota.schedules) : <td />)}
                  {cell(u.quota.objects)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className={styles.hint}>Tasks are those waiting to run. A command running now is not counted.</p>
    </section>
  );
}

function TaskItem({
  task,
  now,
  onOpen,
  onKill,
  onResume,
  resuming,
}: {
  task: Task;
  now: number;
  onOpen: () => void;
  onKill: () => void;
  /** Callback to re-enable a paused schedule owned by the viewer. */
  onResume?: () => void;
  resuming: boolean;
}) {
  const at = when(task);
  const paused = task.kind === "schedule" && task.enabled === false;
  const next = paused ? "paused" : at === null || at === undefined ? "when it is woken" : untilLabel(at, now);
  return (
    <li className={styles.task} aria-label={`Task ${task.id}`}>
      <div className={styles.what}>
        <button
          type="button"
          className="link mono"
          title={`Open ${task.verb}, the verb it runs`}
          onClick={onOpen}
        >
          #{task.object.id}.{task.verb}
        </button>
        <span className="muted"> on {task.object.name}</span>
      </div>
      <div className={styles.when} title={at ? whenLabel(at) : undefined}>
        {task.kind === "schedule" ? "Next run" : "Runs"}: {next}
        {!paused && at !== null && at !== undefined && <span className="muted"> ({whenLabel(at)})</span>}
      </div>
      <div className={styles.meta}>
        Task {String(task.id)}, owned by {refLabel(task.owner)}
        {task.failures ? `, failed ${task.failures === 1 ? "once" : `${task.failures} times`}` : ""}
      </div>
      <span className={styles.actions}>
        {onResume && (
          <button
            type="button"
            className={`button${resuming ? " busy" : ""}`}
            aria-label={`Resume task ${task.id}`}
            title="Schedule it again as it was"
            disabled={resuming}
            onClick={onResume}
          >
            Resume
          </button>
        )}
        <button
          type="button"
          className="button danger"
          aria-label={`${task.kind === "schedule" ? "Remove" : "Kill"} task ${task.id}`}
          aria-haspopup="dialog"
          onClick={onKill}
        >
          {task.kind === "schedule" ? "Remove" : "Kill"}
        </button>
      </span>
    </li>
  );
}
