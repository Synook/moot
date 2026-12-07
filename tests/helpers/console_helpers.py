"""Shared console test harness and prompt helper."""

from __future__ import annotations

import textwrap

from moot.core import build_world, make_player
from moot.runtime import Runtime, objref
from moot.world import DB, Server, Store

SYS, ROOT, WIZARD = 0, 1, 2


class Game:
    """Core world harness with Alice (programmer) and Bob (non-programmer), driven by name."""

    def __init__(self, runtime: Runtime, store: Store | None = None, db: DB | None = None):
        if db is None:
            db = DB()
            build_world(db)
            self.alice, self.bob = make_player(db, "Alice"), make_player(db, "Bob")
            db.set_value(self.bob, "grants", [])  # Remove programmer grant.
            if store is not None:
                store.save_db(db)
        else:
            self.alice, self.bob = (
                oid for oid in db.objects if db.get_value(oid, "name") in ("Alice", "Bob")
            )
        self.now = 1000.0
        self.db, self.store = db, store
        self.server = Server(db, runtime, store, clock=lambda: self.now)
        self.players = {"Alice": self.alice, "Bob": self.bob, "Wizard": WIZARD}

    def do(self, name: str, line: str):
        return self.server.run_command(self.players[name], line)

    def events(self) -> dict[str, list[dict]]:
        """Return drained events grouped by recipient name."""
        out: dict[str, list[dict]] = {}
        for oid, event in self.server.drain_events():
            out.setdefault(self.db.name(oid), []).append(event)
        return out

    def heard(self) -> dict[str, list[str]]:
        """Return drained text lines grouped by recipient name."""
        return {name: [e["text"] for e in events if "text" in e] for name, events in self.events().items()}

    def sys(self, key: str) -> int:
        return self.db.get_value(SYS, key)["__obj__"]

    def thing(self, owner: int, name: str, source: str, pattern: str, verb_owner: int | None = None) -> int:
        """Create a thing in ``owner``'s inventory with a verb bound to ``pattern``."""
        db = self.db
        oid = db.create(self.sys("thing"), owner=owner)
        db.set_value(oid, "name", name)
        db.set_value(oid, "location", objref(owner))
        db.set_value(owner, "contents", [*db.get_value(owner, "contents"), objref(oid)])
        source = textwrap.dedent(source)
        verb = source.split("def ", 1)[1].split("(", 1)[0]
        db.add_verb(oid, verb, source, owner=owner if verb_owner is None else verb_owner, commands=[pattern])
        return oid


def prompt_of(game, name: str) -> tuple[dict, str]:
    """Return the single prompt event sent to ``name`` and its task ID."""
    [event] = [e for e in game.events()[name] if e["type"] == "prompt"]
    return event, event["task"]
