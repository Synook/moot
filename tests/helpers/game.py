"""Core world test harness driven by player name (``Game`` and ``new_game``)."""

import ast
import textwrap

from moot.core import build_world, make_player
from moot.runtime import Runtime
from moot.world import DB, Server, Store

SYS = 0


class Game:
    """Core world fixture driven by player name (e.g. ``game.do('Alice', 'look')``)."""

    def __init__(self, db: DB, server: Server, players: dict[str, int]):
        self.db, self.server, self.players = db, server, players

    def do(self, name: str, line: str):
        # Persist direct DB edits from test setup before running the command so they hit the store
        # without emitting change events mixed into the command's own output.
        self.server.persist()
        return self.server.run_command(self.players[name], line)

    def heard(self) -> dict[str, list[str]]:
        """Return drained notification lines grouped by recipient name."""
        out: dict[str, list[str]] = {}
        for oid, line in self.server.drain():
            out.setdefault(self.db.name(oid), []).append(line)
        return out

    def join(self, name: str) -> int:
        """Create a new player in the starting room and register them by name."""
        self.players[name] = make_player(self.db, name)
        return self.players[name]

    def sys(self, key: str) -> int:
        return self.db.get_value(SYS, key)["__obj__"]

    def named(self, name: str) -> int:
        """Return the unique object ID whose ``name`` matches ``name``."""
        [oid] = [oid for oid in self.db.objects if self.db.get_value(oid, "name") == name]
        return oid

    def where(self, oid: int) -> int | None:
        ref = self.db.get_value(oid, "location")
        return None if ref is None else ref["__obj__"]

    def builder_verb(self, oid: int, source: str, owner: str) -> None:
        """Install a verb on ``oid`` owned by ``owner``."""
        source = textwrap.dedent(source)
        name = next(n.name for n in ast.parse(source).body if isinstance(n, ast.FunctionDef))
        self.db.add_verb(oid, name, source, owner=self.players[owner])


def keeping(game: Game) -> Store:
    """Attach an in-memory ``Store`` populated with ``game.db`` for store-backed features like inbox."""
    store = Store(":memory:")
    store.save_db(game.db)
    game.server.store = store
    return store


def new_game(runtime: Runtime, store: Store | None = None) -> Game:
    """Create a fresh core world with Alice and Bob in the starting room."""
    db = DB()
    build_world(db)
    players = {"Alice": make_player(db, "Alice"), "Bob": make_player(db, "Bob")}
    if store is not None:
        store.save_db(db)
    db.drain_changes()  # Clear setup changes so only test command mutations are tracked.
    return Game(db, Server(db, runtime, store=store), players)
