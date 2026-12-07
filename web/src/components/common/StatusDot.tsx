// Small status indicator dot shown beside a player name (online, idle/away,
// offline). Renders nothing when status is omitted.

import type { PlayerStatus } from "../../moot";
import styles from "./StatusDot.module.css";

export function StatusDot({ status }: { status?: PlayerStatus }) {
  if (!status) return null;
  return <span className={styles.dot} data-status={status} role="img" aria-label={status} title={status} />;
}
