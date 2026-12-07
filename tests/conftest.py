import re
import textwrap
from pathlib import Path

import pytest
import website

from moot.runtime import Runtime, make_check_pool, make_pool
from moot.world import DB, Server

REPO_ROOT = Path(__file__).resolve().parent.parent

# Object ids in the demo world, in creation order.
ROOT, WIZARD, ROOM, ALICE, ROCK, CLOCK, BOB = range(7)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Tag gateway/CLI/site tests as integration and site/fresh_pool tests as slow."""
    for item in items:
        path = str(item.path)
        fixtures = getattr(item, "fixturenames", ())
        if "site" in fixtures or "/tests/gateway/" in path or "/tests/cli/" in path:
            item.add_marker(pytest.mark.integration)
        if "site" in fixtures or "fresh_pool" in fixtures:
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session")
def pool():
    """Session-scoped Monty worker pool with default server configuration."""
    with make_pool() as pool:
        yield pool


@pytest.fixture(scope="session")
def check_pool():
    """Session-scoped Monty worker pool for verb type checking."""
    with make_check_pool() as checks:
        yield checks


@pytest.fixture
def fresh_pool():
    """Isolated Monty pool for memory-limit tests.

    Monty 1.3.0 retains type-checker allocations across sessions on the same worker,
    which would distort tight memory-limit assertions on a shared session worker.
    Three workers cover the maximum concurrent depth of any memory-limit test.
    """
    with make_pool(max_processes=3) as fresh:
        yield fresh


@pytest.fixture
def runtime(pool, check_pool):
    return Runtime(pool, check_pool=check_pool)


class Lending:
    """Pool wrapper that counts currently checked-out sessions in ``out``."""

    def __init__(self, pool):
        self.pool = pool
        self.out = 0

    def checkout(self, **kwargs):
        return _Lent(self, self.pool.checkout(**kwargs))


class _Lent:
    def __init__(self, lender, session):
        self._lender, self._session = lender, session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def __enter__(self):
        self._session.__enter__()
        self._lender.out += 1
        return self

    def __exit__(self, *exc):
        self._lender.out -= 1
        return self._session.__exit__(*exc)


def build_world() -> DB:
    """Build a small fixture world (root, wizard, lab room, Alice, Bob, rock, clock)."""
    db = DB()
    root = db.create(None, owner=None)  # #0, will be owned by the wizard
    wizard = db.create(root, owner=None, wizard=True)  # #1
    db.objects[root]["owner"] = wizard
    db.set_fertile(root, True)  # anyone may create() children of the root
    room = db.create(root, owner=wizard)  # #2
    alice = db.create(root, owner=None)  # #3, owns herself
    rock = db.create(root, owner=wizard)  # #4
    clock = db.create(root, owner=alice)  # #5
    bob = db.create(root, owner=None)  # #6, another player
    assert (root, wizard, room, alice, rock, clock, bob) == (ROOT, WIZARD, ROOM, ALICE, ROCK, CLOCK, BOB)

    for oid, name in [
        (root, "root"),
        (wizard, "Wizard"),
        (room, "The Lab"),
        (alice, "Alice"),
        (rock, "a grey rock"),
        (clock, "a brass clock"),
        (bob, "Bob"),
    ]:
        db.add_prop(oid, "name", name, owner=db.objects[oid]["owner"], perms="r")
    db.add_prop(root, "description", "You see nothing special.", owner=wizard, perms="r")
    db.add_prop(room, "description", "A workbench, a chalkboard, and the smell of ozone.", owner=wizard)
    db.add_prop(rock, "description", "Smooth and unremarkable.", owner=wizard, perms="r")
    db.add_prop(root, "location", None, owner=wizard, perms="r")
    db.add_prop(root, "contents", [], owner=wizard, perms="r")
    db.add_prop(alice, "notes", [], owner=alice, perms="")  # private to Alice

    # Everyone but Bob is in the room, put there by the wizard at setup.
    for oid in (alice, wizard, rock, clock):
        db.objects[oid]["props"]["location"] = {"value": {"__obj__": room}, "owner": wizard, "perms": "r"}
    db.objects[room]["props"]["contents"] = {
        "value": [{"__obj__": o} for o in (alice, wizard, rock, clock)],
        "owner": wizard,
        "perms": "r",
    }

    # Wizard-owned verbs run with wizard permissions whoever calls them, which
    # is how a player can be told things without being allowed to notify()
    # other players directly.
    db.add_verb(
        root,
        "tell",
        "def tell(text):\n    notify(this, text)\n",
        owner=wizard,
    )
    db.add_verb(
        root,
        "describe",
        "def describe():\n    return this.name + '. ' + this.description\n",
        owner=wizard,
    )
    db.add_verb(
        room,
        "look",
        """
def look():
    player.tell(this.describe())
    for thing in this.contents:
        if thing == player:
            continue
        player.tell('You see ' + thing.name + ' here.')
""",
        owner=wizard,
    )
    db.add_verb(
        rock,
        "relabel",
        """
def relabel(text):
    # Runs as the wizard, who owns this verb, so the write succeeds even
    # when called by a player who cannot write rock.description.
    this.description = text
    return this.description
""",
        owner=wizard,
    )
    return db


def add_verb(db, oid, source, owner=ALICE, perms="x", name=None):
    """Add a verb, defaulting its name to the first ``def`` in ``source``."""
    source = textwrap.dedent(source)
    name = name or re.search(r"^def (\w+)\(", source, re.M).group(1)
    db.add_verb(oid, name, source, owner=owner, perms=perms)
    return name


@pytest.fixture
def db():
    return build_world()


@pytest.fixture
def server(db, runtime):
    return Server(db, runtime)


# -- Site fixtures for API tests (see website.py) ------------------------------


@pytest.fixture
def site(tmp_path, pool, check_pool):
    """Live test site running an initialized core world with Merlin as wizard."""
    with website.running(tmp_path / "world.sqlite", pool, check_pool=check_pool) as site:
        yield site


@pytest.fixture
def alice(site) -> website.Browser:
    return website.Browser(site, "Alice")


@pytest.fixture
def bob(site) -> website.Browser:
    return website.Browser(site, "Bob")


@pytest.fixture
def wizard(site) -> website.Browser:
    return website.Browser(site, "merlin", sign_up=False)
