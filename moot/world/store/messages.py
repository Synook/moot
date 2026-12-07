"""Moderation reports, player inbox messages, and former-name history storage."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import TYPE_CHECKING

from moot.world.store.schema import (
    _HELD,
    _HELD_COLUMNS,
    _IN_INBOX,
    _REPORT_COLUMNS,
    _WITH,
    FORMER_NAMES,
    _json,
    _lastrowid,
    _require_row,
)

if TYPE_CHECKING:
    from moot.world.store.schema import _StoreBase as _Base
else:
    _Base = object


class MessageStoreMixin(_Base):
    # -- reports -----------------------------------------------------------

    def create_report(
        self, reporter: int, text: str, location: str, created_at: float, message: dict | None = None
    ) -> dict:
        """Insert a moderation report by ``reporter`` (with optional ``message`` snapshot) and return it."""
        copy = None if message is None else _json(message)
        with self.transaction():
            cursor = self._db.execute(
                "INSERT INTO reports (reporter, text, location, created_at, message) VALUES (?, ?, ?, ?, ?)",
                (reporter, text, location, created_at, copy),
            )
        return _require_row(self.report_by_id(_lastrowid(cursor)), "report")

    def report_by_id(self, report_id: int) -> dict | None:
        """Return report ``report_id`` with deserialized ``message`` snapshot, or ``None``."""
        found = self._reports("id = ?", (report_id,))
        return found[0] if found else None

    def all_reports(self) -> list[dict]:
        """Return all moderation reports newest-first."""
        return self._reports("1", ())

    def open_reports(self) -> int:
        """Return the count of unresolved moderation reports."""
        return self._db.execute("SELECT COUNT(*) FROM reports WHERE resolved_at IS NULL").fetchone()[0]

    def last_report_at(self, reporter: int) -> float | None:
        """Return the timestamp of ``reporter``'s most recent report, or ``None``."""
        row = self._db.execute("SELECT MAX(created_at) FROM reports WHERE reporter = ?", (reporter,))
        return row.fetchone()[0]

    def resolve_report(self, report_id: int, at: float, by: int | None = None, note: str = "") -> bool:
        """Mark ``report_id`` resolved at ``at`` by ``by`` with ``note`` if still open.

        Returns ``True`` if the report exists (preserving the first resolution if already resolved).
        """
        with self.transaction():
            if self.report_by_id(report_id) is None:
                return False
            self._db.execute(
                "UPDATE reports SET resolved_at = ?, resolved_by = ?, note = ? "
                "WHERE id = ? AND resolved_at IS NULL",
                (at, by, note, report_id),
            )
        return True

    def delete_report(self, report_id: int) -> bool:
        """Delete ``report_id``, returning ``True`` if a row was removed."""
        with self.transaction():
            return self._db.execute("DELETE FROM reports WHERE id = ?", (report_id,)).rowcount == 1

    def _reports(self, where: str, params: tuple) -> list[dict]:
        sql = f"SELECT {', '.join(_REPORT_COLUMNS)} FROM reports WHERE {where} ORDER BY id DESC"
        found = [dict(zip(_REPORT_COLUMNS, row, strict=True)) for row in self._db.execute(sql, params)]
        for report in found:
            report["message"] = None if report["message"] is None else json.loads(report["message"])
        return found

    # -- messages ----------------------------------------------------------
    #
    # Low-level inbox storage; policy checks (quotas, gags, permissions) live in moot.world.messages.
    # Message dicts returned here include ``number`` scoped to the queried player's inbox.

    def add_message(
        self, sender: int, recipient: int, text: str, sent_at: float, *, delivered: bool = True
    ) -> dict:
        """Store a message in ``sender``'s inbox (and ``recipient``'s when ``delivered=True``).

        Assigns independent sequence numbers per inbox, logs the send event, and returns
        the message from ``sender``'s view.
        """
        with self.transaction():
            mine = self._next_number(sender)
            theirs = self._next_number(recipient) if delivered else None
            self._db.execute(
                "INSERT INTO messages (sender, recipient, sent_at, text, sender_number, recipient_number) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (sender, recipient, sent_at, text, mine, theirs),
            )
            self._db.execute("INSERT INTO message_sends (sender, sent_at) VALUES (?, ?)", (sender, sent_at))
            return _require_row(self.message(sender, mine), "message")

    def _next_number(self, player: int) -> int:
        """Allocate and return the next monotonic message sequence number for ``player``'s inbox."""
        self._db.execute(
            "INSERT INTO inboxes (player, last_number) VALUES (?, 1) "
            "ON CONFLICT (player) DO UPDATE SET last_number = last_number + 1",
            (player,),
        )
        return self._db.execute("SELECT last_number FROM inboxes WHERE player = ?", (player,)).fetchone()[0]

    def sends_since(self, sender: int, since: float) -> list[float]:
        """Prune send timestamps <= ``since`` for ``sender`` and return remaining ones oldest-first."""
        with self.transaction():
            self._db.execute("DELETE FROM message_sends WHERE sender = ? AND sent_at <= ?", (sender, since))
            rows = self._db.execute(
                "SELECT sent_at FROM message_sends WHERE sender = ? ORDER BY sent_at", (sender,)
            ).fetchall()
        return [at for (at,) in rows]

    def inbox_size(self, player: int) -> int:
        """Return the total number of sent and received messages currently in ``player``'s inbox."""
        sql = f"SELECT COUNT(*) FROM messages WHERE {_IN_INBOX}"
        return self._db.execute(sql, {"p": player}).fetchone()[0]

    def unread(self, player: int) -> int:
        """Return the number of unread received messages currently in ``player``'s inbox."""
        sql = (
            "SELECT COUNT(*) FROM messages "
            "WHERE recipient = ? AND recipient_number IS NOT NULL AND read_at IS NULL"
        )
        return self._db.execute(sql, (player,)).fetchone()[0]

    def oldest_read(self, player: int) -> int | None:
        """Return the lowest sent or read message number in ``player``'s inbox, or ``None``."""
        return self._db.execute(
            "SELECT MIN(number) FROM ("
            "SELECT sender_number AS number FROM messages WHERE sender = :p AND sender_number IS NOT NULL "
            "UNION ALL SELECT recipient_number FROM messages "
            "WHERE recipient = :p AND recipient_number IS NOT NULL AND read_at IS NOT NULL)",
            {"p": player},
        ).fetchone()[0]

    def message(self, player: int, number: int) -> dict | None:
        """Return message ``number`` from ``player``'s inbox, or ``None``."""
        row = self._db.execute(
            f"{_HELD} WHERE (sender = :p AND sender_number = :n) "
            "OR (recipient = :p AND recipient_number = :n)",
            {"p": player, "n": number},
        ).fetchone()
        return None if row is None else dict(zip(_HELD_COLUMNS, row, strict=True))

    def inbox(self, player: int) -> list[dict]:
        """Return ``player``'s conversations newest-first with counts, unread counts, and latest message."""
        rows = self._db.execute(
            "SELECT other, COUNT(*), SUM(new), MAX(number) FROM ("
            "SELECT recipient AS other, 0 AS new, sender_number AS number FROM messages "
            "WHERE sender = :p AND sender_number IS NOT NULL "
            "UNION ALL SELECT sender, read_at IS NULL, recipient_number FROM messages "
            "WHERE recipient = :p AND recipient_number IS NOT NULL) "
            "GROUP BY other ORDER BY MAX(number) DESC",
            {"p": player},
        ).fetchall()
        return [
            {"with": other, "count": count, "unread": unread, "latest": self.message(player, latest)}
            for other, count, unread, latest in rows
        ]

    def conversation(
        self, player: int, other: int, *, before: int | None = None, after: int | None = None, most: int = 20
    ) -> list[dict]:
        """Return up to ``most`` messages in ``player``'s conversation with ``other``, ordered oldest-first.

        Fetches newest messages (before ``before`` if set), or oldest messages after ``after`` when set.
        """
        params: dict = {"p": player, "o": other, "most": most}
        where, order = _WITH, "number DESC"
        if before is not None:
            where, params["before"] = f"{where} AND number < :before", before
        if after is not None:
            where, order, params["after"] = f"{where} AND number > :after", "number", after
        rows = self._db.execute(f"{_HELD} WHERE {where} ORDER BY {order} LIMIT :most", params).fetchall()
        found = [dict(zip(_HELD_COLUMNS, row, strict=True)) for row in rows]
        return found if after is not None else found[::-1]

    def oldest_new(self, player: int, other: int | None = None) -> dict | None:
        """Return the oldest unread received message in ``player``'s inbox (from ``other`` if given)."""
        sql = f"{_HELD} WHERE recipient = :p AND recipient_number IS NOT NULL AND read_at IS NULL"
        if other is not None:
            sql += " AND sender = :o"
        row = self._db.execute(f"{sql} ORDER BY number LIMIT 1", {"p": player, "o": other}).fetchone()
        return None if row is None else dict(zip(_HELD_COLUMNS, row, strict=True))

    def latest_received(self, player: int) -> dict | None:
        """Return the most recently received message in ``player``'s inbox, or ``None``."""
        row = self._db.execute(
            f"{_HELD} WHERE recipient = :p AND recipient_number IS NOT NULL ORDER BY number DESC LIMIT 1",
            {"p": player},
        ).fetchone()
        return None if row is None else dict(zip(_HELD_COLUMNS, row, strict=True))

    def mark_read(
        self, player: int, other: int, at: float, *, through: int | None = None, since: int | None = None
    ) -> int:
        """Mark unread messages from ``other`` in ``player``'s inbox as read at ``at``.

        Optionally bounded by ``since`` and ``through``; returns the number of messages updated.
        """
        sql = (
            "UPDATE messages SET read_at = ? WHERE recipient = ? AND sender = ? "
            "AND recipient_number IS NOT NULL AND read_at IS NULL"
        )
        params: tuple = (at, player, other)
        if through is not None:
            sql, params = f"{sql} AND recipient_number <= ?", (*params, through)
        if since is not None:
            sql, params = f"{sql} AND recipient_number >= ?", (*params, since)
        with self.transaction():
            return self._db.execute(sql, params).rowcount

    def take_out(self, player: int, numbers: Iterable[int]) -> int:
        """Remove ``numbers`` from ``player``'s inbox and purge rows absent from both parties' inboxes.

        Returns the number of inbox entries removed.
        """
        taken = 0
        with self.transaction():
            for number in numbers:
                for side in ("sender", "recipient"):
                    taken += self._db.execute(
                        f"UPDATE messages SET {side}_number = NULL WHERE {side} = ? AND {side}_number = ?",
                        (player, number),
                    ).rowcount
            self._db.execute(
                "DELETE FROM messages WHERE (sender = ? OR recipient = ?) "
                "AND sender_number IS NULL AND recipient_number IS NULL",
                (player, player),
            )
        return taken

    # -- former names ------------------------------------------------------

    def add_former_name(self, player: int, name: str, until: float) -> None:
        """Record a former ``name`` held by ``player`` until ``until``, keeping at most ``FORMER_NAMES``."""
        with self.transaction():
            self._db.execute(
                "INSERT INTO former_names (player, name, until) VALUES (?, ?, ?)", (player, name, until)
            )
            self._db.execute(
                "DELETE FROM former_names WHERE player = :p AND rowid NOT IN (SELECT rowid FROM former_names "
                "WHERE player = :p ORDER BY until DESC, rowid DESC LIMIT :most)",
                {"p": player, "most": FORMER_NAMES},
            )

    def former_names(self, player: int | None = None) -> dict[int, list[dict]]:
        """Return former names grouped by player ID (newest-first) for ``player`` or all players."""
        where, params = ("", ()) if player is None else ("WHERE player = ? ", (player,))
        sql = f"SELECT player, name, until FROM former_names {where}ORDER BY until DESC, rowid DESC"
        out: dict[int, list[dict]] = {}
        for who, name, until in self._db.execute(sql, params):
            out.setdefault(who, []).append({"name": name, "until": until})
        return out

    def drop_former_names(self, player: int) -> None:
        """Delete all former-name history for ``player``."""
        with self.transaction():
            self._db.execute("DELETE FROM former_names WHERE player = ?", (player,))

    def drop_inbox(self, player: int) -> None:
        """Clear ``player``'s inbox, counter, and send log without affecting other players' copies."""
        with self.transaction():
            self._db.execute("UPDATE messages SET sender_number = NULL WHERE sender = ?", (player,))
            self._db.execute("UPDATE messages SET recipient_number = NULL WHERE recipient = ?", (player,))
            self._db.execute(
                "DELETE FROM messages WHERE (sender = ? OR recipient = ?) "
                "AND sender_number IS NULL AND recipient_number IS NULL",
                (player, player),
            )
            self._db.execute("DELETE FROM inboxes WHERE player = ?", (player,))
            self._db.execute("DELETE FROM message_sends WHERE sender = ?", (player,))
