"""Portable world-subtree export and import (`export`, `export_objects`, `import_package`).

Serializes an object subtree (prototypes, properties, verbs, internal references)
into JSON and imports it into another world with fresh object IDs while
excluding accounts and private messages.
"""

from __future__ import annotations

import json
import keyword
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from moot.runtime import is_objref, is_text, objref
from moot.world import editing, permissions
from moot.world.db import DB, ID_PROP
from moot.world.errors import InvalidValue, PermissionDenied, PropertyNotFound, QuotaExceeded, counted
from moot.world.server import objects_owned

FORMAT = 2  # package file format version ("moot_package")
SYS = 0
OBJ = "__obj__"
TEXT = "__text__"  # Text marker dict; embedded objrefs are rewritten like other values
PLACED = ("location", "contents")  # reconstructed on import; omitted from exported props
NAME, GALLERY = "name", "gallery"  # promoted to top-level entry fields when inherited
_REF = re.compile(r"p:[1-9][0-9]{0,8}")
_PACKAGE_KEYS = ("moot_package", "name", "description", "exported_at", "warnings", "objects")
_ENTRY_KEYS = ("ref", "name", "parent", "fertile", "gallery", "location", "props", "verbs")
_PROP_KEYS = ("name", "value", "perms")
_VERB_KEYS = ("name", "code", "perms", "commands")


def dumps(package: dict) -> str:
    """Serialize ``package`` as 2-space-indented UTF-8 JSON with a trailing newline."""
    return json.dumps(package, indent=2, ensure_ascii=False) + "\n"


def timestamp(when: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))


def sys_names(db: DB) -> dict[int, str]:
    """Map valid non-``sys`` object IDs to the first ``sys`` property name referencing each."""
    names: dict[int, str] = {}
    if not db.valid(SYS):
        return names
    for name, record in db.objects[SYS]["props"].items():
        value = record["value"]
        if is_objref(value) and db.valid(value[OBJ]) and value[OBJ] != SYS:
            names.setdefault(value[OBJ], name)
    return names


def sys_object(db: DB, name: str) -> int | None:
    """Return the valid object ID referenced by ``sys.<name>``, or ``None``."""
    record = db.objects[SYS]["props"].get(name) if db.valid(SYS) and isinstance(name, str) else None
    value = None if record is None else record["value"]
    return value[OBJ] if is_objref(value) and db.valid(value[OBJ]) else None


def entry_props(entry: dict) -> list[dict]:
    """Return all property records for a package entry, synthesizing ``name`` and ``gallery`` when omitted.

    Explicit entries in ``entry["props"]`` take precedence over the top-level shorthands.
    """
    props = list(entry.get("props", []))
    named = {p["name"] for p in props}
    if NAME not in named and isinstance(entry.get("name"), str):
        props.insert(0, {"name": NAME, "value": entry["name"], "perms": "rc"})
    if GALLERY not in named and entry.get("gallery") is True:
        props.append({"name": GALLERY, "value": True, "perms": "rc"})
    return props


def resolve(value: Any, lookup: Callable[[Any], int]) -> Any:
    """Replace every ``{"__obj__": target}`` ref inside ``value`` with ``{"__obj__": lookup(target)}``."""
    try:
        return _resolve(value, lookup)
    except RecursionError:
        raise InvalidValue("a value in the package is nested too deeply") from None


def _resolve(value: Any, lookup: Callable[[Any], int]) -> Any:
    if isinstance(value, list):
        return [_resolve(v, lookup) for v in value]
    if isinstance(value, dict):
        if is_objref(value):
            return objref(lookup(value[OBJ]))
        return {k: _resolve(v, lookup) for k, v in value.items()}
    return value


# -- export -------------------------------------------------------------------------------


def export(
    db: DB,
    root: int,
    *,
    include_descendants: bool = True,
    contents: bool = False,
    actor: int | None = None,
    clock: Callable[[], float] = time.time,
) -> dict:
    """Export ``root`` (and optionally its descendants and transitive contents) as a package dict.

    When ``actor`` is set, properties and verbs unreadable by ``actor`` are omitted with warnings.
    Callers are responsible for checking whether ``actor`` may export ``root``.
    """
    db.obj(root)
    warnings: list[str] = []
    oids = _collect(db, root, include_descendants, contents, warnings)
    exporter = _Exporter(db, {oid: f"p:{n}" for n, oid in enumerate(oids, 1)}, actor, warnings)
    objects = [exporter.entry(oid, oid == root) for oid in oids]
    description = exporter.readable(root, "description")
    return {
        "moot_package": FORMAT,
        "name": db.name(root),
        "description": description if isinstance(description, str) else "",
        "exported_at": timestamp(clock()),
        "warnings": warnings,
        "objects": objects,
    }


def export_objects(
    db: DB,
    oids: list[int],
    *,
    name: str,
    description: str = "",
    actor: int | None = None,
    clock: Callable[[], float] = time.time,
) -> dict:
    """Export the exact list ``oids`` as a package without traversing descendants or contents.

    The first ID becomes the package root (an empty list yields ``objects: []``, which cannot
    be imported). When ``actor`` is set, unreadable properties and verbs are omitted with warnings.
    """
    for oid in oids:
        db.obj(oid)
    warnings: list[str] = []
    exporter = _Exporter(db, {oid: f"p:{n}" for n, oid in enumerate(oids, 1)}, actor, warnings)
    objects = [exporter.entry(oid, n == 0) for n, oid in enumerate(oids)]
    return {
        "moot_package": FORMAT,
        "name": name,
        "description": description,
        "exported_at": timestamp(clock()),
        "warnings": warnings,
        "objects": objects,
    }


def _collect(db: DB, root: int, descendants: bool, contents: bool, warnings: list[str]) -> list[int]:
    """Collect package object IDs starting with ``root``, followed by others in ascending ID order."""
    chosen = {root}
    if descendants:
        chosen.update(db.descendants(root))
    if contents:
        players = sys_object(db, "player")
        queue, seen = sorted(chosen), set(chosen)
        while queue:
            for thing in _held(db, queue.pop(0)):
                if thing in seen:
                    continue
                seen.add(thing)
                if players is not None and players in db.ancestors(thing):
                    warnings.append(f"#{thing} ({db.name(thing)}) is a player, and is left out")
                    continue
                chosen.add(thing)
                queue.append(thing)
    return [root, *sorted(chosen - {root})]


def _held(db: DB, oid: int) -> list[int]:
    """Return deduplicated objects in ``oid.contents`` whose ``location`` points back to ``oid``."""
    held = db.get_value(oid, "contents")
    out = []
    for ref in held if isinstance(held, list) else []:
        thing = ref[OBJ] if is_objref(ref) and db.valid(ref[OBJ]) else None
        if thing is not None and db.get_value(thing, "location") == objref(oid) and thing not in out:
            out.append(thing)
    return out


class _Exporter:
    """Stateful serializer mapping exported objects to ``p:N`` refs and collecting warnings."""

    def __init__(self, db: DB, refs: dict[int, str], actor: int | None, warnings: list[str]):
        self.db, self.refs, self.actor, self.warnings = db, refs, actor, warnings
        self.known = sys_names(db)

    def label(self, oid: int) -> str:
        return f"{self.refs[oid]} ({self.db.name(oid)})" if oid in self.refs else f"#{oid}"

    def target(self, oid: int) -> str | dict | None:
        """Encode ``oid`` as an internal ``"p:N"`` ref, ``{"sys": name}``, or ``None`` if external."""
        if oid in self.refs:
            return self.refs[oid]
        if oid in self.known:
            return {"sys": self.known[oid]}
        return None

    def readable(self, oid: int, name: str) -> Any:
        """Read ``oid.name`` if ``self.actor`` is allowed to read it, otherwise return ``None``."""
        try:
            if self.actor is None:
                return self.db.get_value(oid, name)
            return permissions.read_property(self.db, self.actor, oid, name)
        except (PermissionDenied, PropertyNotFound):
            return None

    def can_read(self, oid: int, name: str, record: dict) -> bool:
        if self.actor is None:
            return True
        owner = self.db.effective_owner(oid, name, oid, record)
        return permissions.can_read(self.db, self.actor, record, owner)

    def value(self, value: Any, where: str) -> Any:
        """Rewrite object references inside ``value`` to package/sys refs, warning on external refs.

        External objects become ``None`` in regular values or fall back to their name inside ``Text``.
        """

        def out(v: Any) -> Any:
            if isinstance(v, list):
                return [out(item) for item in v]
            if isinstance(v, dict):
                if is_text(v) and isinstance(v[TEXT], list):
                    parts: list = []
                    for part in map(text_part, v[TEXT]):  # coalesce adjacent string parts in Text
                        if isinstance(part, str) and parts and isinstance(parts[-1], str):
                            parts[-1] += part
                        else:
                            parts.append(part)
                    return {TEXT: parts}
                if is_objref(v):
                    target = self.target(v[OBJ]) if isinstance(v[OBJ], int) else None
                    if target is None:
                        self.warnings.append(
                            f"{where} refers to {self._outside(v[OBJ])}, which is neither in the package "
                            "nor in sys: it is exported as null"
                        )
                        return None
                    return {OBJ: target}
                return {k: out(item) for k, item in v.items()}
            return v

        def text_part(part: Any) -> Any:
            ref = part.get("obj") if isinstance(part, dict) and not is_objref(part) else part
            oid = ref[OBJ] if is_objref(ref) else None
            if oid is None or (isinstance(oid, int) and self.target(oid) is not None):
                return out(part)
            self.warnings.append(
                f"{where} names {self._outside(oid)} in a Text, which is neither in the package nor in sys: "
                "it is exported as its name"
            )
            if isinstance(part, dict) and isinstance(part.get("words"), str):
                return part["words"]  # preserve link text for external object links
            name = self.db.name(oid) if isinstance(oid, int) and self.db.valid(oid) else f"#{oid}"
            return (
                name[:1].upper() + name[1:]
                if isinstance(part, dict) and part.get("capital") is True
                else name
            )

        try:
            return out(value)
        except RecursionError:
            raise InvalidValue(f"{where} is nested too deeply to export") from None

    def _outside(self, oid: Any) -> str:
        if isinstance(oid, int) and self.db.valid(oid):
            return f"#{oid} ({self.db.name(oid)})"
        return f"#{oid}, which is not an object"

    def parent(self, oid: int) -> str | dict | None:
        parent = self.db.objects[oid]["parent"]
        if parent is None:
            return None
        target = self.target(parent)
        if target is not None:
            return target
        for ancestor in self.db.ancestors(parent):
            target = self.target(ancestor)
            if target is not None:
                instead = target if isinstance(target, str) else f"sys.{target['sys']}"
                self.warnings.append(
                    f"{self.label(oid)} is made from #{parent} ({self.db.name(parent)}), which is neither "
                    f"in the package nor in sys: it is made from {instead}, its nearest ancestor that is"
                )
                return target
        self.warnings.append(
            f"{self.label(oid)} is made from #{parent} ({self.db.name(parent)}), and no ancestor of it is "
            "in the package or in sys: it is exported with no parent"
        )
        return None

    def entry(self, oid: int, is_root: bool) -> dict:
        db = self.db
        o = db.objects[oid]
        label = self.label(oid)
        entry: dict[str, Any] = {"ref": self.refs[oid], "name": None, "parent": self.parent(oid)}
        entry["fertile"] = bool(o.get("fertile"))
        props = []
        for name, record in o["props"].items():
            value_only = db.inherits(oid, name)
            if value_only and name in PLACED:
                continue
            if not self.can_read(oid, name, record):
                self.warnings.append(f"{label}.{name} is not readable by #{self.actor}, and is left out")
                continue
            value = self.value(record["value"], f"{label}.{name}")
            if name == NAME:
                entry["name"] = value
                if value_only:
                    continue
            if name == GALLERY and value_only:
                if value is True:
                    entry["gallery"] = True
                continue
            props.append({"name": name, "value": value, "perms": record["perms"]})
        where = None if is_root else _location(db, oid)
        if where is not None and where in self.refs:
            entry["location"] = self.refs[where]
        entry["props"] = props
        entry["verbs"] = []
        for name, record in o["verbs"].items():
            if self.actor is not None and not permissions.can_read_verb(db, self.actor, record):
                self.warnings.append(f"{label}.{name} is not readable by #{self.actor}, and is left out")
                continue
            commands = record.get("commands", [])
            entry["verbs"].append(
                {
                    "name": name,
                    "code": record["code"],
                    "perms": record["perms"],
                    "commands": None if commands is None else list(commands),
                }
            )
        return entry


def _location(db: DB, oid: int) -> int | None:
    where = db.get_value(oid, "location")
    return where[OBJ] if is_objref(where) and db.valid(where[OBJ]) else None


# -- import -------------------------------------------------------------------------------


def import_package(
    db: DB,
    package: Any,
    *,
    owner: int,
    where: int | None = None,
    actor: int | None = None,
    max_objects: int | None = None,
    providers: Mapping[str, str] | None = None,
) -> dict:
    """Validate and import ``package`` into ``db`` owned by ``owner``, placing its root in ``where``.

    Returns ``{"root", "mapping", "warnings"}``. ``providers`` maps ``sys`` names to bundled
    package names for clearer error messages when a dependency is missing.
    """
    actor = owner if actor is None else actor
    db.obj(owner)
    db.obj(actor)
    where = owner if where is None else where
    db.obj(where)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not make objects for #{owner}")
    if not editing.has_prop(db, where, "contents"):
        raise InvalidValue(f"#{where} cannot hold things, so nothing can be put in it")
    db.check_unlocked([where])  # verify destination container is unlocked before creating objects
    entries = check_package(package)
    importer = _Importer(db, entries, owner, actor, providers or {})
    importer.check()
    if max_objects is not None and not db.is_wizard(owner):
        used, count = objects_owned(db, owner), len(entries)
        if used + count > max_objects:
            raise QuotaExceeded(
                f"#{owner} owns {counted(used, 'object')}, and may own at most {max_objects}: "
                f"the package's {count} would take them over"
            )
    return importer.make(where)


def check_package(package: Any) -> list[dict]:
    """Return the validated entries of ``package``, or raise ``InvalidValue``."""
    if not isinstance(package, dict) or "moot_package" not in package:
        raise InvalidValue("a package is a JSON object with a 'moot_package' version")
    version = package["moot_package"]
    if version != FORMAT or isinstance(version, bool):
        raise InvalidValue(f"this is a package of version {version!r}, and this Moot reads version {FORMAT}")
    _keys(package, _PACKAGE_KEYS, "a package")
    entries = package.get("objects")
    if not isinstance(entries, list) or not entries:
        raise InvalidValue("a package's 'objects' are a list of one object or more")
    seen: set[str] = set()
    for entry in entries:
        _check_entry(entry, seen)
    return entries


def _keys(record: Any, allowed: tuple[str, ...], what: str) -> None:
    if not isinstance(record, dict):
        raise InvalidValue(f"{what} is a JSON object")
    extra = [k for k in record if k not in allowed]
    if extra:
        raise InvalidValue(
            f"{what} has {', '.join(map(repr, extra))}, which is not one of {', '.join(allowed)}"
        )


def _check_entry(entry: Any, seen: set[str]) -> None:
    _keys(entry, _ENTRY_KEYS, "an object of a package")
    ref = entry.get("ref")
    if not isinstance(ref, str) or not _REF.fullmatch(ref):
        raise InvalidValue(f"an object's 'ref' is 'p:' and a number, such as 'p:1', not {ref!r}")
    if ref in seen:
        raise InvalidValue(f"two objects of the package are {ref}")
    seen.add(ref)
    for key in ("parent", "props", "verbs", "fertile"):
        if key not in entry:
            raise InvalidValue(f"{ref} has no {key!r}")
    if not isinstance(entry["fertile"], bool) or not isinstance(entry.get("gallery", False), bool):
        raise InvalidValue(f"{ref}'s 'fertile' and 'gallery' are true or false")
    if entry.get("name") is not None and not isinstance(entry["name"], str):
        raise InvalidValue(f"{ref}'s 'name' is a str, or null")
    location = entry.get("location")
    if location is not None and (not isinstance(location, str) or not _REF.fullmatch(location)):
        raise InvalidValue(f"{ref}'s 'location' is another object of the package, as 'p:2', not {location!r}")
    for key, keys, what in (("props", _PROP_KEYS, "property"), ("verbs", _VERB_KEYS, "verb")):
        records = entry[key]
        if not isinstance(records, list):
            raise InvalidValue(f"{ref}'s {key!r} are a list")
        names = set()
        for record in records:
            _keys(record, keys, f"a {what} of {ref}")
            name = record.get("name")
            if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
                raise InvalidValue(f"a {what} of {ref} is named by a Python identifier, not {name!r}")
            if name in names:
                raise InvalidValue(f"{ref} has two {what} records called {name!r}")
            names.add(name)
            if key == "props":
                if name == ID_PROP:
                    raise InvalidValue(
                        f"{ref} has a property 'id', which is the object's number, not a property"
                    )
                if "value" not in record or not isinstance(record.get("perms"), str):
                    raise InvalidValue(f"{ref}.{name} has a 'value', and 'perms' that are a str")


class _Importer:
    """Two-phase package importer that validates a package plan before creating objects."""

    def __init__(self, db: DB, entries: list[dict], owner: int, actor: int, providers: Mapping[str, str]):
        self.db, self.entries, self.owner, self.actor = db, entries, owner, actor
        self.providers = providers
        self.by_ref = {e["ref"]: e for e in entries}
        self.root = entries[0]["ref"]
        self.parents: dict[str, int | str | None] = {}  # package ref ('p:N') or existing DB object ID
        self.order: list[str] = []  # package refs topologically sorted parents-before-children
        self.made: dict[str, int] = {}
        self.warnings: list[str] = []

    def sys(self, name: Any, what: str) -> int:
        if not isinstance(name, str):
            raise InvalidValue(f"{what} names sys by a str, not {name!r}")
        found = sys_object(self.db, name)
        provider = self.providers.get(name)
        if found is None and isinstance(provider, str):
            raise InvalidValue(
                f"{what} is sys.{name}, which this world lacks. It is in the {provider} package. "
                f"A wizard installs it with python -m moot upgrade --packages {provider}."
            )
        if found is None:
            raise InvalidValue(
                f"{what} is sys.{name}, which this world has not: its core may want upgrading "
                "(python -m moot upgrade)"
            )
        return found

    def target(self, target: Any, what: str) -> int:
        """Resolve a package or ``sys`` reference to a DB object ID (or ``0`` before creation)."""
        if isinstance(target, str) and target in self.by_ref:
            return self.made.get(target, 0)
        if isinstance(target, dict) and set(target) == {"sys"}:
            return self.sys(target["sys"], what)
        raise InvalidValue(
            f"{what} refers to {target!r}: a package refers to its own objects as 'p:N', "
            "and to others as {'sys': name}"
        )

    def check(self) -> None:
        """Validate parents, hierarchy cycles, name collisions, containment, values, and permissions."""
        db = self.db
        for e in self.entries:
            ref, parent = e["ref"], e["parent"]
            if parent is None and not db.is_wizard(self.actor):  # creating parentless objects requires wizard
                raise PermissionDenied(
                    f"#{self.actor} may not make {ref}, an object with no parent: only a wizard may"
                )
            if parent is None or (isinstance(parent, str) and parent in self.by_ref):
                self.parents[ref] = parent
                continue
            oid = self.target(parent, f"{ref}'s parent")
            if not permissions.can_create_child(db, self.actor, oid):
                raise PermissionDenied(
                    f"#{self.actor} may not create children of #{oid} ({db.name(oid)}), which {ref} "
                    "is made from, since it is not fertile"
                )
            self.parents[ref] = oid
        self.order = self._ordered()
        self._check_apart()
        for e in self.entries:
            location = e.get("location")
            if location is not None and location not in self.by_ref:
                raise InvalidValue(f"{e['ref']} is in {location}, which is not an object of the package")
        for e in self.entries:
            self._check_places(e["ref"])
            for record in entry_props(e):
                editing.check_value(self.value(record, e["ref"]))
            for record in e["verbs"]:
                if not isinstance(record.get("code"), str):
                    raise InvalidValue(f"{e['ref']}.{record['name']} has 'code' that is a str")
        if any(e["verbs"] for e in self.entries):
            permissions.check_programmer(db, self.actor)  # importing verbs requires the programmer grant

    def _ordered(self) -> list[str]:
        order: list[str] = []
        state: dict[str, str] = {}
        for ref in self.by_ref:
            path = []
            while ref is not None and isinstance(ref, str) and state.get(ref) != "done":
                if state.get(ref) == "on":
                    raise InvalidValue(f"{ref} would be its own ancestor")
                state[ref] = "on"
                path.append(ref)
                ref = self.parents[ref]
            for r in reversed(path):
                state[r] = "done"
                order.append(r)
        return order

    def _check_apart(self) -> None:
        """Raise ``InvalidValue`` if any imported object has a name used as both property and verb."""
        db = self.db
        for ref in self.order:
            props: dict[str, str] = {}  # member name -> nearest object label defining it
            verbs: dict[str, str] = {}
            at: str | int | None = ref
            while isinstance(at, str):
                e = self.by_ref[at]
                for record in entry_props(e):
                    props.setdefault(record["name"], at)
                for record in e["verbs"]:
                    verbs.setdefault(record["name"], at)
                at = self.parents[at]
            for a in db.ancestors(at):
                label = f"#{a} ({db.name(a)})"
                for name in db.objects[a]["props"]:
                    props.setdefault(name, label)
                for name in db.objects[a]["verbs"]:
                    verbs.setdefault(name, label)
            for name in sorted(props.keys() & verbs.keys()):
                prop, verb = props[name], verbs[name]
                if prop in self.by_ref or verb in self.by_ref:  # only reject package-introduced collisions
                    raise InvalidValue(
                        f"{ref} would have {name} as a property, of {prop}, and as a verb, of {verb}: "
                        f"{editing.NOT_BOTH}"
                    )

    def _check_places(self, ref: str) -> None:
        seen = set()
        while ref != self.root:
            location = self.by_ref[ref].get("location")
            if location is None:
                return
            if ref in seen:
                raise InvalidValue(f"{ref} would be inside itself")
            seen.add(ref)
            ref = location

    def value(self, record: dict, ref: str) -> Any:
        return resolve(record["value"], lambda target: self.target(target, f"{ref}.{record['name']}"))

    def make(self, where: int) -> dict:
        db = self.db
        try:
            for ref in self.order:
                parent = self.parents[ref]
                parent = self.made[parent] if isinstance(parent, str) else parent
                self.made[ref] = db.create(parent, owner=self.owner, fertile=self.by_ref[ref]["fertile"])
            for ref in self.order:
                self._fill(ref)
        except BaseException:
            for oid in reversed(list(self.made.values())):
                if db.valid(oid):
                    db.recycle(oid)
            raise
        for e in self.entries:
            location = None if e["ref"] == self.root else e.get("location")
            _put(db, self.made[e["ref"]], where if location is None else self.made[location], self.owner)
        return {
            "root": self.made[self.root],
            "mapping": {e["ref"]: self.made[e["ref"]] for e in self.entries},
            "warnings": self.warnings,
        }

    def _fill(self, ref: str) -> None:
        db, oid, e = self.db, self.made[ref], self.by_ref[ref]
        for record in entry_props(e):
            try:
                self._prop(ref, oid, record)
            except (ValueError, InvalidValue) as error:
                message = error.message if isinstance(error, InvalidValue) else str(error)
                raise InvalidValue(f"{ref}.{record['name']}: {message}") from None
        for record in e["verbs"]:
            commands = record.get("commands", [])
            try:
                db.add_verb(
                    oid,
                    record["name"],
                    record["code"],
                    owner=self.owner,
                    perms=record.get("perms", editing.NEW_VERB_PERMS),
                    commands=editing.INHERIT if commands is None else commands,
                    author=self.actor,
                )
            except ValueError as error:
                raise InvalidValue(f"{ref}.{record['name']}: {error}") from None

    def _prop(self, ref: str, oid: int, record: dict) -> None:
        """Define or override a single property record on newly created object ``oid``."""
        db, name = self.db, record["name"]
        value = self.value(record, ref)
        if name == editing.DECLARATIONS:
            editing.check_declarations(value)
        if not db.inherits(oid, name):
            db.add_prop(oid, name, self._typed(oid, name, value), owner=self.owner, perms=record["perms"])
            return
        if name in PLACED:
            self.warnings.append(f"{ref}.{name} is made again where the package is put, and is left out")
            return
        definer, definition = db.find_prop(oid, name)
        owner = db.effective_owner(oid, name, definer, definition)
        if not permissions.can_write(db, self.actor, definition, owner):
            self.warnings.append(
                f"{ref}.{name} is #{owner}'s to write, not #{self.actor}'s: it is left as it inherits"
            )
            return
        db.set_value(oid, name, self._typed(oid, name, value))

    def _typed(self, oid: int, name: str, value: Any) -> Any:
        declaration = editing.declarations(self.db, oid).get(name)
        return value if declaration is None else editing.coerce(self.db, name, declaration["type"], value)


def _put(db: DB, what: int, where: int, owner: int) -> None:
    """Place unplaced object ``what`` into ``where`` directly without emitting events."""
    held = db.get_value(where, "contents")
    db.set_value(where, "contents", [*(held if isinstance(held, list) else []), objref(what)], owner)
    db.set_value(what, "location", objref(where), owner)
