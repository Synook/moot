// Admin pane: player management, invitations, player reports, and world settings.

import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  api,
  errorText,
  type AdminPlayer,
  type AdminSettings,
  type ObjId,
  type PlayerDeleted,
} from "../../moot";
import { IconButton } from "../common/icons";
import { MenuRoom } from "../objects/Parts";
import styles from "./AdminPane.module.css";
import { ADMIN_INTERVAL } from "./adminHelpers";
import { Invites } from "./Invites";
import { DeletedNotice, PlayerRow } from "./PlayerRow";
import { Reports } from "./Reports";
import { CoreLock, SettingsForm } from "./SettingsForm";

export {
  ADMIN_INTERVAL,
  CORE_HINT,
  coreChangeLabel,
  identityLabel,
  MAX_AGE,
  MAX_CLASSES,
  MAX_MOTD,
  ONLY_WIZARDS,
} from "./adminHelpers";
export { DeletedNotice } from "./PlayerRow";
export {
  FEATURE_MEANWHILE,
  FEATURES_HINT,
  NEW_PLAYERS_HINT,
  NEW_PLAYERS_WIZARDS,
  PROTOTYPE_HINT,
  PROTOTYPE_MEANWHILE,
} from "./SettingsForm";

interface Props {
  /** Whether the pane is visible; reloads data each time it becomes active. */
  active: boolean;
  /** Current viewer's object ID, used to identify quota-exempt wizards. */
  viewer?: ObjId;
  /** Whether the viewer is a wizard (required to toggle wizard/admin grants or core lock). */
  wizard?: boolean;
  /** Called when reports or settings change so the caller can refresh /api/me state. */
  onChanged?: () => void;
  /** Monotonic counter incremented on server `reports` events to trigger a reload. */
  reports?: number;
  interval?: number;
}


export function AdminPane({ active, viewer, wizard = false, onChanged, reports = 0, interval = ADMIN_INTERVAL }: Props) {
  const id = useId();
  const [players, setPlayers] = useState<AdminPlayer[] | null>(null);
  const [settings, setSettings] = useState<AdminSettings | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [deleted, setDeleted] = useState<{ login: string; done?: PlayerDeleted } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const seq = useRef(0);
  const pane = useRef<HTMLDivElement>(null); // menu boundary for player menus inside reports

  const load = useCallback(() => {
    const n = ++seq.current;
    return Promise.all([api.adminPlayers(), api.adminSettings()]).then(
      ([found, now]) => {
        if (n !== seq.current) return;
        setPlayers(found);
        setSettings(now);
        setProblem(null);
      },
      (error) => {
        if (n === seq.current) setProblem(`Could not list the players: ${errorText(error)}`);
      },
    );
  }, []);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  /** Refresh only the player list without resetting unsaved edits in SettingsForm. */
  const loadPlayers = useCallback(() => {
    const n = seq.current;
    return api.adminPlayers().then(
      (found) => {
        if (n === seq.current) setPlayers(found);
      },
      () => {}, // keep stale rows visible on background poll failure until manual refresh
    );
  }, []);

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      if (!document.hidden) void loadPlayers();
    }, interval);
    return () => clearInterval(timer);
  }, [active, interval, loadPlayers]);

  // Show optional columns only when the server includes those fields.
  const grantsShown = players !== null && players.some((p) => Array.isArray(p.grants));
  const identityShown = players !== null && players.some((p) => "identity" in p);
  const statusShown = players !== null && players.some((p) => p.status !== undefined);
  const accountShown = players !== null && players.some((p) => typeof p.disabled === "boolean");
  const schedulesShown = players !== null && players.some((p) => p.quota && "schedules" in p.quota);

  return (
    <MenuRoom.Provider value={pane}>
      <div className={styles.pane} ref={pane}>
        <header className={styles.head}>
          <h2>Admin</h2>
          <IconButton
            icon="refresh"
            label="Refresh the Admin pane"
            title="Ask again for the players, invites, reports and settings"
            bordered
            onClick={() => {
              void load();
              setRefresh((n) => n + 1);
            }}
          />
        </header>
        {problem && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
        {(players || deleted) && (
          <section className={styles.section} aria-labelledby={`${id}-players`}>
            <h3 id={`${id}-players`} className={styles.sectionHead}>
              Players
            </h3>
            {deleted && <DeletedNotice login={deleted.login} done={deleted.done} />}
            {players && players.length === 0 && <p className="muted">There are no players.</p>}
            {players && players.length > 0 && (
              <div className={styles.tableBox}>
                <table className={styles.table} aria-label="Players">
                  <thead>
                    <tr>
                      <th scope="col">Player</th>
                      <th scope="col">Login</th>
                      <th scope="col">Objects</th>
                      {schedulesShown && <th scope="col">Schedules</th>}
                      {grantsShown && <th scope="col">Grants</th>}
                      {identityShown && <th scope="col">Logs in with</th>}
                      {statusShown && <th scope="col">Status</th>}
                      <th scope="col">Last seen</th>
                      {accountShown && <th scope="col">Account</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {players.map((p) => (
                      <PlayerRow
                        key={p.id}
                        player={p}
                        defaultQuota={settings?.default_quota}
                        defaultSchedules={settings?.default_schedules}
                        unbound={
                          p.wizard === true || (p.grants ?? []).includes("wizard") || (wizard && p.id === viewer)
                        }
                        schedulesShown={schedulesShown}
                        grantsShown={grantsShown}
                        identityShown={identityShown}
                        statusShown={statusShown}
                        accountShown={accountShown}
                        wizard={wizard}
                        onSaved={() => void load()}
                        onDeleted={(done) => {
                          setDeleted({ login: p.login, done });
                          void load();
                        }}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}
        {settings && <Invites active={active} refresh={refresh} />}
        {settings && <Reports active={active} refresh={refresh} live={reports} onChanged={onChanged} />}
        {settings && (
          <section className={styles.section} aria-labelledby={`${id}-settings`}>
            <h3 id={`${id}-settings`} className={styles.sectionHead}>
              Settings
            </h3>
            <SettingsForm
              settings={settings}
              wizard={wizard}
              onSaved={(saved) => {
                setSettings(saved);
                onChanged?.(); // refresh /api/me (for example, updated terms requiring re-acceptance)
              }}
            />
          </section>
        )}
        {settings && wizard && typeof settings.core_locked === "boolean" && (
          <section className={styles.section} aria-labelledby={`${id}-core`}>
            <h3 id={`${id}-core`} className={styles.sectionHead}>
              Core
            </h3>
            <CoreLock locked={settings.core_locked} changes={settings.core_changes} />
          </section>
        )}
      </div>
    </MenuRoom.Provider>
  );
}

