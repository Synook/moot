"""Core world installation and player creation (`build_world`, `make_player`, `install`).

Installs `core_package()` and default bundled packages into an empty `DB`,
wires initial `sys` references and starting room, and validates new player names.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import string
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any

from moot.core import places, player, root, sets, system, things
from moot.core.prototype import Package, Prototype, Verb, declared
from moot.runtime import is_objref, objref
from moot.world import editing, packages, permissions
from moot.world.commands import FEATURE, FEATURES, MAX_FEATURES, all_command_sets
from moot.world.db import CORE, DB
from moot.world.names import clash as name_clash

SYS, ROOT, WIZARD = 0, 1, 2
CORE_LINE = 1  # current core version line (restarted at 1; see moot.core.upgrade)
CORE_VERSION = 32  # version on CORE_LINE, incremented on each release that changes the core

# DB metadata keys for custom new-player prototype and default starting features.
NEW_PLAYER_PROTOTYPE = "new_player_prototype"
NEW_PLAYER_FEATURES = "new_player_features"

log = logging.getLogger(__name__)

# Creation order: every prototype appears after its parent.
PROTOTYPES: tuple[Prototype, ...] = (things.THING, places.ROOM, places.EXIT, player.PLAYER)

# Core object kinds registered in sys.kinds for @create (bundled packages add their own).
KINDS = ("thing",)

# Core prototypes open for anyone to subclass (all bundled package prototypes are fertile).
FERTILE = (*KINDS, "room", "exit")

PACKAGES = "packages"  # DB metadata key recording installed bundled packages

OPPOSITES = {
    "north": "south",
    "south": "north",
    "east": "west",
    "west": "east",
    "northeast": "southwest",
    "southwest": "northeast",
    "northwest": "southeast",
    "southeast": "northwest",
    "up": "down",
    "down": "up",
    "in": "out",
    "out": "in",
}

ABBREVIATIONS = {
    "north": ["n"],
    "south": ["s"],
    "east": ["e"],
    "west": ["w"],
    "northeast": ["ne"],
    "southwest": ["sw"],
    "northwest": ["nw"],
    "southeast": ["se"],
    "up": ["u"],
    "down": ["d"],
}

START_ROOM = ("The First Room", "A bare room. Anyone can @dig an exit from it.")
NOWHERE = ("Nowhere", "There is nothing here.")

# Core objects excluded from the core lock because worlds routinely modify them
# (e.g. digging exits from the start room or customizing descriptions).
UNLOCKED = ("start_room", "nowhere")

# Default permissions inherited from root.description for prototype properties.
_RC = declared(root.PROPS["description"])[1]


def _prop(name: str, value: Any, perms: str) -> dict:
    return {"name": name, "value": value, "perms": perms}


def _defined(props: Mapping[str, Any]) -> list[dict]:
    """Convert a module or prototype ``PROPS`` mapping into package property records."""
    return [_prop(name, *declared(value)) for name, value in props.items()]


def _entry(
    key: str,
    name: str,
    parent: str | None,
    props: list[dict],
    verbs: Iterable[Verb] = (),
    *,
    fertile: bool = False,
    gallery: bool = False,
) -> dict:
    entry: dict[str, Any] = {
        "ref": None,  # assigned sequentially once all entries are assembled
        "sys": key,
        "name": name,
        "parent": None if parent is None else {"sys": parent},
        "fertile": fertile,
    }
    if gallery:
        entry["gallery"] = True
    entry["props"] = props
    entry["verbs"] = [
        {"name": v.name, "code": v.code, "perms": v.perms, "commands": list(v.commands)} for v in verbs
    ]
    return entry


def _prototype(proto: Prototype, fertile: bool) -> dict:
    """Build a package entry dict for a core or bundled ``Prototype``."""
    props = [_prop("description", proto.description, _RC)]
    if proto.declarations:
        props.append(_prop("declarations", proto.declarations, _RC))
    return _entry(
        proto.key,
        proto.name,
        proto.parent or "root",
        props + _defined(proto.props),
        proto.verbs,
        fertile=fertile,
        gallery=proto.gallery,
    )


def core_package() -> dict:
    """Return a fresh deep-copied package dict describing the core library."""
    kinds = {kind: {packages.OBJ: {"sys": kind}} for kind in KINDS}
    sys_props = _defined(system.PROPS) + [
        _prop("kinds", kinds, "r"),
        _prop("opposites", OPPOSITES, "r"),
        _prop("abbreviations", ABBREVIATIONS, "r"),
    ]
    objects = [
        _entry("sys", system.PROPS["name"], None, sys_props, system.VERBS),
        _entry("root", declared(root.PROPS["name"])[0], None, _defined(root.PROPS), root.VERBS),
    ]
    objects += [_prototype(proto, proto.key in FERTILE) for proto in PROTOTYPES]
    start = [_prop("description", START_ROOM[1], _RC), _prop("buildable", True, "r")]
    objects.append(_entry("start_room", START_ROOM[0], "room", start))
    objects.append(_entry("nowhere", NOWHERE[0], "room", [_prop("description", NOWHERE[1], _RC)]))
    objects += [_prototype(each, False) for each in sets.SETS]  # non-fertile root children, core-locked
    for n, entry in enumerate(objects, 1):
        entry["ref"] = f"p:{n}"
    return copy.deepcopy(  # isolate callers from module-level defaults like OPPOSITES
        {
            "moot_package": packages.FORMAT,
            "name": "core",
            "description": "The objects and verbs a fresh world starts with: see moot.core.",
            "core_version": {"line": CORE_LINE, "version": CORE_VERSION},
            "objects": objects,
        }
    )


def bundled_package(package: Package) -> dict:
    """Build a fresh package dict for a bundled ``Package`` (fertile prototypes, version, and kinds)."""
    objects = [_prototype(proto, True) for proto in package.prototypes]
    for n, entry in enumerate(objects, 1):
        entry["ref"] = f"p:{n}"
    return copy.deepcopy(
        {
            "moot_package": packages.FORMAT,
            "name": package.key,
            "description": package.description,
            "version": package.version,
            "kinds": {kind: {packages.OBJ: {"sys": kind}} for kind in package.kinds},
            "objects": objects,
        }
    )


def _bundled() -> tuple[Package, ...]:
    """Return ``moot.bundled.BUNDLED`` in installation order."""
    from moot.bundled import BUNDLED  # lazy import avoids circular dependency with core prototypes

    return BUNDLED


def build_world(db: DB, core: dict | None = None, bundled: Sequence[Package] | None = None) -> None:
    """Install the core library and bundled packages into an empty ``db``.

    Creates ``sys`` (``#0``), ``root`` (``#1``), ``wizard`` (``#2``), core prototypes,
    starting rooms, and bundled packages, then records ``core_version`` in ``db.meta``.
    """
    if db.objects or db.next_id:
        raise ValueError("build_world needs an empty DB")
    core = core_package() if core is None else core
    with db.writing_core():
        sys = db.create(None, owner=None)  # registry object (no parent or children)
        top = db.create(None, owner=None)  # root ancestor of all other objects
        wizard = db.create(top, owner=None, wizard=True)  # self-owned initial wizard
        assert (sys, top, wizard) == (SYS, ROOT, WIZARD)
        db.set_owner(sys, wizard)
        db.set_owner(top, wizard)
        install(db, core, as_core=True)  # installs and locks core objects
        # Place the initial wizard in Nowhere with start_room as home.
        db.set_parent(wizard, _sys_ref(db, "player"))
        db.set_value(wizard, "name", "Wizard")
        db.set_value(wizard, "home", objref(_sys_ref(db, "start_room")))
        _put(db, wizard, _sys_ref(db, "nowhere"))
        for package in _bundled() if bundled is None else bundled:
            install_package(db, bundled_package(package))  # bundled objects stay unlocked
        db.set_meta("core_version", core["core_version"])


class PlayerNameError(ValueError):
    """Raised when a proposed player name violates naming rules."""


class PlayerNameTaken(PlayerNameError):
    """Raised when a proposed player name conflicts with an existing player."""


_NAME_CHARS = frozenset(string.ascii_letters + string.digits + " " + player.NAME_MARKS)


def name_problem(name: str) -> str | None:
    """Return an error message if a stripped player ``name`` breaks format rules, else ``None``.

    Enforces the same rules as ``player:set_name`` (excluding uniqueness): 2-24 ASCII
    letters, digits, single spaces, or ``- ' . _``, starting with a letter, and not a
    reserved word. ASCII-only prevents homoglyph lookalike names.
    """
    if not (player.NAME_MIN <= len(name) <= player.NAME_MAX) or not set(name) <= _NAME_CHARS:
        return player.NAME_RULES
    if name[0] not in string.ascii_letters or "  " in name:
        return player.NAME_RULES
    if name.lower() in player.RESERVED_NAMES:
        return f"No player can be called {name}. It means something else."
    return None


def player_named(db: DB, name: str) -> int | None:
    """Find a player object ID matching ``name`` case-insensitively, or return ``None``."""
    key = name.strip().lower()
    return next((oid for oid in editing.players(db) if db.name(oid).lower() == key), None)


def check_player_name(db: DB, name: str) -> str:
    """Validate and return stripped ``name`` for a new player.

    Raises ``PlayerNameError`` for invalid syntax or ``PlayerNameTaken`` if it clashes
    with an existing player (see ``moot.world.names``).
    """
    if not isinstance(name, str):
        raise PlayerNameError("A name is text.")
    name = name.strip()
    problem = name_problem(name)
    if problem is not None:
        raise PlayerNameError(problem)
    refused = name_clash(db, None, name)
    if refused is not None:
        raise PlayerNameTaken(refused.message)
    return name


def make_player(db: DB, name: str) -> int:
    """Create a self-owned player named ``name`` in ``sys.start_room`` with no home.

    Validates ``name`` via ``check_player_name()``. Initializes default quotas and
    ``default_grants`` (see ``moot.world.permissions``). Uses the world's configured
    ``new_player_prototype`` (falling back to ``sys.player``) and attaches any still-valid
    ``new_player_features``, logging a warning if a configured object is skipped.
    """
    name = check_player_name(db, name)
    proto, start = _new_player_parent(db), _sys_ref(db, "start_room")
    who = db.create(proto, owner=None)
    for prop, value in PLAYER_RECORDS.items():
        db.add_prop(who, prop, name if prop == "name" else value, owner=WIZARD, perms="r")
    db.add_prop(who, permissions.GRANTS, permissions.default_grants(db), owner=WIZARD, perms="r")
    features = _new_player_features(db)
    if features:  # append configured starting features after any inherited from the prototype
        had = db.get_value(who, FEATURES)
        held = [f for f in had if is_objref(f)] if isinstance(had, list) else []
        db.set_value(who, FEATURES, held + [objref(f) for f in features if objref(f) not in held])
    _put(db, who, start)
    return who


def _new_player_parent(db: DB) -> int:
    """Return the configured ``new_player_prototype`` if still valid, else ``sys.player``."""
    generic = _sys_ref(db, "player")
    chosen = new_player_prototype(db)
    if chosen is None:
        return generic
    problem = prototype_problem(db, chosen)
    if problem is not None:
        log.warning("A new player is made from the generic player, not #%d: %s", chosen, problem)
        return generic
    return chosen


def _new_player_features(db: DB) -> list[int]:
    """Return still-valid object IDs from ``new_player_features``, logging any skipped."""
    kept = []
    for oid in new_player_features(db):
        problem = feature_problem(db, oid)
        if problem is None:
            kept.append(oid)
        else:
            log.warning("A new player starts without #%d as a feature: %s", oid, problem)
    return kept


# -- new-player defaults (prototype and starting features) ------------------------------


def new_player_prototype(db: DB) -> int | None:
    """Return the stored ``new_player_prototype`` ID, or ``None`` for the generic player.

    Returns the raw stored value; call ``prototype_problem()`` to verify it is still valid.
    """
    stored = db.meta.get(NEW_PLAYER_PROTOTYPE)
    return stored if isinstance(stored, int) and not isinstance(stored, bool) else None


def new_player_features(db: DB) -> list[int]:
    """Return the stored ``new_player_features`` IDs (empty if unset).

    Returns raw stored IDs; call ``feature_problem()`` to verify each is still valid.
    """
    stored = db.meta.get(NEW_PLAYER_FEATURES)
    if not isinstance(stored, list):
        return []
    return [oid for oid in stored if isinstance(oid, int) and not isinstance(oid, bool)]


def check_new_player_prototype(db: DB, value: Any) -> int | None:
    """Validate a ``new_player_prototype`` setting, normalizing ``sys.player`` to ``None``.

    Raises ``ValueError`` with a user-facing explanation if invalid.
    """
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(
            "New players are made from an object. Give its number, or null for the generic player."
        )
    if not db.valid(value):
        raise ValueError(f"There is no #{value}.")
    if value == _sys_ref(db, "player"):
        return None
    problem = prototype_problem(db, value)
    if problem is not None:
        raise ValueError(problem)
    return value


def check_new_player_features(db: DB, value: Any) -> list[int]:
    """Validate and deduplicate a list of ``new_player_features`` object IDs.

    Raises ``ValueError`` with a user-facing explanation if any entry is invalid or the
    list exceeds ``MAX_FEATURES``.
    """
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise ValueError("New players' features are a list of objects' numbers.")
    features = list(dict.fromkeys(value))
    if len(features) > MAX_FEATURES:
        raise ValueError(f"A player has {MAX_FEATURES} features at most.")
    for oid in features:
        if not db.valid(oid):
            raise ValueError(f"There is no #{oid}.")
        problem = feature_problem(db, oid)
        if problem is not None:
            raise ValueError(problem)
    return features


def prototype_problem(db: DB, oid: int) -> str | None:
    """Return an error string if ``oid`` cannot serve as ``new_player_prototype``, else ``None``."""
    if not db.valid(oid):
        return f"There is no #{oid}."
    generic = _sys_ref(db, "player")
    if oid == generic:
        return None
    label = _label(db, oid)
    if generic not in db.ancestors(oid):
        return f"{_title(label)} isn't made from the generic player. Choose a prototype that is."
    if oid in editing.players(db):
        return f"{_title(label)} is a player. Choose a prototype made from the generic player."
    if not db.is_fertile(oid):
        return f"{_title(label)} isn't fertile. Make it fertile first."
    return _not_wizards(db, oid)


def feature_problem(db: DB, oid: int) -> str | None:
    """Return an error string if ``oid`` cannot serve as a starting player feature, else ``None``."""
    if not db.valid(oid):
        return f"There is no #{oid}."
    label = _label(db, oid)
    generic = _sys_ref(db, "player")
    if generic in db.ancestors(oid) or editing.is_room(db, oid):
        return f"{_title(label)} can't be a feature. A feature is a thing."
    if any(oid == found for found, _grant in all_command_sets(db)):
        return f"{_title(label)} is a command set. A grant gives it, so it can't be a feature."
    if not db.is_fertile(oid) and db.get_value(oid, FEATURE) is not True:
        return f"New players can't use {label}. It isn't fertile, and its owner hasn't made it a feature."
    return _not_wizards(db, oid)


def _not_wizards(db: DB, oid: int) -> str | None:
    """Verify that ``oid``, its ancestors, and all their verbs and properties are wizard-owned.

    Returns an error string for the first non-wizard owner found, or ``None`` if valid.
    """
    label = _label(db, oid)
    for a in db.ancestors(oid):
        o = db.objects[a]
        made = label if a == oid else f"{label} is made from {_label(db, a)}, which"
        if not db.is_wizard(o["owner"]):
            return (
                f"{_title(made)} is {db.name(o['owner'])}'s. A wizard must own it and what it is made from."
            )
        for kind in ("verbs", "props"):
            for name, record in o[kind].items():
                if not db.is_wizard(record["owner"]):
                    what = "verb" if kind == "verbs" else "property"
                    on = label if a == oid else f"{_label(db, a)}, which {label} is made from"
                    return f"{db.name(record['owner'])} owns the {what} {name} on {on}. A wizard must own it."
    return None


def _label(db: DB, oid: int) -> str:
    """Format an object for error messages as ``<name> #<oid>``."""
    return f"{db.name(oid)} #{oid}"


def _title(text: str) -> str:
    return text[:1].upper() + text[1:]


# Wizard-owned player properties created on every new player regardless of prototype perms.
# name and home are changed via set_name/set_home; quota_objects and quota_schedules
# (None = world default) and grants are restricted to wizard verbs.
PLAYER_RECORDS = {"name": None, "home": None, "quota_objects": None, "quota_schedules": None}


# -- core and package installation ------------------------------------------------------


def fingerprint(verb: Mapping[str, Any]) -> str:
    """Return a 16-hex-char SHA-256 digest of a verb's code, perms, and command patterns.

    Distinguishes inherited commands (``None``) from an explicit command list.
    """
    commands = verb.get("commands", [])
    data = [verb["code"], verb["perms"], None if commands is None else list(commands)]
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def install(
    db: DB, core: dict, *, known: Mapping[str, Collection[str]] | None = None, as_core: bool = False
) -> list[dict]:
    """Install or update objects, properties, and verbs from ``core`` in ``db``.

    ``known`` maps ``"<sys_name>:<verb>"`` to previously shipped verb fingerprints; a
    verb matching a known fingerprint is updated automatically, while user-modified verbs
    are kept unchanged.

    Returns a list of step dicts ``{"change", "what", "object", "name", ...}`` where
    ``change`` is ``"added"``, ``"updated"``, or ``"kept"``, and ``what`` is
    ``"object"``, ``"property"``, ``"key"`` (dict property key), ``"verb"``, or
    ``"perms"``. Newly created objects emit only a single ``"object"`` step.

    Writes through ``DB.writing_core()``. When ``as_core=True``, records all installed
    objects (except ``UNLOCKED``) in ``meta["core"]``, preserving an existing unlocked
    state or defaulting to locked.
    """
    with db.writing_core():
        steps = _install(db, core, known)
        if as_core:
            _record_core(db, core)
    return steps


def _record_core(db: DB, core: dict) -> None:
    """Record installed core objects (excluding ``UNLOCKED``) in ``meta["core"]`` for locking."""
    objects = sorted(
        oid for e in core["objects"] if e["sys"] not in UNLOCKED and (oid := _find(db, e["sys"])) is not None
    )
    had = db.meta.get(CORE)
    locked = had["locked"] if isinstance(had, dict) else True
    record = {"objects": objects, "locked": locked}
    if had != record:
        db.set_meta(CORE, record)


def _install(db: DB, core: dict, known: Mapping[str, Collection[str]] | None) -> list[dict]:
    entries = core["objects"]
    found: dict[str, int | None] = {e["sys"]: _find(db, e["sys"]) for e in entries}
    steps: list[dict] = []

    def lookup(target: Any) -> int:
        key = target["sys"] if isinstance(target, dict) and set(target) == {"sys"} else None
        oid = found[key] if key in found else _find(db, key) if isinstance(key, str) else None
        if oid is None:
            raise ValueError(
                f"the {core['name']} package refers to {target!r}, which is neither of its objects nor in sys"
            )
        return oid

    made = set()
    resolved: dict[str, int] = {}
    for e in entries:
        key = e["sys"]
        oid = found[key]
        if oid is None:
            parent = None if e["parent"] is None else lookup(e["parent"])
            found[key] = oid = db.create(parent, owner=WIZARD, fertile=e["fertile"])
            made.add(oid)
            steps.append(_step("added", "object", oid, key))
        resolved[key] = oid
    for e in entries:
        oid = resolved[e["sys"]]
        done = _install_props(db, oid, e, lookup) + _install_verbs(db, oid, e, known or {})
        if oid not in made:  # new objects report only their creation step, not individual props/verbs
            steps += done
    for e in entries:
        key = e["sys"]
        oid = resolved[key]
        if key != "sys" and key not in db.objects[SYS]["props"]:
            db.add_prop(SYS, key, objref(oid), owner=WIZARD)
            steps.append(_step("added", "property", SYS, key))
    return steps


def install_package(
    db: DB,
    package: dict,
    *,
    known: Mapping[str, Collection[str]] | None = None,
    retired: Mapping[str, Collection[str]] | None = None,
) -> list[dict]:
    """Install or upgrade a bundled package dict in ``db`` and return installation steps.

    Runs ``install()``, retires obsolete verbs and properties via ``retire()``, adds any
    missing entries to ``sys.kinds``, and records the package version and object IDs in
    ``meta["packages"]``. Writes through ``DB.writing_core()`` to update ``sys``, but
    package objects themselves are not added to the core lock.
    """
    with db.writing_core():
        steps = install(db, package, known=known)
        steps += retire(db, retired or {}, known=known)
        kinds = db.get_value(SYS, "kinds")
        if isinstance(kinds, dict) and not is_objref(kinds):  # leave user-customized non-dict kinds alone
            missing = {kind: ref for kind, ref in package["kinds"].items() if kind not in kinds}
            if missing:
                added = packages.resolve(missing, lambda target: _sys_ref(db, target["sys"]))
                db.set_value(SYS, "kinds", {**kinds, **added})
                steps += [_step("added", "key", SYS, "kinds", key=kind) for kind in missing]
    record = {"version": package["version"], "objects": [_sys_ref(db, e["sys"]) for e in package["objects"]]}
    recorded = db.meta.get(PACKAGES)
    recorded = dict(recorded) if isinstance(recorded, dict) else {}
    if recorded.get(package["name"]) != record:
        recorded[package["name"]] = record
        db.set_meta(PACKAGES, recorded)
    return steps


def retire(
    db: DB, retired: Mapping[str, Collection[str]], *, known: Mapping[str, Collection[str]] | None = None
) -> list[dict]:
    """Remove obsolete verbs and properties listed in ``retired`` and return change steps.

    ``retired`` maps each object's ``sys`` name to retired verb or property names; missing
    objects are skipped. Verbs are removed only if their fingerprint matches ``known``
    (modified verbs are reported as ``"kept"``). Defined properties are removed along with
    overrides on descendants and any matching key in ``declarations``.
    """
    known = known or {}
    steps: list[dict] = []
    for key, names in retired.items():
        oid = _find(db, key)
        if oid is None:
            continue
        own = db.objects[oid]
        for name in names:
            if name in own["verbs"]:
                if fingerprint(own["verbs"][name]) in known.get(f"{key}:{name}", ()):
                    db.remove_verb(oid, name)
                    steps.append(_step("removed", "verb", oid, name))
                else:
                    steps.append(_step("kept", "verb", oid, name))
            if name in own["props"] and not db.inherits(oid, name):
                values = [d for d in db.descendants(oid) if name in db.objects[d]["props"]]
                for d in values:
                    db.remove_prop(d, name)
                db.remove_prop(oid, name)
                steps.append(_step("removed", "property", oid, name, values=values))
            declared = own["props"].get(editing.DECLARATIONS)
            if declared is not None and isinstance(declared["value"], dict) and name in declared["value"]:
                db.set_value(
                    oid, editing.DECLARATIONS, {k: v for k, v in declared["value"].items() if k != name}
                )
                steps.append(_step("removed", "key", oid, editing.DECLARATIONS, key=name))
    return steps


def _step(change: str, what: str, oid: int, name: str, **more: Any) -> dict:
    return {"change": change, "what": what, "object": oid, "name": name, **more}


def _find(db: DB, key: str) -> int | None:
    """Look up the object ID for core ``key`` via ``sys``, returning ``None`` if absent."""
    if key == "sys":
        if not db.valid(SYS):
            raise ValueError("there is no sys, #0, so this is no world the core can be installed in")
        return SYS
    record = db.objects[SYS]["props"].get(key)
    if record is None:
        if key != "root":
            return None
        if not db.valid(ROOT) or db.obj(ROOT)["parent"] is not None:
            raise ValueError("sys.root is not set, and #1 is not the root, so the root cannot be found")
        return ROOT
    value = record["value"]
    if is_objref(value) and db.valid(value[packages.OBJ]):
        return value[packages.OBJ]
    raise ValueError(f"sys.{key} is not an object, so the core's {key} can be neither found nor made")


def _install_props(db: DB, oid: int, entry: dict, lookup: Callable[[Any], int]) -> list[dict]:
    steps = []
    for record in packages.entry_props(entry):
        name = record["name"]
        value = packages.resolve(record["value"], lookup)
        own = db.objects[oid]["props"].get(name)
        if own is None:
            if db.inherits(oid, name):
                db.set_value(oid, name, value)
            else:
                db.add_prop(oid, name, value, owner=WIZARD, perms=record["perms"])
            steps.append(_step("added", "property", oid, name))
            continue
        if own["perms"] != record["perms"] and not db.inherits(oid, name):
            steps.append(_step("kept", "perms", oid, name, perms=own["perms"], core=record["perms"]))
        have = own["value"]
        if not isinstance(have, dict) or not isinstance(value, dict) or is_objref(have) or is_objref(value):
            continue  # preserve non-dict property values since users may have customized them
        missing = [key for key in value if key not in have]
        if missing:  # merge missing keys in core order, preserving any world-added keys afterward
            merged = {key: have.get(key, value[key]) for key in value} | {
                key: v for key, v in have.items() if key not in value
            }
            db.set_value(oid, name, merged)
            steps += [_step("added", "key", oid, name, key=key) for key in missing]
    return steps


def _install_verbs(db: DB, oid: int, entry: dict, known: Mapping[str, Collection[str]]) -> list[dict]:
    steps = []
    for verb in entry["verbs"]:
        name = verb["name"]
        record = db.objects[oid]["verbs"].get(name)
        if record is None:
            commands = list(verb["commands"])
            db.add_verb(oid, name, verb["code"], owner=WIZARD, perms=verb["perms"], commands=commands)
            steps.append(_step("added", "verb", oid, name))
        elif fingerprint(record) == fingerprint(verb):
            continue
        elif fingerprint(record) in known.get(f"{entry['sys']}:{name}", ()):
            db.set_verb(oid, name, code=verb["code"], commands=list(verb["commands"]), perms=verb["perms"])
            steps.append(_step("updated", "verb", oid, name))
        else:
            steps.append(_step("kept", "verb", oid, name))
    return steps


def _sys_ref(db: DB, key: str) -> int:
    value = db.get_value(SYS, key) if db.valid(SYS) else None
    if not is_objref(value) or not db.valid(value["__obj__"]):
        raise ValueError(f"sys.{key} is not an object: build_world first")
    return value["__obj__"]


def _put(db: DB, what: int, where: int) -> None:
    """Place an unlocated object ``what`` into ``where`` without firing move events."""
    db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])
    db.set_value(what, "location", objref(where))
