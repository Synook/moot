"""CLI benchmark runner (`python -m moot bench`).

Measures wall-clock latency of common operations (`verb_call`, `look`, `say`,
`take`/`drop`, and `Text` rendering) against an in-memory `DB()` so changes to
the runtime or core library can be compared reproducibly.
"""

from __future__ import annotations

import contextlib
import datetime
import importlib.metadata
import os
import platform
import statistics
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from moot.core import build_world, make_player
from moot.runtime import Outcome, Runtime, is_objref, make_check_pool, make_pool, objref
from moot.world import DB, Server

SYS = 0
HELLO = "hello"
SHOWN = "a glass bead"  # return value of custom get_display_name in look_<n>_get_name

PING = """
def bench_ping():
    return 1
"""

CALLS = """
def bench_calls(target, n):
    total = 0
    for i in range(n):
        total += target.bench_ping()
    return total
"""

DISPLAY_NAME = f"""
def get_display_name():
    return {SHOWN!r}
"""

ON_SAY = """
def on_say(event):
    name = this.name
    return name
"""

TOLD = "brass lamp"  # object name used by text_tell and tagged_tell

TEXT_TELL = """
def bench_text_tell():
    player.tell(make_text('You take {thing}.', thing=this))
"""

TAGGED_TELL = """
def bench_tagged_tell():
    player.tell({'__text__': ['You take ', this, '.']})
"""

Told = list[tuple[int, str]]  # (player_oid, line) pairs returned by Server.drain()


class BenchError(Exception):
    """Raised when a benchmark run produces unexpected results, invalidating its timing."""


@dataclass(frozen=True)
class Settings:
    repeats: int = 20
    call_repeats: int = 5
    warmup: int = 2
    calls: int = 1000
    look_sizes: tuple[int, ...] = (0, 20, 100)
    players: int = 10
    listeners: int = 10

    def __post_init__(self):
        if self.repeats < 1 or self.call_repeats < 1:
            raise ValueError("--repeats and --call-repeats must be 1 or more")
        if self.warmup < 0:
            raise ValueError("--warmup must be 0 or more")
        if self.calls < 1:
            raise ValueError("--calls must be 1 or more")
        if any(n < 0 for n in self.look_sizes) or len(set(self.look_sizes)) < len(self.look_sizes):
            raise ValueError("--look-sizes must be numbers of things, 0 or more, each once")
        if self.players < 1:
            raise ValueError("--players must be 1 or more: the one who says hello")
        if self.listeners < 0:
            raise ValueError("--listeners must be 0 or more")


def parse_sizes(text: str) -> tuple[int, ...]:
    """Parse a comma-separated list of room sizes (e.g. ``'0,20,100'``) for ``--look-sizes``."""
    return tuple(int(part) for part in text.split(",") if part.strip())


@dataclass
class Step:
    """Single benchmark case with its runner, result validator, and collected timings."""

    name: str
    run: Callable[[], Outcome]
    check: Callable[[Outcome, Told], None]
    per: int = 1  # divisor for per-operation timing (e.g. call count in verb_call)
    times: list[float] = field(default_factory=list)  # per-op seconds for each timed run
    frames: int = 0  # frames started during the most recent run


class World:
    """In-memory core world populated with benchmark rooms, objects, and players."""

    def __init__(self, runtime: Runtime):
        self.db = db = DB()
        build_world(db)
        self.runtime = runtime
        self.wizard = db.owner(SYS)
        self.thing = self.sys("thing")
        self.room = self.sys("room")
        self.online: set[int] = set()
        self._server: Server | None = None
        self._players = 0

    @property
    def server(self) -> Server:
        if self._server is None:
            raise BenchError("world server has not been started")
        return self._server

    def sys(self, key: str) -> int:
        value = self.db.get_value(SYS, key)
        if not is_objref(value):
            raise BenchError(f"sys.{key} is not an object, so the bench cannot build its world")
        return value["__obj__"]

    def make(self, parent: int, name: str, where: int | None = None) -> int:
        """Create a wizard-owned object named ``name`` under ``parent``, optionally placed in ``where``."""
        oid = self.db.create(parent, owner=self.wizard)
        self.db.set_value(oid, "name", name)
        if where is not None:
            self.put(oid, where)
        return oid

    def player(self, where: int) -> int:
        """Create a connected benchmark player standing in ``where``."""
        self._players += 1
        who = make_player(self.db, f"Bench {self._players}")
        self.put(who, where)
        self.online.add(who)
        return who

    def put(self, what: int, where: int) -> None:
        """Move ``what`` into ``where`` directly in the DB without firing move events."""
        db = self.db
        ref = objref(what)
        here = db.get_value(what, "location")
        if is_objref(here):
            old = here["__obj__"]
            db.set_value(old, "contents", [r for r in db.get_value(old, "contents") if r != ref])
        db.set_value(where, "contents", [*db.get_value(where, "contents"), ref])
        db.set_value(what, "location", objref(where))

    def where(self, oid: int) -> int | None:
        ref = self.db.get_value(oid, "location")
        return ref["__obj__"] if is_objref(ref) else None

    def verb(self, oid: int, name: str, source: str) -> None:
        self.db.add_verb(oid, name, source.lstrip("\n"), owner=self.wizard)

    def serve(self) -> Server:
        """Build and attach the ``Server`` with all benchmark players marked online."""
        server = Server(self.db, self.runtime)
        since = server.clock()
        server.online = lambda: self.online
        server.presence = lambda oid: (since, server.clock()) if oid in self.online else None
        server.persist()  # flush setup changes before timed runs begin
        self._server = server
        return server

    def typed(self, player: int, line: str) -> Callable[[], Outcome]:
        return lambda: self.server.run_command(player, line)

    def once(self, step: Step) -> float:
        """Warm sessions, run ``step`` once, validate its output, and return elapsed seconds."""
        runtime = self.runtime
        runtime.warm_up()  # match idle WorldService behavior before each command
        frames = runtime.stats["frames"]
        start = time.perf_counter()
        outcome = step.run()
        elapsed = time.perf_counter() - start
        step.frames = runtime.stats["frames"] - frames
        step.check(outcome, self.server.drain())
        return elapsed


# -- benchmark cases ---------------------------------------------------------------------


def _done(step: str, line: str, outcome: Outcome) -> None:
    if outcome.kind != "done":
        detail = str(outcome.detail).strip().splitlines()
        raise BenchError(f"{step}: {line!r} ended {outcome.kind}: {detail[-1] if detail else ''}")


def _heard(told: Told, who: int) -> str:
    return "\n".join(text for oid, text in told if oid == who)


def _verb_call(world: World, settings: Settings) -> Step:
    caller = world.make(world.thing, "bench caller")
    target = world.make(world.thing, "bench target")
    world.verb(target, "bench_ping", PING)
    world.verb(caller, "bench_calls", CALLS)
    n = settings.calls
    what = f"bench_calls({n})"

    def run() -> Outcome:
        return world.server.command(world.wizard, caller, "bench_calls", [objref(target), n])

    def check(outcome: Outcome, told: Told) -> None:
        _done("verb_call", what, outcome)
        if outcome.detail != n:
            raise BenchError(f"verb_call: {what} made {outcome.detail!r} calls, not {n}")

    return Step("verb_call", run, check, per=n)


def _look(world: World, n: int, hooked: bool) -> Step:
    name = f"look_{n}_get_name" if hooked else f"look_{n}"
    room = world.make(world.room, f"Bench room {name}")
    looker = world.player(room)
    things = [world.make(world.thing, f"pebble {i:03}", room) for i in range(1, n + 1)]
    if hooked:
        for thing in things:
            world.verb(thing, "get_display_name", DISPLAY_NAME)
    names = [world.db.name(thing) for thing in things]  # fixed-width names prevent substring collisions

    def check(outcome: Outcome, told: Told) -> None:
        _done(name, "look", outcome)
        seen = _heard(told, looker)
        if not seen:
            raise BenchError(f"{name}: look told the player nothing")
        if hooked:
            if SHOWN not in seen or any(called in seen for called in names):
                raise BenchError(
                    f"{name}: look did not name the things by their own get_display_name, {SHOWN!r}"
                )
        else:
            missing = [called for called in names if called not in seen]
            if missing:
                raise BenchError(f"{name}: look did not show {', '.join(missing[:3])}")

    return Step(name, world.typed(looker, "look"), check)


def _say(world: World, settings: Settings) -> tuple[Step, Callable[[], None]]:
    """Build the ``say`` step and a setup callback that attaches and verifies ``on_say`` listeners."""
    room = world.make(world.room, "Bench room say")
    everyone = [world.player(room) for _ in range(settings.players)]
    listeners = [world.make(world.thing, f"parrot {i:03}", room) for i in range(1, settings.listeners + 1)]
    line = f"say {HELLO}"

    def check(outcome: Outcome, told: Told) -> None:
        _done("say", line, outcome)
        deaf = [who for who in everyone if HELLO not in _heard(told, who)]
        if deaf:
            raise BenchError(f"say: {world.db.name(deaf[0])}, in the room, did not hear {line!r}")

    step = Step("say", world.typed(everyone[0], line), check)

    def listen() -> None:
        world.once(step)
        before = step.frames
        for thing in listeners:
            world.verb(thing, "on_say", ON_SAY)
        world.once(step)
        added = step.frames - before
        if added < len(listeners):
            raise BenchError(
                f"say: the {len(listeners)} listeners' on_say added {added} frames to a say, not one each, "
                "so the say did not reach them"
            )

    return step, listen


def _take_and_drop(world: World) -> list[Step]:
    room = world.make(world.room, "Bench room take")
    taker = world.player(room)
    widget = world.make(world.thing, "widget", room)

    def step(name: str, to: int) -> Step:
        line = f"{name} widget"

        def check(outcome: Outcome, told: Told) -> None:
            _done(name, line, outcome)
            if world.where(widget) != to:
                raise BenchError(f"{name}: after {line!r} the widget is in #{world.where(widget)}, not #{to}")

        return Step(name, world.typed(taker, line), check)

    return [step("take", taker), step("drop", room)]


def _text_tell(world: World) -> list[Step]:
    """Build ``text_tell`` (``make_text()``) and ``tagged_tell`` (raw ``__text__`` dict) steps."""
    room = world.make(world.room, "Bench room text")
    teller = world.player(room)
    lamp = world.make(world.thing, TOLD, room)
    world.verb(lamp, "bench_text_tell", TEXT_TELL)
    world.verb(lamp, "bench_tagged_tell", TAGGED_TELL)
    line = f"You take {TOLD}."

    def step(name: str, verb: str) -> Step:
        def run() -> Outcome:
            return world.server.command(teller, lamp, verb)

        def check(outcome: Outcome, told: Told) -> None:
            _done(name, verb, outcome)
            heard = _heard(told, teller)
            if heard != line:
                raise BenchError(f"{name}: {verb} told the player {heard!r}, not {line!r}")

        return Step(name, run, check)

    return [step("text_tell", "bench_text_tell"), step("tagged_tell", "bench_tagged_tell")]


def _time(world: World, steps: list[Step], warmup: int, repeats: int) -> None:
    """Run ``steps`` for ``warmup`` untimed iterations followed by ``repeats`` timed iterations."""
    for i in range(warmup + repeats):
        for step in steps:
            elapsed = world.once(step)
            if i >= warmup:
                step.times.append(elapsed / step.per)


# -- runner and reporting ----------------------------------------------------------------


@contextlib.contextmanager
def _pools(pool: Any, check_pool: Any) -> Iterator[tuple[Any, Any]]:
    with contextlib.ExitStack() as stack:
        if pool is None:
            pool = stack.enter_context(make_pool())
        if check_pool is None:
            check_pool = stack.enter_context(make_check_pool())
        yield pool, check_pool


def run(settings: Settings | None = None, *, pool: Any = None, check_pool: Any = None) -> dict:
    """Build a fresh benchmark world, run all measurements, and return the results dict.

    Uses ``pool`` and ``check_pool`` when provided, or creates temporary pools like ``serve``.
    """
    settings = settings or Settings()
    with _pools(pool, check_pool) as (pool, check_pool):
        runtime = Runtime(pool, check_pool=check_pool)
        try:
            world = World(runtime)
            calls = _verb_call(world, settings)
            # Skip the hooked variant for empty rooms since there are no objects to hook.
            looks = [
                _look(world, n, hooked)
                for n in settings.look_sizes
                for hooked in (False, True)
                if n or not hooked
            ]
            say, listen = _say(world, settings)
            take_drop = _take_and_drop(world)
            texts = _text_tell(world)
            world.serve()
            listen()
            _time(world, [calls], settings.warmup, settings.call_repeats)
            for step in [*looks, say]:
                _time(world, [step], settings.warmup, settings.repeats)
            _time(world, take_drop, settings.warmup, settings.repeats)
            _time(world, texts, settings.warmup, settings.repeats)
        finally:
            runtime.close()  # return warm sessions to the pool before exiting
    return {
        **environment(),
        "core_version": world.db.meta.get("core_version"),
        "settings": {**asdict(settings), "look_sizes": list(settings.look_sizes)},
        "results": {
            step.name: {
                "median_ms": statistics.median(step.times) * 1000,
                "min_ms": min(step.times) * 1000,
                "runs": len(step.times),
                "frames": step.frames,
            }
            for step in [calls, *looks, say, *take_drop, *texts]
        },
    }


def environment() -> dict:
    """Collect benchmark environment metadata (git commit, Python/Monty versions, CPUs, UTC time)."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=10,
        )
        commit = done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        commit = ""
    return {
        "commit": commit or "unknown",
        "python": platform.python_version(),
        "monty": importlib.metadata.version("pydantic-monty"),
        "cpus": os.cpu_count(),
        "date": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
    }


def report(results: dict) -> list[str]:
    """Format benchmark results as human-readable report lines."""
    s = results["settings"]
    core = results["core_version"]  # {"line": ..., "version": ...} on line 1, or a bare int on legacy
    version = core.get("version") if isinstance(core, dict) else core
    lines = [
        f"Moot bench at {results['commit'][:12]}, core {version}, "
        f"Python {results['python']}, Monty {results['monty']}, {results['cpus']} CPUs, {results['date']}.",
        f"Each is the median and the least of {s['repeats']} runs ({s['call_repeats']} of verb_call), "
        f"after {s['warmup']} to warm up.",
    ]
    width = max(len(name) for name in results["results"])
    for name, r in results["results"].items():
        what = f"per call, of {s['calls']} in a run" if name == "verb_call" else f"{r['frames']} frames"
        lines.append(f"{name:<{width}}  {r['median_ms']:9.3f} ms median  {r['min_ms']:9.3f} ms min  {what}")
    return lines
