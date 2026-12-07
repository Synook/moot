// Admin reports section: lists open and resolved player reports, including
// message snapshots on reported direct messages, with resolve (optional note
// up to MAX_NOTE characters) and confirmed delete actions. Reloads on server
// `reports` events and hides itself when the server lacks the reports endpoint.

import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  api,
  errorText,
  MAX_NOTE,
  noSuchRoute,
  toDate,
  whenLabel,
  type NamePart,
  type Ref,
  type Report,
  type ReportedMessage,
  type ReportId,
} from "../../moot";
import { useConfirm } from "../common/Confirm";
import { lengthOf, lengthText } from "../console/Letters";
import { ObjChip } from "../objects/ObjChip";
import { MenuName } from "../objects/Parts";
import styles from "./Reports.module.css";

/** Convert a player Ref into a NamePart for rendering with MenuName. */
const playerPart = (who: Ref): NamePart => ({ id: who.id, name: who.name, kind: "player" });

/** Character count threshold where the resolution note counter becomes visible. */
const NOTE_COUNT_FROM = MAX_NOTE - 100;

interface Props {
  /** Whether the section is visible; reloads when activated. */
  active: boolean;
  /** Counter incremented to trigger a manual refresh. */
  refresh?: number;
  /** Counter incremented on server `reports` events to reload while active. */
  live?: number;
  /** Called after reports load or change so the header badge count can update. */
  onChanged?: () => void;
}

/** Render the location where a report was filed (object chip, ID, text, or omitted). */
function Where({ where }: { where: Report["where"] }) {
  if (where === null || where === undefined || where === "") return null;
  if (typeof where === "string") return <span>in {where}</span>;
  return (
    <span>
      in{" "}
      {typeof where === "number" ? <ObjChip id={where} compact /> : <ObjChip id={where.id} name={where.name} compact />}
    </span>
  );
}

export function Reports({ active, refresh = 0, live = 0, onChanged }: Props) {
  const [reports, setReports] = useState<Report[] | null>(null);
  const [missing, setMissing] = useState(false); // server lacks the reports endpoint
  const [problem, setProblem] = useState<string | null>(null);
  const [showResolved, setShowResolved] = useState(false);
  const seq = useRef(0);
  const changed = useRef(onChanged);
  useEffect(() => {
    changed.current = onChanged;
  });

  const load = useCallback(() => {
    const n = ++seq.current;
    return api.reports().then(
      (found) => {
        if (n !== seq.current) return;
        setReports(Array.isArray(found) ? found : []);
        setProblem(null);
        changed.current?.();
      },
      (error) => {
        if (n !== seq.current) return;
        if (noSuchRoute(error)) setMissing(true);
        else setProblem(`Could not list the reports: ${errorText(error)}`);
      },
    );
  }, []);

  useEffect(() => {
    if (active && !missing) void load();
  }, [active, refresh, live, missing, load]);

  if (missing) return null;

  const update = (next: (all: Report[]) => Report[]) => {
    setReports((all) => all && next(all));
    onChanged?.();
  };
  const waiting = reports?.filter((r) => !r.resolved) ?? [];
  const resolved = reports?.filter((r) => r.resolved) ?? [];

  return (
    <section className={styles.reports} aria-labelledby="reports-heading">
      <h3 id="reports-heading" className={styles.sectionHead}>
        Reports
      </h3>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {reports &&
        (waiting.length === 0 ? (
          <p className="muted">No report waits.</p>
        ) : (
          <ul className={styles.list} aria-label="Reports waiting">
            {waiting.map((r) => (
              <ReportItem
                key={r.id}
                report={r}
                onResolved={(id) => {
                  // Mark resolved optimistically, then reload to get the server timestamp and resolver.
                  setReports((all) => all && all.map((x) => (x.id === id ? { ...x, resolved: true } : x)));
                  void load();
                }}
                onDeleted={(id) => update((all) => all.filter((x) => x.id !== id))}
              />
            ))}
          </ul>
        ))}
      {resolved.length > 0 && (
        <label className={styles.toggle}>
          <input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} />
          Show resolved ({resolved.length})
        </label>
      )}
      {showResolved && resolved.length > 0 && (
        <ul className={styles.list} aria-label="Reports resolved">
          {resolved.map((r) => (
            <ReportItem
              key={r.id}
              report={r}
              onResolved={() => {}}
              onDeleted={(id) => update((all) => all.filter((x) => x.id !== id))}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

/** Snapshot of a reported direct message, showing sender menu, timestamp, and verbatim text. */
function Copy({ message }: { message: ReportedMessage }) {
  const sent = toDate(message.sent_at);
  return (
    <figure className={styles.copy} aria-label={`Message from ${message.sender.name}`}>
      <figcaption className={styles.copyFacts}>
        Message from <MenuName part={playerPart(message.sender)} />
        <span className="muted">
          {" "}
          #{message.sender.id}, sent <time dateTime={sent?.toISOString()}>{whenLabel(message.sent_at)}</time>
        </span>
      </figcaption>
      <blockquote className={styles.copyText}>{message.text}</blockquote>
    </figure>
  );
}

function ReportItem({
  report,
  onResolved,
  onDeleted,
}: {
  report: Report;
  onResolved: (id: ReportId) => void;
  onDeleted: (id: ReportId) => void;
}) {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false); // inline resolve-with-note form open
  const [note, setNote] = useState("");
  const [confirm, dialog] = useConfirm();
  const who = report.reporter?.name ?? "a deleted account"; // null after reporter account deletion
  const noteLength = lengthOf(note.split(/\s+/).filter(Boolean).join(" ")); // matches server whitespace normalization

  /** Submit the resolution form with an optional note. */
  function resolve(e: FormEvent) {
    e.preventDefault();
    if (noteLength > MAX_NOTE) return;
    void act("resolve");
  }

  async function act(doing: "resolve" | "delete") {
    if (doing === "delete") {
      const yes = await confirm({
        title: `Delete the report from ${who}?`,
        text: "It is gone for good. You can't undo this.",
        action: "Delete",
      });
      if (!yes) return;
    }
    setBusy(true);
    setProblem(null);
    try {
      if (doing === "resolve") {
        await api.resolveReport(report.id, note);
        setResolving(false);
        onResolved(report.id);
      } else {
        await api.deleteReport(report.id);
        onDeleted(report.id);
      }
    } catch (error) {
      setProblem(`Not ${doing === "resolve" ? "resolved" : "deleted"}: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  const resolvedAt = report.resolved_at !== undefined && report.resolved_at !== null ? report.resolved_at : null;
  return (
    <li
      className={styles.item}
      aria-label={`Report ${report.id} from ${who}`}
      data-resolved={report.resolved || undefined}
    >
      <p className={styles.facts}>
        <span className={styles.number}>Report {report.id}</span>
        <span>from {report.reporter ? <MenuName part={playerPart(report.reporter)} /> : who}</span>
        <Where where={report.where} />
        <span>{whenLabel(report.created_at)}</span>
        {report.resolved && (
          <span className={styles.resolved}>
            resolved
            {report.resolved_by && (
              <>
                {" by "}
                <MenuName part={playerPart(report.resolved_by)} />
              </>
            )}
            {resolvedAt !== null && ` ${whenLabel(resolvedAt)}`}
          </span>
        )}
      </p>
      {report.text ? (
        <p className={styles.text}>{report.text}</p>
      ) : (
        report.message && <p className="muted">No reason given.</p>
      )}
      {report.message && <Copy message={report.message} />}
      {report.resolved && report.note && (
        <figure className={styles.note} aria-label="Note">
          <figcaption className="muted">Note</figcaption>
          <p className={styles.text}>{report.note}</p>
        </figure>
      )}
      {resolving && (
        <form className={styles.resolve} aria-label={`Resolve report ${report.id}`} onSubmit={resolve}>
          <label htmlFor={`${id}-note`}>Note</label>
          <textarea
            id={`${id}-note`}
            className="field"
            rows={2}
            value={note}
            autoFocus
            aria-describedby={`${id}-hint`}
            onChange={(e) => setNote(e.target.value)}
          />
          <p id={`${id}-hint`} className={styles.hint} data-over={noteLength > MAX_NOTE || undefined}>
            {noteLength >= NOTE_COUNT_FROM ? lengthText(noteLength, MAX_NOTE) : "What you did about it, if you like."}
          </p>
          <span className={styles.buttons}>
            <button type="submit" className="button primary" disabled={busy || noteLength > MAX_NOTE}>
              Resolve
            </button>
            <button type="button" className="button" disabled={busy} onClick={() => setResolving(false)}>
              Cancel
            </button>
          </span>
        </form>
      )}
      <span className={styles.buttons}>
        {!report.resolved && !resolving && (
          <button type="button" className="button" disabled={busy} onClick={() => setResolving(true)}>
            Resolve
          </button>
        )}
        <button
          type="button"
          className="button danger"
          disabled={busy}
          aria-haspopup="dialog"
          onClick={() => void act("delete")}
        >
          Delete
        </button>
      </span>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {dialog}
    </li>
  );
}
