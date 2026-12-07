"""Tests for ``WorldService``: worker thread, request queue, event routing, presence grace, and scheduler.

Uses a fake clock and a long tick interval so tests drive due work explicitly via ``run_due`` rather than
waiting on real time (except for the dedicated tick-loop test).
"""

import textwrap
import threading
import time
from unittest.mock import ANY

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, Lending, add_verb

from moot.core import build_world, make_player
from moot.core.world import WIZARD as CORE_WIZARD
from moot.runtime import Runtime, objref
from moot.world import DB, Store, WorldService
from moot.world import service as service_module
from moot.world.server import Quotas
from moot.world.service import Attachment, Resumption

WAIT = 10.0  # max wait timeout for world-thread synchronization
# Expected initial location events for Lab (no core exits/players) and nowhere.
LAB = {"type": "location", "id": ROOM, "name": "The Lab", "exits": [], "players": []}
BOBS = [{"id": BOB, "name": "Bob"}]  # expected via attribution for tasks run by Bob
NOWHERE = {"type": "location", "id": None, "name": "", "exits": [], "players": []}


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return float(self.now)  # return float like time.time()


class Inbox:
    """Test subscriber recording delivered events and the threads that delivered them."""

    def __init__(self):
        self.events: list[dict] = []
        self.threads: set[str] = set()
        self.arrived = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, event: dict) -> None:
        with self._lock:
            self.events.append(event)
            self.threads.add(threading.current_thread().name)
        self.arrived.set()

    def texts(self) -> list[str]:
        """Return text payloads from queued events, skipping ``location`` events."""
        with self._lock:
            return [e["text"] for e in self.events if e.get("type") != "location"]

    def take(self) -> list[str]:
        with self._lock:
            texts = [e["text"] for e in self.events if e.get("type") != "location"]
            self.events.clear()
            return texts


def command(db, oid, source, owner, patterns):
    """Add a verb from ``source`` bound to ``patterns``."""
    source = textwrap.dedent(source)
    name = source.split("def ", 1)[1].split("(", 1)[0]
    db.add_verb(oid, name, source, owner=owner, commands=patterns)


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "world.sqlite"


@pytest.fixture
def start(path, runtime, clock):
    """Start a ``WorldService`` backed by ``path``, saving ``db`` first if provided."""
    started = []

    def start(db=None, **kwargs):
        store = Store(path)
        if db is not None:
            store.save_db(db)
        kwargs.setdefault("tick_secs", 3600.0)
        service = WorldService(store, runtime, clock=clock, **kwargs)
        service.start()
        started.append((service, store))
        return service

    yield start
    for service, store in started:
        service.stop()
        store.close()


def settle(service):
    """Block until all work queued before this call has finished."""
    service.call(lambda server: None).result(WAIT)


def run_due(service):
    return service.call(lambda server: service.run_due()).result(WAIT)


def run(service, player, oid, verb, *args, **kwargs):
    """Invoke ``oid:verb`` as ``player`` on the world thread and return its outcome."""
    future = service.call(lambda server: server.command(player, oid, verb, list(args), kwargs=kwargs))
    return future.result(WAIT)


# -- thread and queue ---------------------------------------------------------

BUMP = """
def bump(n: int):
    room = Obj(2)
    count = room.count  # a read, then a write: two commands at once would lose a bump
    room.count = count + 1
    player.tell('bump ' + str(n))
"""


def test_commands_from_two_threads_run_one_at_a_time_and_keep_each_players_order(
    start, db, runtime, monkeypatch, path
):
    db.add_prop(ROOM, "count", 0, owner=WIZARD, perms="rw")
    for who in (ALICE, BOB):
        command(db, who, BUMP, who, ["bump <n>"])
    running, most, threads = [0], [0], set()
    real_run = runtime.run

    def counting_run(task, host):
        running[0] += 1
        most[0] = max(most[0], running[0])
        threads.add(threading.current_thread().name)
        try:
            return real_run(task, host)
        finally:
            running[0] -= 1

    monkeypatch.setattr(runtime, "run", counting_run)
    service = start(db)
    inboxes = {ALICE: Inbox(), BOB: Inbox()}
    for who, inbox in inboxes.items():
        service.subscribe(who, inbox)

    n = 15
    typists = [
        threading.Thread(target=lambda who=who: [service.submit(who, f"bump {i}") for i in range(n)])
        for who in (ALICE, BOB)
    ]
    for t in typists:
        t.start()
    for t in typists:
        t.join(WAIT)
    settle(service)

    for inbox in inboxes.values():
        assert inbox.texts() == [f"bump {i}" for i in range(n)]
        assert inbox.threads == {"moot-world"}
    assert most == [1] and threads == {"moot-world"}
    assert service.call(lambda server: server.db.get_value(ROOM, "count")).result(WAIT) == 2 * n
    service.stop()
    with Store(path) as fresh:
        assert fresh.load().get_value(ROOM, "count") == 2 * n


def test_output_for_a_player_connected_with_no_subscriber_is_kept_until_one_subscribes(start, db):
    # Events arriving between connect() and subscribe() are buffered until a subscriber attaches.
    service = start(db)
    service.connect(ALICE, "tab")
    service.submit(ALICE, "zebra", "tab")
    assert run(service, ALICE, ROOM, "look") == ("done", None)
    inbox = Inbox()
    service.subscribe(ALICE, inbox, "tab")
    settle(service)
    look = inbox.events[2]["run"]  # all lines from one look share a single run id
    assert inbox.events == [
        LAB,  # initial location event on connect
        {"type": "error", "text": "I don't understand that."},
        {"type": "text", "text": "The Lab. A workbench, a chalkboard, and the smell of ozone.", "run": look},
        {"type": "text", "text": "You see Wizard here.", "run": look},
        {"type": "text", "text": "You see a grey rock here.", "run": look},
        {"type": "text", "text": "You see a brass clock here.", "run": look},
    ]
    # Events deliver live while subscribed and buffer again after unsubscribe while still connected.
    inbox.take()
    run(service, ALICE, ALICE, "tell", "one")
    assert inbox.take() == ["one"]
    service.unsubscribe(ALICE, inbox)
    run(service, ALICE, ALICE, "tell", "two")
    assert inbox.take() == []
    again = Inbox()
    service.subscribe(ALICE, again, "tab")
    run(service, ALICE, ALICE, "tell", "three")
    assert again.texts() == ["two", "three"]
    assert inbox.take() == []


def test_output_for_a_player_offline_is_dropped_and_nothing_waits_for_their_next_login(start, db, clock):
    # Output to offline players (including from resumed tasks and pre-disconnect buffers) is dropped.
    command(db, ALICE, NAP, ALICE, ["nap"])
    service = start(db)
    run(service, BOB, ALICE, "tell", "said before she came")  # dropped: Alice is not connected
    service.connect(ALICE, "tab")
    run(service, BOB, ALICE, "tell", "said as she came")  # buffered while connected without subscriber
    service.disconnect(ALICE, "tab")  # explicit disconnect clears buffered events
    service.connect(ALICE, "again")
    inbox = Inbox()
    service.subscribe(ALICE, inbox, "again")
    service.submit(ALICE, "nap", "again")
    settle(service)
    assert inbox.take() == ["yawn"]
    service.unsubscribe(ALICE, inbox)
    service.disconnect(ALICE, "again")
    settle(service)
    assert service.online() == []
    run(service, BOB, ALICE, "tell", "said while she was out")
    clock.now += 1
    [(task, outcome)] = run_due(service)  # resumed task output is dropped while offline
    assert (task.player, outcome) == (ALICE, ("done", None))
    service.connect(ALICE, "tomorrow")
    later = Inbox()
    service.subscribe(ALICE, later, "tomorrow")
    run(service, BOB, ALICE, "tell", "said now")
    assert later.texts() == ["said now"]


def test_the_buffer_keeps_the_latest_lines_and_says_how_many_it_lost(start, db):
    service = start(db, buffer_lines=3)
    service.connect(BOB, "tab")
    for word in ["one", "two", "three", "four", "five"]:
        run(service, BOB, BOB, "tell", word)
    inbox = Inbox()
    service.subscribe(BOB, inbox, "tab")
    settle(service)
    assert inbox.events == [  # initial location event is among dropped events
        {"type": "system", "text": "3 earlier lines of output were lost while no one was listening."},
        {"type": "text", "text": "three", "run": ANY},
        {"type": "text", "text": "four", "run": ANY},
        {"type": "text", "text": "five", "run": ANY},
    ]


def test_call_runs_on_the_world_thread_and_hands_back_its_result_or_error(start, db, path):
    service = start(db)
    assert service.call(lambda server: threading.current_thread().name).result(WAIT) == "moot-world"
    with pytest.raises(KeyError):
        service.call(lambda server: {}["missing"]).result(WAIT)
    # Mutations inside service.call() are persisted once the call returns.
    service.call(lambda server: server.db.set_value(ROCK, "description", "moved by a call")).result(WAIT)
    with Store(path) as fresh:
        assert fresh.load().get_value(ROCK, "description") == "moved by a call"
    with pytest.raises(RuntimeError, match="world thread"):
        service.run_due()


def test_a_failing_command_or_callback_does_not_stop_the_world(start, db, runtime, monkeypatch):
    command(db, ALICE, "def crash():\n    pass\n", ALICE, ["crash"])
    real_run = runtime.run

    def buggy_run(task, host):
        if task.frames and task.frames[0].verb == "crash":
            for frame in task.frames:
                runtime.release(frame)  # simulate Runtime.run cleanup on host error
            raise RuntimeError("a bug in the host")
        return real_run(task, host)

    monkeypatch.setattr(runtime, "run", buggy_run)
    service = start(db)
    inbox = Inbox()
    calls = []

    def nosy(event):  # subscriber callback that re-enters the world service
        calls.append(service.call(lambda server: server.db.name(ALICE)).result(WAIT))
        raise ValueError("a bug in the gateway")

    service.subscribe(ALICE, inbox)
    service.subscribe(ALICE, nosy)
    service.submit(ALICE, "crash")
    run(service, ALICE, ALICE, "tell", "still here")
    assert inbox.events == [
        {"type": "system", "text": "Something went wrong running that. It has been logged."},
        {"type": "text", "text": "still here", "run": ANY},
    ]
    assert calls == ["Alice", "Alice"]


def test_a_disconnect_reaches_the_connections_open_and_is_not_kept_for_the_next(start, db):
    service = start(db)

    def disconnect(text):
        service.call(lambda server: server.disconnect(ALICE, text)).result(WAIT)

    disconnect("Gone before you came.")  # offline: disconnect event dropped
    service.connect(ALICE, "tab")
    disconnect("Gone before you listened.")  # connected but unsubscribed: disconnect event dropped
    run(service, ALICE, ALICE, "tell", "kept")
    inbox = Inbox()
    service.subscribe(ALICE, inbox, "tab")
    settle(service)
    assert inbox.events == [LAB, {"type": "text", "text": "kept", "run": ANY}]
    disconnect("Wizard disconnected you.")
    settle(service)
    assert inbox.events[-1] == {
        "type": "disconnect",
        "text": "Wizard disconnected you.",
        "ended": False,
    }


def test_the_server_knows_who_is_connected_from_the_service(start, db):
    service = start(db)
    service.connect(BOB)
    service.connect(ALICE)
    settle(service)
    assert service.call(lambda server: sorted(server.online())).result(WAIT) == [ALICE, BOB]


def test_a_player_has_one_connection_and_the_close_of_one_replaced_leaves_nothing(start, db):
    service = start(db)
    service.connect(ALICE, "one")
    service.connect(ALICE, "two")  # replaces the first connection
    service.connect(BOB)
    service.disconnect(ALICE, "one")  # closing replaced connection is a no-op
    settle(service)
    assert service.online() == [ALICE, BOB]
    assert service.holds(ALICE, "two") and not service.holds(ALICE, "one")
    service.disconnect(ALICE, "two")
    settle(service)
    assert service.online() == [BOB] and not service.holds(ALICE, "two")


def test_presence_is_kept_for_the_connection_with_when_a_line_last_came_and_goes_on_as_another_takes_it(
    start, db, clock
):
    add_verb(db, CLOCK, "def ask(who):\n    return [idle_seconds(who), connected_seconds(who)]\n")
    service = start(db)

    def at(now, *items):
        # Advance clock before executing each queued operation.
        clock.now = now
        for fn, *args in items:
            fn(*args)
        settle(service)

    assert service.presence(ALICE) is None
    at(1000.0, (service.connect, ALICE, "tab one"))
    at(1100.0, (service.connect, ALICE, "tab two"))  # replaces first socket without disconnecting
    assert service.presence(ALICE) == (1000.0, 1000.0)  # connect and activity times stay at 1000
    at(1500.0, (service.submit, ALICE, "look", "tab two"))  # any submitted line updates idle time
    assert service.presence(ALICE) == (1000.0, 1500.0)
    at(1550.0, (service.submit, ALICE, "look", "tab one"))  # line from closing old socket still counts
    at(1600.0, (service.disconnect, ALICE, "tab one"))  # closing replaced socket is a no-op
    assert service.presence(ALICE) == (1000.0, 1550.0)
    # Server uses presence timestamps for idle_seconds() and connected_seconds().
    clock.now = 1700.0
    assert run(service, BOB, CLOCK, "ask", objref(ALICE)) == ("done", [150.0, 700.0])
    assert run(service, BOB, CLOCK, "ask", objref(BOB)) == ("done", [None, None])
    at(1900.0, (service.disconnect, ALICE, "tab two"))
    assert service.online() == [] and service.presence(ALICE) is None


def test_connecting_and_disconnecting_note_when_the_account_was_last_seen(start, db, clock):
    service = start(db)
    service.call(lambda server: server.store.create_account("Alice", "x", ALICE)).result(WAIT)

    def seen():
        return service.call(lambda server: server.store.account_for(ALICE)["last_seen"]).result(WAIT)

    assert seen() is None  # never connected yet
    clock.now = 2000.0
    service.connect(ALICE)
    service.connect(BOB)  # no account: last_seen update is skipped
    assert seen() == 2000.0
    clock.now = 2500.0
    service.disconnect(ALICE)
    assert seen() == 2500.0


def test_a_player_is_welcomed_as_they_come_into_the_world_not_as_a_connection_takes_their_place(start, db):
    welcome = "def welcome(who):\n    who.tell('Hello, ' + who.name + ', as ' + repr(player))\n"
    add_verb(db, ROOT, welcome, owner=WIZARD, perms="rx")  # #0 acts as sys in this test DB
    db.remove_verb(ROOM, "look")  # disable look so only welcome output is checked
    service = start(db)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    service.connect(ALICE)
    service.connect(ALICE, "tab")  # replacement connection does not re-run welcome
    settle(service)
    assert inbox.take() == [f"Hello, Alice, as #{ALICE}"]  # welcome runs as Alice's task
    service.disconnect(ALICE, "tab")
    service.connect(ALICE)  # fresh connection after disconnect
    settle(service)
    assert inbox.take() == [f"Hello, Alice, as #{ALICE}"]
    # Only a wizard-owned sys:welcome verb runs on connect.
    service.call(lambda server: server.db.remove_verb(ROOT, "welcome")).result(WAIT)
    service.call(lambda server: server.db.add_verb(ROOT, "welcome", welcome, owner=ALICE)).result(WAIT)
    service.disconnect(ALICE)
    service.connect(ALICE)
    settle(service)
    assert inbox.take() == []


# -- disconnect grace period --------------------------------------------------

WELCOME = "def welcome(who):\n    who.tell('Hello, ' + who.name)\n"
ASK = "def ask(who):\n    return [idle_seconds(who), connected_seconds(who), connected(who)]\n"


def attach(service, player, key, page=None, *, take=False):
    """Attach ``player``'s socket ``key`` for ``page`` on the world thread; return result or ``None``."""
    return service.call(lambda server: service.attach(player, key, page, take=take)).result(WAIT)


def resume(service, player, key, page=None):
    """Resume ``player``'s disconnect grace using socket ``key`` for their page."""
    attached = attach(service, player, key, page)
    assert attached is not None and not attached.joined, attached
    return attached.resumed


def test_a_lost_connection_leaves_its_player_present_for_the_grace_and_then_gone(start, db, clock):
    add_verb(db, ROOT, WELCOME, owner=WIZARD, perms="rx")  # #0 acts as sys in this test DB
    add_verb(db, CLOCK, ASK)
    service = start(db)
    assert service.presence_grace == 90.0  # defaults to PRESENCE_GRACE
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    clock.now = 1000.0
    service.connect(ALICE, "tab")
    settle(service)
    clock.now = 1010.0
    service.submit(ALICE, "zebra", "tab")  # record last activity timestamp
    settle(service)
    assert inbox.take() == ["Hello, Alice", "I don't understand that."]
    service.unsubscribe(ALICE, inbox)
    clock.now = 1020.0
    service.disconnect(ALICE, "tab", lost=True)
    settle(service)
    # During grace, Alice stays online with her original connect and idle timestamps.
    clock.now = 1100.0
    assert service.online() == [ALICE]
    assert run(service, BOB, CLOCK, "ask", objref(ALICE)) == ("done", [90.0, 100.0, True])
    assert run(service, BOB, CLOCK, "ask", objref(BOB)) == ("done", [None, None, False])
    # Once grace expires and due work runs, the normal disconnect executes.
    clock.now = 1109.0
    run_due(service)
    assert service.online() == [ALICE]
    clock.now = 1110.0
    run_due(service)
    assert service.online() == [] and service.presence(ALICE) is None
    assert run(service, BOB, CLOCK, "ask", objref(ALICE)) == ("done", [None, None, False])
    # Connecting after grace expiry counts as a fresh login and runs welcome.
    service.subscribe(ALICE, inbox)
    service.connect(ALICE, "again")
    settle(service)
    assert inbox.take() == ["Hello, Alice"]


@pytest.mark.parametrize("grace", [90, 0])
def test_a_close_on_purpose_or_of_a_connection_replaced_leaves_no_grace(start, db, grace):
    service = start(db, presence_grace=grace)
    service.connect(ALICE, "one")
    service.disconnect(ALICE, "one")  # explicit disconnect skips grace
    settle(service)
    assert service.online() == []
    service.connect(ALICE, "one")
    service.connect(ALICE, "two")
    service.disconnect(ALICE, "one", lost=True)  # lost socket was already replaced; no grace
    settle(service)
    assert not service.graced(ALICE) and service.holds(ALICE, "two")
    service.disconnect(ALICE, "two")
    settle(service)
    assert service.online() == []
    service.connect(BOB, "tab")
    service.disconnect(BOB, "tab", lost=True)  # grace=0 disconnects immediately
    service.disconnect(BOB, "never connected", lost=True)  # unknown socket key is a no-op
    settle(service)
    assert service.online() == ([BOB] if grace else [])
    with pytest.raises(ValueError, match="a presence grace is a number of seconds"):
        WorldService(None, None, presence_grace=-1)


def test_what_comes_in_the_grace_is_kept_for_the_connection_that_resumes_it(start, db, clock):
    add_verb(db, ROOT, WELCOME, owner=WIZARD, perms="rx")
    service = start(db)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    clock.now = 1000.0
    service.connect(ALICE, "tab")
    settle(service)
    assert inbox.take() == ["Hello, Alice"]
    service.unsubscribe(ALICE, inbox)
    run(service, BOB, ALICE, "tell", "said as she went")  # buffered even before disconnect arrives
    clock.now = 1030.0
    service.disconnect(ALICE, "tab", lost=True)
    run(service, BOB, ALICE, "tell", "one")
    room = {"type": "room", "id": ROOM, "name": "The Lab"}
    service.call(lambda server: server.notify_event(ALICE, room)).result(WAIT)
    clock.now = 1060.0
    said = [
        {"type": "text", "text": "said as she went", "run": ANY, "via": BOBS},
        {"type": "text", "text": "one", "run": ANY, "via": BOBS},
        room,
    ]
    assert resume(service, ALICE, "back") == Resumption(said, 0)
    assert not service.graced(ALICE) and service.holds(ALICE, "back")  # resumed: no longer in grace
    # Connect and idle timestamps are preserved across grace resumption.
    assert service.online() == [ALICE] and service.presence(ALICE) == (1000.0, 1000.0)
    clock.now = 2000.0
    run_due(service)
    assert service.online() == [ALICE]  # grace was cancelled on resume
    # Events arriving before subscribe() still buffer; welcome does not re-run.
    run(service, BOB, ALICE, "tell", "two")
    again = Inbox()
    service.subscribe(ALICE, again, "back")
    run(service, BOB, ALICE, "tell", "three")
    assert again.take() == ["two", "three"]
    assert service.presence(ALICE) == (1000.0, 1000.0)
    service.disconnect(ALICE, "back")
    settle(service)
    assert service.online() == []


def test_a_socket_that_resumed_the_grace_lost_before_it_subscribed_begins_it_again(start, db):
    service = start(db)
    service.connect(ALICE, "tab")
    service.disconnect(ALICE, "tab", lost=True)
    run(service, BOB, ALICE, "tell", "one")
    assert resume(service, ALICE, "back").events == [
        LAB,
        {"type": "text", "text": "one", "run": ANY, "via": BOBS},
    ]
    service.disconnect(ALICE, "back", lost=True)  # socket dropped before handshake completed
    run(service, BOB, ALICE, "tell", "two")
    assert service.online() == [ALICE]
    assert resume(service, ALICE, "later").events == [
        {"type": "text", "text": "two", "run": ANY, "via": BOBS}
    ]


def test_what_a_grace_keeps_keeps_the_run_of_each_text_event_so_its_blocks_come_back_as_they_were(start, db):
    # Missed events replayed on resume retain their original run IDs for client grouping.
    add_verb(db, CLOCK, "def chime():\n    player.tell('tick')\n    player.tell('tock')\n")
    service = start(db)
    service.connect(ALICE, "tab")
    service.disconnect(ALICE, "tab", lost=True)
    run(service, ALICE, CLOCK, "chime")
    run(service, BOB, ALICE, "tell", "Bob pages you.")
    run(service, ALICE, CLOCK, "chime")
    kept = resume(service, ALICE, "back").events
    first, page, second = kept[1]["run"], kept[3]["run"], kept[4]["run"]
    assert len({first, page, second}) == 3 and kept == [
        LAB,
        {"type": "text", "text": "tick", "run": first},
        {"type": "text", "text": "tock", "run": first},
        {"type": "text", "text": "Bob pages you.", "run": page, "via": BOBS},
        {"type": "text", "text": "tick", "run": second},
        {"type": "text", "text": "tock", "run": second},
    ]
    # Pre-subscribe buffered events also preserve their original run IDs.
    run(service, ALICE, CLOCK, "chime")
    inbox = Inbox()
    service.subscribe(ALICE, inbox, "back")
    settle(service)
    [tick, tock] = inbox.events
    assert tick["run"] == tock["run"] > second


def test_a_grace_keeps_so_much_counts_what_it_lets_go_and_then_shows_the_room(start, db, monkeypatch):
    monkeypatch.setattr(service_module, "GRACE_EVENTS", 3)
    look = "def look():\n    player.tell('You are in ' + player.location.name + '.')\n"
    add_verb(db, ROOM, look, owner=WIZARD)
    service = start(db)
    service.connect(ALICE, "tab")
    service.disconnect(ALICE, "tab", lost=True)
    for word in ["one", "two", "three", "four", "five"]:
        run(service, BOB, ALICE, "tell", word)
    resumed = resume(service, ALICE, "back")  # initial location event is among dropped events
    assert ([e["text"] for e in resumed.events], resumed.dropped) == (["three", "four", "five"], 3)
    # Because events were dropped, look runs automatically and buffers for the subscriber.
    inbox = Inbox()
    service.subscribe(ALICE, inbox, "back")
    settle(service)
    assert inbox.take() == ["You are in The Lab."]
    # Byte limit check: two 112-byte JSON events (with run and via) exceed the 200-byte cap.
    monkeypatch.setattr(service_module, "GRACE_EVENTS", 500)
    monkeypatch.setattr(service_module, "GRACE_BYTES", 200)
    service.unsubscribe(ALICE, inbox)
    service.disconnect(ALICE, "back", lost=True)
    run(service, BOB, ALICE, "tell", "x" * 40)
    run(service, BOB, ALICE, "tell", "y" * 40)
    resumed = resume(service, ALICE, "again")
    assert ([e["text"] for e in resumed.events], resumed.dropped) == (["y" * 40], 1)
    service.subscribe(ALICE, inbox, "again")
    settle(service)
    assert inbox.take() == ["You are in The Lab."]
    # When no events were dropped, resume does not re-run look.
    service.unsubscribe(ALICE, inbox)
    service.disconnect(ALICE, "again", lost=True)
    assert resume(service, ALICE, "last") == Resumption([], 0)
    service.subscribe(ALICE, inbox, "last")
    settle(service)
    assert inbox.take() == []
    # A new page taking over always runs look even if no events were dropped.
    service.unsubscribe(ALICE, inbox)
    service.disconnect(ALICE, "last", lost=True)
    assert attach(service, ALICE, "new", "another page", take=True).resumed == Resumption([], 0)
    service.subscribe(ALICE, inbox, "new")
    settle(service)
    assert inbox.take() == ["You are in The Lab."]


def test_a_grace_past_the_most_at_once_ends_the_one_that_began_first_as_if_its_time_were_up(start, db, clock):
    add_verb(db, CLOCK, ASK)
    service = start(db, max_graces=2)
    assert WorldService(None, None).max_graces == 1000  # defaults to MAX_GRACES
    for player in (ALICE, BOB, WIZARD):
        service.connect(player, "tab")
    clock.now = 1010.0
    service.disconnect(ALICE, "tab", lost=True)
    run(service, BOB, ALICE, "tell", "for Alice")
    clock.now = 1020.0
    service.disconnect(BOB, "tab", lost=True)
    settle(service)
    assert [service.graced(p) for p in (ALICE, BOB)] == [True, True]
    # Adding a third grace evicts the oldest (Alice's), disconnecting her immediately.
    clock.now = 1030.0
    service.disconnect(WIZARD, "tab", lost=True)
    settle(service)
    assert [service.graced(p) for p in (ALICE, BOB, WIZARD)] == [False, True, True]
    assert service.online() == sorted([BOB, WIZARD]) and service.presence(ALICE) is None
    assert run(service, WIZARD, CLOCK, "ask", objref(ALICE)) == ("done", [None, None, False])
    assert service.call(lambda server: server.status(ALICE)).result(WAIT) == "offline"
    inbox = Inbox()  # evicted grace buffer is discarded
    service.subscribe(ALICE, inbox)
    settle(service)
    assert inbox.take() == []
    # Reconnecting after eviction joins fresh rather than resuming.
    assert attach(service, ALICE, "back").joined
    service.disconnect(ALICE, "back")
    # Bob's grace resumes normally; Wizard's expires when its timer elapses.
    assert resume(service, BOB, "back") == Resumption([NOWHERE], 0)
    clock.now = 1120.0
    run_due(service)
    assert service.online() == [BOB] and not service.graced(WIZARD)
    for value in (0, -1, 1.5, "2", True, None):
        with pytest.raises(ValueError, match="the most graces at once is a whole number, 1 or more"):
            WorldService(None, None, max_graces=value)


def test_a_disconnect_event_or_leave_ends_a_grace_at_once(start, db):
    service = start(db)

    def boot():
        disconnect = lambda server: server.disconnect(ALICE, "Wizard disconnected you.")  # noqa: E731
        service.call(disconnect).result(WAIT)

    for end in [boot, lambda: service.leave(ALICE)]:
        service.connect(ALICE, "tab")
        service.disconnect(ALICE, "tab", lost=True)
        run(service, BOB, ALICE, "tell", "meanwhile")
        assert service.online() == [ALICE]
        end()
        settle(service)
        assert service.online() == [] and not service.graced(ALICE)
        # Stopping discards grace buffers and pending disconnect events.
        inbox = Inbox()
        service.subscribe(ALICE, inbox)
        settle(service)
        assert inbox.events == []
        service.unsubscribe(ALICE, inbox)
    # Players with an open socket are not in grace and stay connected.
    service.connect(BOB, "tab")
    service.leave(BOB)
    settle(service)
    assert service.online() == [BOB]


def test_the_names_things_showed_a_player_are_kept_through_their_grace_and_go_as_they_do(start, db, clock):
    # Shown display-name cache persists across grace and clears on full disconnect (grace expiry or
    # explicit logout), so reconnecting starts from stored object names.
    add_verb(db, ROCK, "def get_display_name():\n    return 'a pebble'\n", owner=WIZARD, perms="rx")
    add_verb(db, ALICE, "def glance():\n    return name_of(Obj(4))\n", owner=ALICE, perms="rx")
    service = start(db)

    def shown() -> dict:
        return service.call(lambda server: server.shown_names(ALICE)).result(WAIT)

    assert run(service, ALICE, ALICE, "glance") == ("done", "a pebble")
    assert shown() == {}  # offline player has no shown-name cache
    for end in ("grace", "leave"):
        service.connect(ALICE, "tab")
        assert run(service, ALICE, ALICE, "glance") == ("done", "a pebble")
        assert shown() == {ROCK: "a pebble"}
        if end == "grace":
            service.disconnect(ALICE, "tab", lost=True)
            settle(service)
            assert service.graced(ALICE) and shown() == {ROCK: "a pebble"}  # cache survives during grace
            clock.now += service.presence_grace + 1
            run_due(service)  # expire grace
            assert not service.graced(ALICE)
        else:
            service.disconnect(ALICE, "tab")
            settle(service)
        assert service.online() == [] and shown() == {}, end


def test_a_connect_in_the_grace_takes_it_up_with_what_was_kept_and_no_welcome(start, db, clock):
    # When another page takes over during grace, connect flushes buffered events to it.
    add_verb(db, ROOT, WELCOME, owner=WIZARD, perms="rx")
    db.remove_verb(ROOM, "look")  # disable look to isolate replayed grace events
    service = start(db)
    first, second = Inbox(), Inbox()
    service.subscribe(ALICE, first)
    clock.now = 1000.0
    service.connect(ALICE, "one")
    settle(service)
    assert first.take() == ["Hello, Alice"]
    service.unsubscribe(ALICE, first)
    service.disconnect(ALICE, "one", lost=True)
    run(service, BOB, ALICE, "tell", "meanwhile")
    clock.now = 1050.0
    service.subscribe(ALICE, second)
    service.connect(ALICE, "two", "another page")
    settle(service)
    assert second.take() == ["meanwhile"]  # replays grace buffer without re-running welcome
    assert service.presence(ALICE) == (1000.0, 1000.0)
    clock.now = 2000.0
    run_due(service)
    assert service.online() == [ALICE]


def test_a_restart_forgets_the_grace_and_a_player_back_after_one_connects_afresh(start, db):
    add_verb(db, ROOT, WELCOME, owner=WIZARD, perms="rx")
    first = start(db)
    first.connect(ALICE, "tab")
    first.disconnect(ALICE, "tab", lost=True)
    run(first, BOB, ALICE, "tell", "before the restart")
    assert first.online() == [ALICE]
    first.stop()
    second = start()  # restart service from the same SQLite store
    assert second.online() == [] and not second.graced(ALICE)
    inbox = Inbox()
    second.subscribe(ALICE, inbox)
    assert attach(second, ALICE, "back").joined  # after restart, socket joins fresh without resuming
    settle(second)
    assert inbox.take() == ["Hello, Alice"]
    with pytest.raises(RuntimeError, match="world thread"):
        second.attach(ALICE, "back")


# -- online/offline hooks: came_online and went_offline --------------------------------------------


@pytest.fixture
def core():
    """Create a core world with Alice and Bob in the start room for connect/disconnect hook tests."""
    db = DB()
    build_world(db)
    return db, make_player(db, "Alice"), make_player(db, "Bob")


def said(inbox: Inbox) -> list[str]:
    """Drain text messages from ``inbox``, skipping room-card and disconnect events."""
    with inbox._lock:
        events, inbox.events[:] = list(inbox.events), []
    return [e["text"] for e in events if "text" in e and e.get("type") in ("text", "error", "system")]


def in_the_room(start, core):
    """Start the core world with Bob and Alice connected; return ``(service, bob_inbox, alice_inbox)``."""
    db, alice, bob = core
    service = start(db)
    room, hers = Inbox(), Inbox()
    service.subscribe(bob, room)
    service.connect(bob, "tab")
    settle(service)
    said(room)  # clear Bob's welcome
    service.subscribe(alice, hers)
    service.connect(alice, "tab")
    settle(service)
    return service, room, hers


def test_a_fresh_connect_runs_on_connect_after_the_welcome_and_a_second_runs_nothing(start, core):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)
    # Connect runs welcome, room look, then came_online (notifying others in the room, not Alice).
    assert said(room) == ["Alice has connected."]
    welcomed = said(hers)
    # Events from before Alice connected are not buffered; she sees only her welcome and room card.
    assert welcomed[0].startswith("Welcome, Alice.") and welcomed[-1].endswith("\nBob is here.")  # room card
    assert not any("connected" in line for line in welcomed)
    # Another page taking over skips welcome/came_online but runs look; closing the replaced socket later
    # does not trigger went_offline.
    service.connect(alice, "other", "another page")
    service.disconnect(alice, "tab")
    settle(service)
    assert said(room) == [] and said(hers)[0].startswith("The First Room\n")
    assert service.online() == sorted([alice, bob]) and service.holds(alice, "other")


def test_coming_and_going_is_told_to_whoever_is_connected_in_their_grace_too_and_kept_for_no_one_else(
    start, core
):
    db, alice, bob = core
    carol = make_player(db, "Carol")  # in room but never connected
    service, room, hers = in_the_room(start, core)
    said(room), said(hers)
    # While Bob is in disconnect grace, he remains online and buffers room events.
    service.unsubscribe(bob, room)
    service.disconnect(bob, "tab", lost=True)
    settle(service)
    service.unsubscribe(alice, hers)
    service.disconnect(alice, "tab")  # explicit disconnect runs went_offline
    settle(service)
    resumed = resume(service, bob, "back")
    assert [e.get("text") for e in resumed.events] == ["Alice has disconnected."]
    # Offline Carol receives no buffered events for Alice's connect or disconnect.
    hers_too = Inbox()
    service.subscribe(carol, hers_too)
    service.connect(carol, "tab")
    settle(service)
    welcomed = said(hers_too)
    assert welcomed[0].startswith("Welcome, Carol.") and not any("connected" in line for line in welcomed)


def test_a_connection_lost_into_the_grace_and_resumed_runs_neither_hook(start, core, clock):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)
    said(room)
    said(hers)
    service.unsubscribe(alice, hers)
    service.disconnect(alice, "tab", lost=True)  # entering grace does not notify the room
    settle(service)
    assert said(room) == []
    clock.now += 30
    run_due(service)
    assert resume(service, alice, "back") is not None  # resuming grace skips welcome and came_online
    service.subscribe(alice, hers, "back")
    settle(service)
    assert said(room) == [] and said(hers) == []
    clock.now += 1000
    run_due(service)
    assert said(room) == [] and service.online() == sorted([alice, bob])


def test_a_pages_socket_back_before_the_world_heard_the_last_go_takes_its_place_and_that_ones_close_is_moot(
    start, core, clock
):
    # Simulates a mobile browser opening a new socket before the dead one's close arrives.
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)  # Alice connected at t=1000 without a page id
    clock.now = 1010.0
    service.submit(alice, "zebra", "tab")  # record last activity
    settle(service)
    said(room), said(hers)
    service.unsubscribe(alice, hers)
    clock.now = 1100.0
    assert attach(service, alice, "back") == Attachment(joined=False, resumed=Resumption([], 0))
    assert service.presence(alice) == (1000.0, 1010.0)  # connect and idle timestamps preserved
    again = Inbox()
    service.subscribe(alice, again, "back")
    settle(service)
    assert said(room) == [] and said(again) == []  # no welcome, came_online, or look
    # Late close of the replaced socket does not trigger grace or went_offline.
    service.disconnect(alice, "tab", lost=True)
    run(service, bob, alice, "tell", "still there?")
    assert not service.graced(alice) and service.online() == sorted([alice, bob])
    assert said(again) == ["still there?"] and said(room) == []
    assert service.presence(alice) == (1000.0, 1010.0)
    clock.now += 1000
    run_due(service)
    assert said(room) == [] and service.online() == sorted([alice, bob])
    with pytest.raises(RuntimeError, match="world thread"):
        service.attach(alice, "again")


def test_another_pages_socket_is_refused_unless_it_takes_the_player_and_the_one_it_took_from_hears_no_more(
    start, core, clock
):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)  # both on 'tab' with page id None
    said(room), said(hers)
    service.unsubscribe(alice, hers)
    hers = Inbox()
    service.subscribe(alice, hers, "tab")  # subscribe bound to socket key
    # A background reconnect from a different page is rejected when take=False.
    assert attach(service, alice, "hidden", "other page") is None
    assert service.holds(alice, "tab") and said(room) == [] and said(hers) == []
    # Taking over from another page keeps the session alive and runs look.
    clock.now += 60
    assert attach(service, alice, "new", "new page", take=True) == Attachment(joined=False, resumed=None)
    assert service.holds(alice, "new") and not service.holds(alice, "tab")
    assert service.presence(alice) == (1000.0, 1000.0)
    run(service, bob, alice, "tell", "for whoever has her")
    assert said(hers) == []  # replaced socket stops receiving events; new events buffer for replacement
    mine = Inbox()
    service.subscribe(alice, mine, "new")
    settle(service)
    heard = said(mine)
    assert heard[0].startswith("The First Room\n") and heard[-1] == "for whoever has her"
    # Late disconnect or subscribe from the replaced socket is ignored and receives no buffered events.
    late = Inbox()
    service.subscribe(alice, late, "tab")
    service.disconnect(alice, "tab")
    run(service, bob, alice, "tell", "still here")
    assert said(late) == [] and said(mine) == ["still here"]
    assert said(room) == [] and service.online() == sorted([alice, bob])
    # Original page cannot silently reclaim the session (even in grace) without take=True.
    assert attach(service, alice, "back", None) is None
    service.unsubscribe(alice, mine)
    service.disconnect(alice, "new", lost=True)
    run(service, bob, alice, "tell", "while away")
    assert attach(service, alice, "back", None) is None and service.graced(alice)
    taken = attach(service, alice, "back", None, take=True)
    assert [e["text"] for e in taken.resumed.events] == ["while away"] and not service.graced(alice)
    assert said(room) == []  # no disconnect/reconnect announcements


def test_two_sockets_that_take_the_player_at_once_leave_the_later_one_connected(start, core):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)
    said(room), said(hers)
    first = attach(service, alice, "one", "page one", take=True)
    second = attach(service, alice, "two", "page two", take=True)
    assert first == second == Attachment(joined=False, resumed=None)
    assert service.holds(alice, "two") and not service.holds(alice, "one")
    service.disconnect(alice, "one")  # close of superseded socket is ignored
    service.disconnect(alice, "tab", lost=True)  # close of original socket is ignored
    settle(service)
    assert service.holds(alice, "two") and not service.graced(alice) and said(room) == []


QUIZ = """
def quiz():
    answer = ask('What is your quest?')
    player.tell('You said ' + repr(answer))
"""


def test_a_question_waiting_is_the_players_whichever_socket_takes_them(start, core):
    db, alice, bob = core
    db.add_verb(alice, "quiz", textwrap.dedent(QUIZ), owner=alice, commands=["quiz"])
    service, room, hers = in_the_room(start, core)
    said(room), said(hers)
    service.submit(alice, "quiz", "tab")
    settle(service)
    asked = service.call(lambda server: server.prompt_event(alice)).result(WAIT)
    assert asked["text"] == "What is your quest?"
    assert attach(service, alice, "new", "new page", take=True) is not None
    # Pending prompt survives takeover and can be answered from the new socket.
    assert service.call(lambda server: server.prompt_event(alice)).result(WAIT) == asked
    mine = Inbox()
    service.subscribe(alice, mine, "new")
    service.submit(alice, "Arthur", "new")
    settle(service)
    assert said(mine)[-1] == "You said 'Arthur'"


def test_a_grace_that_ends_runs_on_disconnect_as_does_a_close_on_purpose(start, core, clock):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)
    said(room)
    service.unsubscribe(alice, hers)
    service.disconnect(alice, "tab", lost=True)
    settle(service)  # process at current fake-clock time
    clock.now += service.presence_grace - 1
    run_due(service)
    assert said(room) == []  # still in grace
    clock.now += 1
    run_due(service)
    assert said(room) == ["Alice has disconnected."]  # grace expired; went_offline runs as Alice's task
    # Reconnecting starts a fresh session; explicit disconnect (e.g. logout) skips grace.
    service.subscribe(alice, hers)
    service.connect(alice, "again")
    settle(service)
    assert said(room) == ["Alice has connected."]
    service.disconnect(alice, "again")
    settle(service)
    assert said(room) == ["Alice has disconnected."]
    assert service.online() == [bob]


def test_quit_and_a_boot_run_on_disconnect_once_the_connection_has_gone(start, core):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)
    said(room)
    said(hers)
    # @quit emits disconnect; went_offline runs once the gateway closes the socket.
    service.submit(alice, "@quit", "tab")
    settle(service)
    assert hers.events[-1] == {"type": "disconnect", "text": "Goodbye.", "ended": False, "quit": True}
    assert said(room) == []  # still online until socket closes
    service.unsubscribe(alice, hers)
    service.disconnect(alice, "tab")  # gateway closes socket after @quit
    settle(service)
    assert said(room) == ["Alice has disconnected."]
    # Booting a player in grace ends grace immediately and runs went_offline.
    service.connect(alice, "tab")
    settle(service)
    assert said(room) == ["Alice has connected."]
    service.disconnect(alice, "tab", lost=True)
    settle(service)
    assert said(room) == []
    service.call(lambda server: server.store.create_account("Alice", "x", alice)).result(
        WAIT
    )  # target of boot
    service.submit(CORE_WIZARD, "@boot Alice")
    settle(service)
    assert said(room) == ["Alice has disconnected."]
    assert service.online() == [bob]


# -- connection timestamps: last_connect_time and last_disconnect_time -------------------------------


def times(service, who: int) -> list:
    """Return ``who``'s ``[last_connect_time, last_disconnect_time]``, asserting DB and store match."""
    names = ("last_connect_time", "last_disconnect_time")

    def read(server):
        stored = server.store.load()
        return [server.db.get_value(who, name) for name in names], [
            stored.get_value(who, name) for name in names
        ]

    held, stored = service.call(read).result(WAIT)
    assert held == stored  # persisted immediately on change
    return held


def last_seen(service, who: int) -> float | None:
    return service.call(lambda server: server.store.account_for(who)["last_seen"]).result(WAIT)


def test_coming_into_the_world_and_going_for_good_write_each_time_by_the_clock_with_last_seen(
    start, core, clock
):
    db, alice, bob = core
    service = start(db)
    service.call(lambda server: server.store.create_account("alice", "x", alice)).result(WAIT)
    assert times(service, alice) == [None, None]  # never connected
    clock.now = 2000.75
    service.connect(alice, "tab")
    settle(service)
    assert times(service, alice) == [2000, None]  # integer epoch seconds from fake clock
    assert last_seen(service, alice) == 2000.75  # account last_seen updates alongside it
    # Timestamp properties are stored as wizard-owned records on the player.
    record = service.call(lambda server: server.db.objects[alice]["props"]["last_connect_time"]).result(WAIT)
    assert record == {"value": 2000, "owner": CORE_WIZARD, "perms": "r"}
    clock.now = 2600.0
    service.disconnect(alice, "tab")  # explicit disconnect
    settle(service)
    assert times(service, alice) == [2000, 2600] and last_seen(service, alice) == 2600.0
    # Reconnecting updates last_connect_time; players without accounts still track timestamps.
    clock.now = 3000.0
    service.connect(alice, "again")
    service.connect(bob, "tab")
    settle(service)
    assert times(service, alice) == [3000, 2600] and times(service, bob) == [3000, None]
    # Booting records last_disconnect_time once the socket closes.
    service.call(lambda server: server.store.create_account("bob", "x", bob)).result(WAIT)
    clock.now = 3100.0
    service.submit(CORE_WIZARD, "@boot Bob")
    settle(service)
    service.disconnect(bob, "tab")  # gateway closes booted socket
    settle(service)
    assert times(service, bob) == [3000, 3100] and last_seen(service, bob) == 3100.0


def test_a_grace_that_resumes_or_a_socket_that_takes_the_player_writes_neither_time_and_one_that_ends_does(
    start, core, clock
):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)  # both connected at t=1000
    assert times(service, alice) == [1000, None] and said(room) == ["Alice has connected."]
    service.unsubscribe(alice, hers)
    clock.now = 1100.0
    service.disconnect(alice, "tab", lost=True)  # grace keeps player online
    settle(service)
    clock.now = 1150.0
    assert resume(service, alice, "back") is not None  # resumed within grace
    assert times(service, alice) == [1000, None]
    clock.now = 1200.0
    assert attach(service, alice, "new", "another page", take=True) is not None  # another page takes over
    assert times(service, alice) == [1000, None]
    # If lost again without returning, last_disconnect_time is recorded when grace expires (matching
    # @who and connected()).
    clock.now = 1300.0
    service.disconnect(alice, "new", lost=True)
    settle(service)
    clock.now = 1300.0 + service.presence_grace - 1
    run_due(service)
    assert times(service, alice) == [1000, None]
    clock.now = 1300.0 + service.presence_grace
    run_due(service)
    assert times(service, alice) == [1000, 1390] and said(room) == ["Alice has disconnected."]
    assert times(service, bob) == [1000, None]


def test_a_time_and_the_accounts_last_seen_are_written_in_one_transaction(start, core, clock, monkeypatch):
    db, alice, bob = core
    service = start(db)
    service.call(lambda server: server.store.create_account("alice", "x", alice)).result(WAIT)

    def full(store, obj, when=None):
        raise OSError("disk full")

    monkeypatch.setattr(Store, "seen", full)  # simulate store failure on account last_seen write
    clock.now = 2000.0
    service.connect(alice, "tab")
    settle(service)
    stored = service.call(lambda server: server.store.load().get_value(alice, "last_connect_time"))
    assert stored.result(WAIT) is None and last_seen(service, alice) is None


def test_everyone_still_present_as_the_world_stops_goes_with_it(start, core, clock):
    db, alice, bob = core
    service, room, hers = in_the_room(start, core)  # both connected at t=1000
    service.disconnect(bob, "tab", lost=True)  # Bob enters grace
    settle(service)
    clock.now = 1500.0
    service.stop()
    after = start()  # reload world from store
    assert times(after, alice) == [1000, 1500] and times(after, bob) == [1000, 1500]
    assert after.online() == []


def test_whoever_was_on_as_the_world_stopped_with_no_word_went_at_its_last_write(start, core, clock):
    # Crash recovery: if the process dies before writing last_disconnect_time, startup backfills it
    # (and account last_seen) with the store's last write timestamp for any still-connected player.
    db, alice, bob = core
    service, _room, _hers = in_the_room(start, core)  # both connected at t=1000
    service.call(lambda server: server.store.create_account("alice", "x", alice)).result(WAIT)
    clock.now = 1200.0
    service.submit(alice, "@describe me as A tall figure.")  # advances store's last write timestamp
    settle(service)
    service.server.note_times = lambda *args: None  # simulate ungraceful crash skipping shutdown writes
    clock.now = 5000.0
    service.stop()
    after = start()
    assert times(after, alice) == [1000, 1200] and times(after, bob) == [1000, 1200]
    assert last_seen(after, alice) == 1200.0
    # Players who already disconnected or never connected are left untouched.
    assert times(after, CORE_WIZARD) == [None, None]


def test_the_store_says_when_the_world_last_wrote_or_else_when_an_account_was_last_seen(path):
    with Store(path) as store:
        assert store.last_write() is None  # fresh store has no writes yet
        store.save_db(DB())
        store.create_account("alice", "x", 5)
        store.seen(5, 900.0)
        assert store.last_write() == 900.0  # legacy store without written_at falls back to file mtime
        store.wrote(1234.5)
        store.seen(5, 2000.0)
        assert store.last_write() == 1234.5  # tracks world writes, not account sign-ins


def eventually(condition) -> bool:
    """Poll until ``condition()`` returns True or ``WAIT`` seconds elapse."""
    deadline = time.monotonic() + WAIT
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.005)
    return True


def test_the_world_warms_sessions_while_idle_and_gives_them_back_when_it_stops(start, db, runtime):
    assert (runtime.warm_sessions, runtime.warm_text_sessions) == (4, 3)
    add_verb(db, ROOM, "def hum():\n    return str(Text(['hum']))\n")
    service = start(db)

    def warm():
        return (runtime.warm_count, runtime.warm_text_count)

    assert eventually(lambda: warm() == (4, 3))  # pool pre-warms while idle
    # look runs 6 frames (look, describe, and 4 tells): 4 consume plain warm sessions; none needs a Text
    # session.
    assert run(service, ALICE, ROOM, "look") == ("done", None)
    stats = runtime.stats
    assert (stats["frames"], stats["warm_frames"], stats["warm_text_frames"]) == (6, 4, 0)
    assert eventually(lambda: warm() == (4, 3))  # pool refills while idle
    # A verb referencing Text consumes a warm Text session, which is then replenished.
    assert run(service, ALICE, ROOM, "hum") == ("done", "hum")
    assert (runtime.stats["warm_frames"], runtime.stats["warm_text_frames"]) == (4, 1)
    assert eventually(lambda: warm() == (4, 3))
    service.stop()
    assert warm() == (0, 0)
    assert runtime.stats["warm_discarded"] == runtime.stats["warm_text_discarded"] == 0


def test_no_worker_stays_lent_once_the_world_stops(path, db, pool, clock):
    # Callers hold workers while callees run and idle services hold warm sessions; stopping returns every
    # worker to the pool.
    lending = Lending(pool)
    runtime = Runtime(lending)
    add_verb(db, CLOCK, "def nap():\n    return this.doze()\n")
    add_verb(db, CLOCK, "def doze():\n    suspend(60)\n")
    store = Store(path)
    store.save_db(db)
    service = WorldService(store, runtime, clock=clock, tick_secs=3600.0)
    service.start()
    try:
        assert run(service, ALICE, ROOM, "look") == (
            "done",
            None,
        )  # look stays held while describe and tells execute
        assert run(service, ALICE, CLOCK, "nap") == ("suspended", 60.0)
        assert eventually(lambda: (runtime.warm_count, runtime.warm_text_count) == (4, 3))
        assert lending.out == 7  # only the 7 warm sessions remain checked out
    finally:
        service.stop()
        store.close()
    assert lending.out == 0
    assert runtime.stats["held_resumes"] > 0


# -- waiting tasks --------------------------------------------------------------

NAP = """
def nap():
    player.tell('yawn')
    suspend(1)
    player.tell('awake')
"""


def test_a_suspended_task_resumes_once_the_clock_passes_its_time(start, db, clock):
    command(db, ALICE, NAP, ALICE, ["nap"])
    service = start(db)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    service.submit(ALICE, "nap")
    settle(service)
    assert inbox.take() == ["yawn"]
    clock.now += 0.5
    assert run_due(service) == []
    clock.now += 0.5
    [(task, outcome)] = run_due(service)
    assert (task.player, outcome) == (ALICE, ("done", None))
    assert inbox.take() == ["awake"]
    assert service.call(lambda server: (server.db.tasks, server.store.all_tasks())).result(WAIT) == ([], [])


def test_the_loop_runs_due_work_every_tick_by_itself(start, db, clock):
    command(db, ALICE, NAP, ALICE, ["nap"])
    service = start(db, tick_secs=0.01)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    service.submit(ALICE, "nap")
    settle(service)
    assert inbox.take() == ["yawn"]
    inbox.arrived.clear()
    clock.now += 1
    assert inbox.arrived.wait(WAIT)
    assert inbox.take() == ["awake"]


def test_fork_runs_later_for_the_player_and_kill_task_cancels(start, db, clock):
    add_verb(db, ROCK, "def chime(n):\n    player.tell('chime ' + str(n))\n", owner=WIZARD)
    add_verb(db, CLOCK, "def later(n):\n    return fork(5, Obj(4), 'chime', n)\n")
    add_verb(db, CLOCK, "def cancel(task_id):\n    kill_task(task_id)\n")
    service = start(db)
    inbox = Inbox()
    service.subscribe(BOB, inbox)
    _, first = run(service, BOB, CLOCK, "later", 1)
    _, second = run(service, BOB, CLOCK, "later", 2)
    assert run(service, ALICE, CLOCK, "cancel", second) == ("done", None)  # Alice's verb forked both tasks
    clock.now += 5
    assert [outcome for _task, outcome in run_due(service)] == [("done", None)]
    assert inbox.texts() == ["chime 1"]
    assert first != second


# -- schedules ------------------------------------------------------------------

TICK = "def tick():\n    player.tell('tick')\n"
PLAN = "def plan(verb, every=None, cron=None):\n    schedule(this, verb, every=every, cron=cron)\n"


@pytest.fixture
def scheduling(start, db, clock):
    """Start a service with a schedulable clock object and Alice's inbox."""
    add_verb(db, CLOCK, TICK)
    add_verb(db, CLOCK, PLAN)
    service = start(db)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)
    return service, inbox


def run_at(service, clock, *times):
    ran = []
    for t in times:
        clock.now = t
        ran += [outcome for _task, outcome in run_due(service)]
    return ran


def ticks_at(service, clock, inbox, *times):
    """Advance the clock through ``times``, run due schedules, and return times when ``tick`` ran."""
    ticked = []
    for t in times:
        run_at(service, clock, t)
        ticked += [t for text in inbox.take() if text == "tick"]
    return ticked


def test_a_schedule_runs_on_its_interval_and_registering_again_replaces_it(scheduling, clock):
    service, inbox = scheduling
    assert run(service, ALICE, CLOCK, "plan", "tick", every=10) == ("done", None)
    # Late runs preserve the schedule phase: running at 1031 schedules next run at 1040, not 1041.
    ticked = ticks_at(service, clock, inbox, 1005, 1010, 1015, 1020, 1031, 1039, 1040)
    assert ticked == [1010, 1020, 1031, 1040]

    assert run(service, ALICE, CLOCK, "plan", "tick", every=30) == ("done", None)
    assert ticks_at(service, clock, inbox, 1050, 1060, 1070, 1100) == [1070, 1100]
    [row] = service.call(lambda server: server.store.all_schedules()).result(WAIT)
    assert (row["interval_secs"], row["next_run"]) == (30.0, 1130.0)


def test_a_cron_schedule_runs_at_the_minutes_it_names(scheduling, clock):
    service, inbox = scheduling
    assert run(service, ALICE, CLOCK, "plan", "tick", cron="*/5 * * * *") == ("done", None)
    # Epoch 1200 is 00:20 UTC; 1500 is 00:25 UTC.
    assert ticks_at(service, clock, inbox, 1199, 1200, 1201, 1499, 1500) == [1200, 1500]


def test_a_schedule_missed_for_a_long_time_runs_once_and_counts_on_from_now(scheduling, clock):
    service, inbox = scheduling
    run(service, ALICE, CLOCK, "plan", "tick", every=10)
    assert ticks_at(service, clock, inbox, 5000) == [5000]
    assert ticks_at(service, clock, inbox, 5009, 5010) == [5010]


FLAKY = """
def flaky():
    if not this.ready:
        raise ValueError('not ready')
    player.tell('fine')
"""


def test_three_errors_in_a_row_pause_a_schedule_and_tell_its_owner(start, db, clock):
    db.add_prop(CLOCK, "ready", False, owner=ALICE)
    add_verb(db, CLOCK, FLAKY)
    add_verb(db, CLOCK, PLAN)
    service = start(db)
    inbox = Inbox()
    service.subscribe(ALICE, inbox)

    def ready(value):
        service.call(lambda server: server.db.set_value(CLOCK, "ready", value)).result(WAIT)

    run(service, ALICE, CLOCK, "plan", "flaky", every=10)
    assert [kind for kind, _detail in run_at(service, clock, 1010, 1020)] == ["error", "error"]
    ready(True)
    assert run_at(service, clock, 1030) == [("done", None)]  # success resets consecutive failure count
    ready(False)
    outcomes = run_at(service, clock, 1040, 1050, 1060, 1070, 1080)
    assert [kind for kind, _detail in outcomes] == ["error", "error", "error"]  # paused after 3 failures

    # Verb owner Alice receives each traceback followed by the pause notice.
    events = inbox.events
    paused = "#5.flaky failed 3 times in a row, so its schedule is paused. Schedule it again to resume it."
    error = "ValueError: not ready"
    assert [e["text"].split("\n")[-1] for e in events] == [error, error, "fine", error, error, error, paused]
    assert events[-1]["type"] == "system"
    # Each traceback is a single error event identifying object, verb, and line.
    tracebacks = [e for e in events if e["type"] == "error"]
    assert all(e["text"].startswith("Traceback (most recent call last):") for e in tracebacks)
    assert {(e["object"], e["verb"], e["line"]) for e in tracebacks} == {(CLOCK, "flaky", 4)}
    [row] = service.call(lambda server: server.store.all_schedules()).result(WAIT)
    assert (row["enabled"], row["failures"]) == (False, 3)

    # Re-registering the schedule clears the pause.
    ready(True)
    run(service, ALICE, CLOCK, "plan", "flaky", every=10)
    assert run_at(service, clock, 1090) == [("done", None)]


def test_a_schedule_runs_as_its_owner_for_its_owner(start, db, clock):
    add_verb(
        db,
        CLOCK,
        "def whoami():\n    player.tell(repr([player, caller, caller_perms()]))\n",
    )
    add_verb(db, ROOM, "def plan(clock):\n    schedule(clock, 'whoami', every=1)\n", owner=WIZARD)
    service = start(db)
    wizard, alice = Inbox(), Inbox()
    service.subscribe(WIZARD, wizard)
    service.subscribe(ALICE, alice)
    run(service, BOB, ROOM, "plan", objref(CLOCK))
    run_at(service, clock, 1001)
    # Scheduled verbs run with the registrar as player, caller, and caller_perms.
    assert wizard.texts() == ["[#1, #1, #1]"] and alice.texts() == []


# -- shutdown and restart -------------------------------------------------------


def test_a_suspended_task_a_fork_and_a_schedule_carry_on_after_a_restart(start, db, clock, path):
    command(db, ALICE, NAP.replace("suspend(1)", "suspend(60)"), ALICE, ["nap"])
    add_verb(db, CLOCK, TICK)
    add_verb(db, CLOCK, PLAN)
    add_verb(db, CLOCK, "def later():\n    fork(30, this, 'tick')\n")
    first = start(db)
    first.submit(ALICE, "nap")
    run(first, ALICE, CLOCK, "plan", "tick", every=10)
    run(first, ALICE, CLOCK, "later")
    first.stop()

    with Store(path) as store:  # verify all state persisted
        assert sorted(row.get("fork", {}).get("verb", "nap") for row in store.all_tasks()) == ["nap", "tick"]
        assert [(s["verb"], s["next_run"]) for s in store.all_schedules()] == [("tick", 1010.0)]

    second = start()  # restart from persisted store
    inbox = Inbox()
    second.subscribe(ALICE, inbox)
    clock.now = 1100.0
    # Due work runs in order: fork (1030), nap (1060), and schedule (1010, once).
    assert [outcome for _task, outcome in run_due(second)] == [("done", None)] * 3
    assert inbox.take() == ["tick", "awake", "tick"]
    assert run_at(second, clock, 1105, 1110) == [("done", None)]


def test_stop_finishes_the_task_in_hand_and_returns_within_its_timeout(start, db, runtime, monkeypatch, path):
    command(db, ALICE, "def slow():\n    this.mark = 'slow ran'\n", ALICE, ["slow"])
    command(db, ALICE, "def after():\n    this.mark = 'after ran'\n", ALICE, ["after"])
    db.add_prop(ALICE, "mark", None, owner=ALICE)
    entered, release = threading.Event(), threading.Event()
    real_run = runtime.run

    def held_run(task, host):
        if task.frames and task.frames[0].verb == "slow":
            entered.set()
            release.wait(WAIT)
        return real_run(task, host)

    monkeypatch.setattr(runtime, "run", held_run)
    service = start(db)
    service.submit(ALICE, "slow")
    service.submit(ALICE, "after")
    assert entered.wait(WAIT)
    began = time.monotonic()
    service.stop(timeout=0.2)
    assert time.monotonic() - began < 2.0
    late = service.call(lambda server: None)
    release.set()
    service._thread.join(WAIT)
    assert not service._thread.is_alive()
    with pytest.raises(RuntimeError, match="stopped"):
        late.result(WAIT)
    with pytest.raises(RuntimeError, match="stopped"):
        service.call(lambda server: None).result(WAIT)
    with Store(path) as fresh:
        assert fresh.load().get_value(ALICE, "mark") == "slow ran"  # slow finished; post-stop task skipped


def test_quotas_reach_the_server(start, db):
    add_verb(db, CLOCK, "def ping():\n    pass\n")
    add_verb(db, CLOCK, "def two():\n    fork(1, this, 'ping')\n    fork(1, this, 'ping')\n")
    service = start(db, quotas=Quotas(max_tasks=1))
    kind, text = run(service, ALICE, CLOCK, "two")
    assert (kind, text.split("\n")[-1]) == (
        "error",
        "PermissionError: #3 already has 1 task waiting, the most allowed",
    )


# -- quota events emitted after quota-changing tasks -----------------------------------------------

BREED = """
def breed():
    for i in range(3):
        create(sys.thing, location=player).name = 'a kitten'
"""

WIND = """
def wind():
    schedule(this, 'tick', every=60)
"""


def quota_events(inbox: Inbox) -> list[dict]:
    """Drain ``inbox`` and return only its ``quota`` events."""
    with inbox._lock:
        events, inbox.events[:] = list(inbox.events), []
    return [e for e in events if e.get("type") == "quota"]


def test_a_task_that_changes_a_quota_sends_each_player_it_changed_one_quota_event_as_it_ends(start, core):
    db, alice, bob = core
    service = start(db)
    hers, his = Inbox(), Inbox()
    for who, inbox in ((alice, hers), (bob, his)):
        service.subscribe(who, inbox)
        service.connect(who, "tab")
    settle(service)
    quota_events(hers), quota_events(his)  # welcome does not change quotas

    def quota(who):
        return service.call(lambda server: server.quota(who)).result(WAIT)

    # @create emits a quota event matching GET /api/me.
    service.submit(alice, "@create a basket", "tab")
    settle(service)
    assert quota_events(hers) == [{"type": "quota", "quota": quota(alice)}]
    assert quota(alice)["objects"]["used"] == 1 and quota_events(his) == []
    # A verb creating three objects emits a single consolidated quota event at task end.
    basket = service.call(lambda server: server.db.next_id - 1).result(WAIT)

    def verbs(server) -> None:
        command(server.db, basket, BREED, alice, ["breed <this>"])
        command(server.db, basket, WIND, alice, ["wind <this>"])
        add_verb(server.db, basket, "def tick():\n    pass\n", owner=alice)

    service.call(verbs).result(WAIT)
    service.submit(alice, "breed basket", "tab")
    settle(service)
    [event] = quota_events(hers)
    assert event["quota"]["objects"]["used"] == 4
    # @recycle emits a quota event only after confirmation finishes the recycle.
    service.submit(alice, f"@recycle #{basket + 1}", "tab")
    settle(service)
    assert quota_events(hers) == []  # waiting for confirmation; no change yet
    service.submit(alice, "yes", "tab")
    settle(service)
    [event] = quota_events(hers)
    assert event["quota"]["objects"]["used"] == 3
    # Creating a schedule emits a quota event.
    service.submit(alice, "wind basket", "tab")
    settle(service)
    [event] = quota_events(hers)
    assert event["quota"]["schedules"]["used"] == 1
    # @chown emits quota events for both the previous and new owners.
    service.submit(CORE_WIZARD, f"@chown #{basket} to Bob")
    settle(service)
    [given], [gave] = quota_events(his), quota_events(hers)
    assert given["quota"]["objects"]["used"] == 1 and gave["quota"]["objects"]["used"] == 2
    # Offline players do not receive quota events (they fetch GET /api/me on connect).
    service.unsubscribe(bob, his)
    service.disconnect(bob, "tab")
    service.submit(CORE_WIZARD, f"@chown #{basket} to Alice")
    settle(service)
    assert len(quota_events(hers)) == 1 and quota_events(his) == []
