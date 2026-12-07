"""Object inspection, verb/property editing, recycling, and gallery helpers for the editing API.

All functions act on a ``DB`` as an ``actor`` player, enforcing the same permission
and validation rules as host functions. Value validation and declared-property
schemas live in ``moot.world.values`` and are re-exported here for callers.
"""

from __future__ import annotations

import ast
import keyword
import re
import warnings
from collections import Counter
from collections.abc import Collection
from typing import TYPE_CHECKING, Any

from moot.runtime import is_objref, objref
from moot.world import names, permissions
from moot.world.commands import EXITS, commands_of, inherited_commands
from moot.world.db import DB, INHERIT, Inherit
from moot.world.errors import (
    AlreadyDefined,
    InUse,
    InvalidValue,
    PermissionDenied,
    PropertyNotFound,
    VerbNotFound,
)
from moot.world.values import (
    DECLARATIONS as DECLARATIONS,
)
from moot.world.values import (
    DECLARED_TYPES as DECLARED_TYPES,
)
from moot.world.values import (
    MAX_INT as MAX_INT,
)
from moot.world.values import (
    MAX_NESTING as MAX_NESTING,
)
from moot.world.values import (
    OBJREF_SIZE as OBJREF_SIZE,
)
from moot.world.values import (
    check_declarations as check_declarations,
)
from moot.world.values import (
    check_value as check_value,
)
from moot.world.values import (
    coerce as coerce,
)
from moot.world.values import (
    declarations as declarations,
)
from moot.world.values import (
    declared_list as declared_list,
)

if TYPE_CHECKING:
    from moot.world.store import Store

SYS = 0  # system object ID
SEARCH_LIMIT = 50  # max matches returned by search() (excluding an exact #N hit)
SEARCH_FILTERS = ("creatable", "mine")  # supported search() filter names
NEW_VERB_PERMS = "rx"
NEW_PROP_PERMS = "rc"  # default perms for new properties (readable, child-owned)
_NUMBER = re.compile(r"#(\d+)")

NOT_BOTH = "a name is a property or a verb, not both"
GALLERY = "gallery"  # property flagging an object for the prototype gallery (own value only)
WHERE = ("inventory", "here", "nowhere")  # valid placement destinations for new objects


def ref(db: DB, oid: int | None) -> dict | None:
    """Format ``oid`` as an API object reference ``{"id", "name"}``, or return ``None``."""
    return None if oid is None else {"id": oid, "name": db.name(oid)}


def _readable(db: DB, actor: int, oid: int, name: str, default: Any = None) -> Any:
    try:
        return permissions.read_property(db, actor, oid, name)
    except (PermissionDenied, PropertyNotFound):
        return default


def _object(db: DB, value: Any) -> int | None:
    return value["__obj__"] if is_objref(value) and db.valid(value["__obj__"]) else None


def _location(db: DB, actor: int, oid: int) -> dict | None:
    return ref(db, _object(db, _readable(db, actor, oid, "location")))


# -- finding and describing objects -------------------------------------------


def search(
    db: DB,
    actor: int,
    text: str,
    limit: int = SEARCH_LIMIT,
    filters: Collection[str] = (),
    made_from: Collection[int] = (),
    not_made_from: Collection[int] = (),
) -> list[dict]:
    """Search objects by name, alias, or exact ``#N`` ID, returning up to ``limit`` entries.

    Matches case-insensitively and ranks exact matches before prefix matches, then substring
    matches (ties broken by ascending ID). An exact ``#N`` query is prepended first. An empty
    query returns all matching objects in ID order.

    ``filters`` restricts results to ``"creatable"`` prototypes or objects owned by ``actor``
    (``"mine"``). ``made_from`` requires inheritance from every given ancestor;
    ``not_made_from`` excludes descendants of any given ancestor. Ancestry is public, matching
    ``parent()``, ``isa()``, and ``describe()``.
    """
    if not isinstance(text, str):
        raise InvalidValue("search for a str")
    unknown = [f for f in filters if f not in SEARCH_FILTERS]
    if unknown:
        known = f"{', '.join(SEARCH_FILTERS[:-1])} and {SEARCH_FILTERS[-1]}"
        raise InvalidValue(f"there is no filter {unknown[0]!r}: the filters are {known}")
    made_from, not_made_from = frozenset(made_from), frozenset(not_made_from)
    for oid in made_from | not_made_from:
        if isinstance(oid, bool) or not isinstance(oid, int):
            raise InvalidValue("narrow a search by an object's number")
        if not db.valid(oid):
            raise InvalidValue(f"#{oid} is not a valid object")

    def kept(oid: int) -> bool:
        if "mine" in filters and db.owner(oid) != actor:
            return False
        if "creatable" in filters and not permissions.can_create_child(db, actor, oid):
            return False
        if not made_from and not not_made_from:
            return True
        chain = set(db.ancestors(oid))
        return made_from <= chain and not_made_from.isdisjoint(chain)

    text = text.strip()
    needle = text.casefold()
    found: list[tuple[int, int]] = []
    for oid in sorted(db.objects):
        if not kept(oid):
            continue
        if not needle:
            found.append((0, oid))
            continue
        aliases = _readable(db, actor, oid, "aliases", [])
        names = [db.name(oid), *(aliases if isinstance(aliases, list) else [])]
        folded = [n.casefold() for n in names if isinstance(n, str)]
        if needle in folded:
            found.append((0, oid))
        elif any(n.startswith(needle) for n in folded):
            found.append((1, oid))
        elif any(needle in n for n in folded):
            found.append((2, oid))
    oids = [oid for _rank, oid in sorted(found)][:limit]
    number = _NUMBER.fullmatch(text)
    if number and db.valid(int(number[1])) and kept(int(number[1])):
        exact = int(number[1])
        oids = [exact, *(oid for oid in oids if oid != exact)]
    counts = child_counts(db)
    return [entry(db, actor, oid, counts) for oid in oids]


def child_counts(db: DB) -> Counter[int]:
    """Return a mapping of parent ID to direct child count for all parents."""
    return Counter(o["parent"] for o in db.objects.values() if o["parent"] is not None)


def entry(db: DB, actor: int, oid: int, counts: Counter[int] | None = None) -> dict:
    """Format ``oid`` as a list-view summary dict.

    Returns ``{"id", "name", "location", "owner", "fertile", "can_create", "children"}``,
    reusing precomputed ``counts`` when provided.
    """
    return {
        "id": oid,
        "name": db.name(oid),
        "location": _location(db, actor, oid),
        "owner": ref(db, db.owner(oid)),
        "fertile": db.is_fertile(oid),
        "can_create": permissions.can_create_child(db, actor, oid),
        "children": (child_counts(db) if counts is None else counts)[oid],
    }


def describe(db: DB, actor: int, oid: int) -> dict:
    """Return the full object inspection payload for ``oid`` as seen by ``actor``."""
    o = db.obj(oid)
    contents = _readable(db, actor, oid, "contents", [])
    contents = [_object(db, c) for c in contents] if isinstance(contents, list) else []
    declared = declarations(db, oid)
    return {
        "id": oid,
        "name": db.name(oid),
        "parent": ref(db, o["parent"]),
        "owner": ref(db, o["owner"]),
        "location": _location(db, actor, oid),
        "contents": [ref(db, c) for c in contents if c is not None],
        "children": [ref(db, c) for c in db.children(oid)],
        "fertile": db.is_fertile(oid),
        "can_create": permissions.can_create_child(db, actor, oid),
        "wizard": db.is_wizard(oid),
        "locked": db.core_locked(oid),
        "kinds": kinds(db, actor, oid),
        "room": is_room(db, oid),
        "declared": [name for name in declared if has_prop(db, oid, name)],
        "props": _props(db, actor, oid, declared),
        "verbs": _verbs(db, actor, oid),
    }


def kinds(db: DB, actor: int, oid: int) -> list[str]:
    """Return readable ``sys`` names for ``oid``'s ancestors, nearest first (e.g. ``["door", "exit"]``).

    Excludes ``oid`` itself and the root object so prototypes are not listed as their own kind.
    """
    if SYS not in db.objects:
        return []
    named: dict[int, str] = {}
    for name, record in db.objects[SYS]["props"].items():
        value = record["value"]
        if is_objref(value) and value["__obj__"] not in named and _readable(db, actor, SYS, name) == value:
            named[value["__obj__"]] = name
    chain = list(db.ancestors(oid))[1:]
    return [named[a] for a in chain if a in named and db.objects[a]["parent"] is not None]


def is_room(db: DB, oid: int) -> bool:
    """Return whether ``oid`` is ``sys.room`` or descends from it (rooms start unplaced)."""
    room = _object(db, db.objects[SYS]["props"].get("room", {}).get("value")) if SYS in db.objects else None
    return room is not None and room in db.ancestors(oid)


def generic_player(db: DB) -> int | None:
    """Return the generic player prototype (``sys.player``), or ``None`` if absent."""
    return names.generic_player(db)


def players(db: DB) -> list[int]:
    """Return sorted object IDs of all players (self-owned descendants of ``sys.player``).

    Excludes player prototypes owned by wizards, toads reparented to ``sys.thing``, and
    objects created from a player by another owner.
    """
    return names.players(db)


def has_prop(db: DB, oid: int, name: str) -> bool:
    """Return whether ``oid`` defines or inherits property ``name``."""
    return any(name in db.objects[a]["props"] for a in db.ancestors(oid))


def _props(db: DB, actor: int, oid: int, declared: dict[str, dict]) -> list[dict]:
    chain = list(db.ancestors(oid))
    definer: dict[str, int] = {}
    for a in reversed(chain):  # farthest ancestor holding the property is its definer
        for name in db.objects[a]["props"]:
            definer.setdefault(name, a)
    return [
        prop_view(db, actor, oid, name, definer[name], declared)
        for a in chain  # own properties first, then inherited
        for name in db.objects[a]["props"]
        if definer[name] == a
    ]


def prop_view(
    db: DB,
    actor: int,
    oid: int,
    name: str,
    definer: int | None = None,
    declared: dict[str, dict] | None = None,
) -> dict:
    """Return the editor view of ``oid.name`` as seen by ``actor``, omitting ``value`` if unreadable.

    Reuses precomputed ``definer`` and ``declared`` schemas when provided.
    """
    holder, record = db.find_prop(oid, name)
    owner = db.effective_owner(oid, name, holder, record)
    readable = permissions.can_read(db, actor, record, owner)
    declaration = (declarations(db, oid) if declared is None else declared).get(name)
    view: dict[str, Any] = {"name": name}
    if readable:
        view["value"] = record["value"]
    view |= {
        "owner": ref(db, owner),
        "perms": record["perms"],
        "defined_on": db.definer(oid, name) if definer is None else definer,
        "readable": readable,
        "writable": permissions.can_write(db, actor, record, owner) and not db.core_locked(oid),
        "locked": db.core_locked(oid),
        "declared": None if declaration is None else dict(declaration),
    }
    return view


def _verbs(db: DB, actor: int, oid: int) -> list[dict]:
    """Return nearest verb definitions on ``oid`` sorted case-insensitively by name."""
    seen: set[str] = set()
    out = []
    programmer = permissions.may_program(db, actor)
    for a in db.ancestors(oid):
        unlocked = not db.core_locked(a)  # verbs are edited on their defining object
        for name, record in db.objects[a]["verbs"].items():
            if name in seen:
                continue
            seen.add(name)
            out.append(
                {
                    "name": name,
                    "owner": ref(db, record["owner"]),
                    "perms": record["perms"],
                    **commands_view(db, a, name),
                    "defined_on": a,
                    "readable": permissions.can_read_verb(db, actor, record),
                    "editable": unlocked and programmer and permissions.allowed(db, actor, record["owner"]),
                }
            )
    return sorted(out, key=lambda v: (v["name"].casefold(), v["name"]))


# -- verbs --------------------------------------------------------------------


def commands_view(db: DB, definer: int, name: str) -> dict:
    """Return command pattern metadata for ``definer``'s own verb ``name``.

    Returns ``{"commands", "inherits", "commands_from"}``, where ``commands_from`` is the
    ancestor defining inherited patterns (or ``None`` if the verb owns its patterns or none exist).
    """
    commands, source = commands_of(db, definer, name)
    inherits = db.objects[definer]["verbs"][name].get("commands", ()) is None
    return {
        "commands": list(commands),
        "inherits": inherits,
        "commands_from": ref(db, source) if inherits and source is not None else None,
    }


def inheritable(db: DB, definer: int, name: str) -> dict | None:
    """Return ``{"commands", "from"}`` that ``definer.name`` would inherit, or ``None`` if non-overriding."""
    parent = db.obj(definer)["parent"]
    if parent is None or not any(name in db.objects[a]["verbs"] for a in db.ancestors(parent)):
        return None
    commands, source = inherited_commands(db, definer, name)
    return {"commands": list(commands), "from": None if source is None else ref(db, source)}


def may_edit(db: DB, actor: int, record: dict) -> bool:
    """Return whether ``actor`` may edit ``record`` (owner or wizard with the programmer grant)."""
    return permissions.allowed(db, actor, record["owner"]) and permissions.may_program(db, actor)


def may_delete(db: DB, actor: int, oid: int, record: dict) -> bool:
    """Return whether ``actor`` may delete ``oid``'s verb ``record`` (verb or object owner, or wizard)."""
    return permissions.allowed(db, actor, record["owner"]) or permissions.allowed(db, actor, db.owner(oid))


def readable_verb(db: DB, actor: int, oid: int, name: str) -> tuple[int, dict]:
    """Find verb ``name`` on ``oid`` and verify ``actor`` may read its source."""
    definer, record = db.find_verb(oid, name)
    if not permissions.can_read_verb(db, actor, record):
        raise PermissionDenied(f"#{definer}.{name} is not readable by #{actor}")
    return definer, record


def verb_view(db: DB, actor: int, oid: int, name: str, store: Store | None = None) -> dict:
    """Return the editor view of verb ``name`` on ``oid``, including source, commands, overrides, and history.

    ``deletable`` is only ``True`` when the verb is defined directly on ``oid``.
    """
    definer, record = readable_verb(db, actor, oid, name)
    history = store.verb_history(definer, name) if store is not None else []
    return {
        "overrides": overridden(db, actor, definer, name),
        "source": record["code"],
        **commands_view(db, definer, name),
        "inheritable": inheritable(db, definer, name),
        "owner": ref(db, record["owner"]),
        "perms": record["perms"],
        "defined_on": definer,
        "locked": db.core_locked(definer),
        "editable": may_edit(db, actor, record) and not db.core_locked(definer),
        "deletable": definer == oid and may_delete(db, actor, oid, record) and not db.core_locked(oid),
        "history": [
            {"version": h["version"], "author": ref(db, h["author"]), "saved_at": h["saved_at"]}
            for h in history
        ],
    }


def overridden(db: DB, actor: int, definer: int, name: str) -> dict | None:
    """Return metadata for the ancestor verb overridden by ``definer.name``, or ``None`` if none exists.

    Returns ``{"object", "readable", "pass_through"}``. When readable, ``pass_through`` holds
    the generated forwarding stub (or ``None`` if forwarding is not possible), letting clients
    detect unmodified overrides.
    """
    parent = db.obj(definer)["parent"]
    if parent is None:
        return None
    try:
        above, record = db.find_verb(parent, name)
    except VerbNotFound:
        return None
    readable = permissions.can_read_verb(db, actor, record)
    stub = None
    if readable:
        try:
            stub = pass_through(record["code"], name, f"#{above}.{name}")
        except InvalidValue:  # parent verb cannot be forwarded with pass_through
            stub = None
    return {"object": ref(db, above), "readable": readable, "pass_through": stub}


def version_view(db: DB, actor: int, oid: int, name: str, version: int, store: Store | None) -> dict:
    """Return a single historical version of verb ``name`` on ``oid`` from ``store``."""
    definer, _record = readable_verb(db, actor, oid, name)
    row = store.verb_version(definer, name, version) if store is not None else None
    if row is None:
        raise VerbNotFound(f"#{definer}.{name} has no version {version}")
    return {
        "version": row["version"],
        "source": row["code"],
        "author": ref(db, row["author"]),
        "saved_at": row["saved_at"],
    }


def save_verb(
    db: DB,
    actor: int,
    oid: int,
    name: str,
    source: str,
    commands: list[str] | Inherit | None = None,
    perms: str | None = None,
) -> bool:
    """Create or update ``oid``'s own verb ``name`` with ``source``, returning ``True`` if newly created.

    When supplied, ``commands`` and ``perms`` replace existing values; ``INHERIT`` is only valid
    for overrides. New overrides saved without commands default to ``INHERIT``; non-overrides
    default to ``[]`` and ``NEW_VERB_PERMS``. ``source`` is saved as-is without requiring valid syntax.
    """
    record = db.obj(oid)["verbs"].get(name)
    permissions.check_programmer(db, actor)
    overrides = any(name in db.objects[a]["verbs"] for a in db.ancestors(db.obj(oid)["parent"]))
    if commands is INHERIT and not overrides:
        raise InvalidValue(f"#{oid}.{name} overrides no verb, so it has no commands to inherit")
    if record is not None:
        if not permissions.allowed(db, actor, record["owner"]):
            raise PermissionDenied(f"#{actor} may not change #{oid}.{name}, which is #{record['owner']}'s")
        db.set_verb(oid, name, code=source, commands=commands, perms=perms, author=actor)
        return False
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not add verbs to #{oid}, which is #{owner}'s")
    if not overrides:
        check_apart(db, oid, name, "verb")
    elif not commands:  # overrides saved without commands inherit ancestor patterns
        commands = INHERIT
    perms = NEW_VERB_PERMS if perms is None else perms
    db.add_verb(oid, name, source, owner=actor, perms=perms, commands=commands, author=actor)
    return True


def add_verb(db: DB, actor: int, oid: int, name: str, source: str, commands: list[str] | None = None) -> None:
    """Add a new verb ``name`` on ``oid``, raising ``AlreadyDefined`` if ``oid`` already defines it.

    Requires programmer rights and control of ``oid``. Overrides saved without commands inherit
    patterns from the overridden verb.
    """
    permissions.check_programmer(db, actor)
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not add verbs to #{oid}, which is #{owner}'s")
    if name in db.objects[oid]["verbs"]:
        raise AlreadyDefined(f"#{oid} has a verb {name!r} already")
    save_verb(db, actor, oid, name, source, commands)


def override_verb(
    db: DB, actor: int, oid: int, name: str, commands: list[str] | Inherit | None = None
) -> str:
    """Create a local pass-through override of inherited verb ``name`` on ``oid`` and return its source.

    Copies the parent verb's permissions, signature, and docstring (requiring read access to the
    parent verb), and inherits its command patterns unless explicit ``commands`` are supplied.
    Raises ``AlreadyDefined`` if ``oid`` already defines ``name``, or ``VerbNotFound`` if inherited nowhere.
    """
    permissions.check_programmer(db, actor)
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not add verbs to #{oid}, which is #{owner}'s")
    if name in db.obj(oid)["verbs"]:
        raise AlreadyDefined(f"#{oid} defines a verb {name!r} already")
    definer, record = db.find_verb(oid, name)
    if not permissions.can_read_verb(db, actor, record):
        raise PermissionDenied(f"#{definer}.{name} is not readable by #{actor}")
    source = pass_through(record["code"], name, f"#{definer}.{name}")
    save_verb(db, actor, oid, name, source, commands, record["perms"])
    return source


# Header comment lines inserted above ``return inherited(...)`` in pass-through overrides.
PASSES_ON = (
    "# This passes every argument on to {verb}, which it overrides.",
    "# Write what it does differently before or after the call, or in its place.",
)


def pass_through(source: str, name: str, overridden: str) -> str:
    """Generate a pass-through override stub for verb ``name`` forwarding all arguments to ``inherited(...)``.

    Preserves the parent's parameters, docstring, plain type annotations (which Monty never
    executes), and literal defaults, omitting executable expressions so parent code cannot run
    under the override owner's permissions. Raises ``InvalidValue`` if ``source`` lacks ``name``,
    uses non-literal defaults, or declares a parameter named ``inherited``.
    """
    func = _entry(source, name)
    if func is None:
        raise InvalidValue(f"{overridden} has no function {name} to pass on to")
    a = func.args
    positional = [*a.posonlyargs, *a.args]
    every = [*positional, *a.kwonlyargs, *(p for p in (a.vararg, a.kwarg) if p is not None)]
    if any(p.arg == "inherited" for p in every):
        raise InvalidValue(f"{overridden} has a parameter called inherited, which an override calls")
    for default in [*a.defaults, *(d for d in a.kw_defaults if d is not None)]:
        if not _literal(default):
            raise InvalidValue(f"{overridden} has a default that is no plain value: {ast.unparse(default)}")
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    params = [_param(p, d) for p, d in zip(positional, defaults, strict=True)]
    if a.posonlyargs:
        params.insert(len(a.posonlyargs), "/")
    if a.vararg is not None:
        params.append("*" + _param(a.vararg))
    elif a.kwonlyargs:
        params.append("*")
    params.extend(_param(p, d) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True))
    if a.kwarg is not None:
        params.append("**" + _param(a.kwarg))
    returns = f" -> {ast.unparse(func.returns)}" if func.returns is not None and _plain(func.returns) else ""
    passed: list[ast.expr] = [ast.Name(p.arg, ast.Load()) for p in positional]
    if a.vararg is not None:
        passed.append(ast.Starred(ast.Name(a.vararg.arg, ast.Load()), ast.Load()))
    keywords = [ast.keyword(p.arg, ast.Name(p.arg, ast.Load())) for p in a.kwonlyargs]
    if a.kwarg is not None:
        keywords.append(ast.keyword(None, ast.Name(a.kwarg.arg, ast.Load())))
    call = ast.Return(ast.Call(ast.Name("inherited", ast.Load()), passed, keywords))
    doc = ast.get_docstring(func)
    body: list[ast.stmt] = [call]
    if doc:
        lines = doc.split("\n")
        indented = "\n".join([lines[0], *("    " + line if line else "" for line in lines[1:])])
        body.insert(0, ast.Expr(ast.Constant(indented + ("\n    " if len(lines) > 1 else ""))))
    empty = ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[])
    stub = ast.FunctionDef(name=name, args=empty, body=body, decorator_list=[], returns=None, type_params=[])
    out = ast.unparse(ast.fix_missing_locations(stub)).split("\n")
    out[0] = f"def {name}({', '.join(params)}){returns}:"
    out[-1:-1] = ["    " + line.format(verb=overridden) for line in PASSES_ON]
    return "\n".join(out) + "\n"


def _entry(source: str, name: str) -> ast.FunctionDef | None:
    """Return the last top-level ``def <name>`` AST node in ``source``, or ``None`` if absent or invalid."""
    try:
        with warnings.catch_warnings():  # ignore SyntaxWarning from invalid escape sequences
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    return defs[-1] if defs else None


def _param(arg: ast.arg, default: ast.expr | None = None) -> str:
    """Format an ``ast.arg`` parameter with its plain annotation (if any) and literal default."""
    text = arg.arg
    plain = arg.annotation is not None and _plain(arg.annotation)
    if arg.annotation is not None and plain:
        text += ": " + ast.unparse(arg.annotation)
    if default is not None:
        text += (" = " if plain else "=") + ast.unparse(default)
    return text


def _plain(node: ast.expr) -> bool:
    """Return whether ``node`` is a side-effect-free type annotation (names, strings, ``None``, ``|``,
    subscripts, tuples, or ``Re('...')`` slot expressions)."""
    match node:
        case ast.Name() | ast.Constant(value=str() | None):
            return True
        case ast.Call(func=ast.Name(id="Re"), args=[ast.Constant(value=str())], keywords=[]):  # commands.RE
            return True
        case ast.Subscript(value=value, slice=index):
            return _plain(value) and _plain(index)
        case ast.Tuple(elts=elts):
            return all(_plain(e) for e in elts)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _plain(left) and _plain(right)
    return False


def _literal(node: ast.expr) -> bool:
    """Return whether ``node`` is a literal constant, signed number, or container of literals."""
    match node:
        case ast.Constant():
            return True
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=int() | float() | complex())):
            return True
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            return all(_literal(e) for e in elts)
        case ast.Dict(keys=keys, values=values):
            return all(k is not None and _literal(k) for k in keys) and all(_literal(v) for v in values)
    return False


def set_verb_perms(db: DB, actor: int, oid: int, name: str, perms: str) -> None:
    """Update ``'rx'`` permissions on ``oid``'s own verb ``name`` without adding a history entry."""
    record = db.obj(oid)["verbs"].get(name)
    if record is None:
        raise VerbNotFound(f"#{oid} has no verb {name!r} of its own")
    if not permissions.allowed(db, actor, record["owner"]):
        raise PermissionDenied(f"#{actor} may not change #{oid}.{name}, which is #{record['owner']}'s")
    permissions.check_programmer(db, actor)
    db.set_verb(oid, name, perms=perms, author=actor)  # validates perm flags


def delete_verb(db: DB, actor: int, oid: int, name: str) -> None:
    """Delete ``oid``'s own verb ``name``, exposing any inherited definition again.

    Raises ``VerbNotFound`` if ``oid`` only inherits ``name`` rather than defining it directly.
    """
    record = db.obj(oid)["verbs"].get(name)
    if record is None:
        raise VerbNotFound(f"#{oid} has no verb {name!r} of its own")
    if not may_delete(db, actor, oid, record):
        raise PermissionDenied(
            f"#{actor} may not delete #{oid}.{name}, since neither the verb nor #{oid} is theirs"
        )
    db.remove_verb(oid, name)


# -- properties -----------------------------------------------------------------


def read_prop(db: DB, actor: int, oid: int, name: str) -> dict:
    """Return ``prop_view`` for ``oid.name``, raising ``PermissionDenied`` if unreadable."""
    view = prop_view(db, actor, oid, name)
    if not view["readable"]:
        raise PermissionDenied(f"#{oid}.{name} is not readable by #{actor}")
    return view


def write_prop(
    db: DB,
    actor: int,
    oid: int,
    name: str,
    value: Any,
    perms: str | None = None,
    *,
    max_size: int | None = None,
) -> dict:
    """Write ``oid.name`` under ``actor``'s permissions and return its updated view.

    Validates MOO value rules, optional ``max_size``, and any declared-property type. If
    ``perms`` is supplied, ``oid`` must be the property's definer and ``actor`` must control
    ``oid``; the write is verified against the new perms before anything mutates.
    """
    value = _checked(db, oid, name, value, max_size)
    if perms is None:
        permissions.write_property(db, actor, oid, name, value)
        return prop_view(db, actor, oid, name)
    definer = db.definer(oid, name)
    if definer != oid:
        raise InvalidValue(f"#{oid} inherits {name!r} from #{definer}: change its perms there")
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not change the perms of #{oid}.{name}: #{oid} is #{owner}'s")
    record = db.objects[oid]["props"][name]
    if not permissions.can_write(db, actor, {**record, "perms": perms}):
        raise PermissionDenied(f"#{oid}.{name} is not writable by #{actor}")
    db.set_prop_perms(oid, name, perms)  # validates perm flags before mutating
    db.set_value(oid, name, value)
    return prop_view(db, actor, oid, name)


def check_write(db: DB, actor: int, oid: int, name: str, value: Any, *, max_size: int | None = None) -> Any:
    """Validate and coerce ``value`` for ``oid.name`` without writing it.

    Used before invoking property setter verbs (``Server.write_through_setter``) so unauthorized
    or core-locked writes fail before any verb runs. Applies the same check order as
    ``write_prop``: value/coercion, property existence, write permissions, and core lock.
    """
    value = _checked(db, oid, name, value, max_size)
    definer, record = db.find_prop(oid, name)
    if not permissions.can_write(db, actor, record, db.effective_owner(oid, name, definer, record)):
        raise PermissionDenied(permissions.unwritable(db, actor, oid, name))
    db.check_unlocked((oid,))
    return value


def _checked(db: DB, oid: int, name: str, value: Any, max_size: int | None = None) -> Any:
    """Validate ``value`` as a MOO value and coerce it against any declaration on ``oid.name``."""
    value = check_value(value, max_size, f"#{oid}.{name}")
    if name == DECLARATIONS:
        check_declarations(value)
    declaration = declarations(db, oid).get(name) if isinstance(name, str) else None
    return value if declaration is None else coerce(db, name, declaration["type"], value)


def add_prop(
    db: DB,
    actor: int,
    oid: int,
    name: str,
    value: Any,
    perms: str = NEW_PROP_PERMS,
    *,
    max_size: int | None = None,
) -> dict:
    """Define property ``name`` on ``oid`` owned by ``actor``, returning its view.

    Enforces value/size limits, declared-property typing (if ``name`` is already declared),
    and non-collision with existing properties or verbs on ancestors and descendants.
    """
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not add properties to #{oid}, which is #{owner}'s")
    if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
        raise InvalidValue(f"a property's name is a Python identifier, not {name!r}")
    value = _checked(db, oid, name, value, max_size)
    if any(name in db.objects[a]["props"] for a in db.ancestors(oid)):
        definer = db.definer(oid, name)
        where = "" if definer == oid else f", from #{definer}"
        raise AlreadyDefined(f"#{oid} has a property {name!r} already{where}")
    for d in db.descendants(oid):
        if name in db.objects[d]["props"]:
            raise AlreadyDefined(f"#{d} descends from #{oid} and has a property {name!r} already")
    check_apart(db, oid, name, "property")
    db.add_prop(oid, name, value, owner=actor, perms=perms)
    return prop_view(db, actor, oid, name)


def check_apart(db: DB, oid: int, name: str, kind: str) -> None:
    """Raise ``AlreadyDefined`` if ``name`` is already used as the opposite member kind on ``oid``,
    its ancestors, or its descendants."""
    other, records = ("verb", "verbs") if kind == "property" else ("property", "props")
    if any(name in db.objects[a][records] for a in db.ancestors(oid)):
        raise AlreadyDefined(f"{name} is a {other} of this object already, and {NOT_BOTH}")
    for d in db.descendants(oid):
        if name in db.objects[d][records]:
            raise AlreadyDefined(
                f"{name} is a {other} of #{d}, which is made from this object, and {NOT_BOTH}"
            )


def delete_prop(db: DB, actor: int, oid: int, name: str) -> None:
    """Delete ``oid``'s property definition (and descendant overrides) or clear its inherited override."""
    if name not in db.obj(oid)["props"]:
        definer = db.definer(oid, name)  # raises PropertyNotFound if undefined
        raise InvalidValue(f"#{oid} inherits {name!r} from #{definer}, so it has no value here to delete")
    if db.definer(oid, name) == oid:
        owner = db.owner(oid)
        if not permissions.allowed(db, actor, owner):
            raise PermissionDenied(f"#{actor} may not delete #{oid}.{name}: #{oid} is #{owner}'s")
        values = [d for d in db.descendants(oid) if name in db.objects[d]["props"]]
        db.check_unlocked([oid, *values])  # verify all affected objects are unlocked before deleting any
        for d in values:
            db.remove_prop(d, name)
    else:
        record = db.objects[oid]["props"][name]
        owner = db.effective_owner(oid, name, oid, record)
        if not permissions.can_write(db, actor, record, owner):
            raise PermissionDenied(permissions.unwritable(db, actor, oid, name))
    db.remove_prop(oid, name)


# -- fertility ------------------------------------------------------------------


def set_fertile(db: DB, actor: int, oid: int, flag: Any) -> None:
    """Set ``oid``'s fertile flag (requires object owner or wizard)."""
    if not isinstance(flag, bool):
        raise InvalidValue(f"fertile is true or false, not {flag!r}")
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not change whether #{oid} is fertile: it is #{owner}'s")
    db.set_fertile(oid, flag)


# -- recycling ------------------------------------------------------------------


def recycle(db: DB, actor: int, oid: int) -> None:
    """Recycle ``oid`` under ``actor``'s permissions, relocating contents to ``oid``'s location.

    Relocates objects directly without emitting move events, removes recycled exits from their
    source room's ``exits`` list, and checks core locks before making any mutations.
    """
    owner = db.owner(oid)
    if not permissions.allowed(db, actor, owner):
        raise PermissionDenied(f"#{actor} may not recycle #{oid}, which is #{owner}'s")
    if oid == SYS:
        raise InUse(f"#{oid} is the system object, which the world needs")
    if oid == actor:
        raise InUse(f"#{oid} may not recycle itself")
    if db.children(oid):
        db.recycle(oid)  # raises InUse with child count
    db.check_unlocked(recycling_writes(db, oid))  # verify core lock before moving anything
    where = _object(db, db.get_value(oid, "location"))
    for thing in _holds(db, oid):
        relocate(db, thing, where)
    relocate(db, oid, None)
    room = listed_in(db, oid)
    if room is not None:  # -- core hook: remove recycled exit from its source room's exits list
        ref = objref(oid)
        db.set_value(room, EXITS, [w for w in db.get_value(room, EXITS) if w != ref])
    db.recycle(oid)


def recycling_writes(db: DB, oid: int) -> list[int]:
    """Return all object IDs that recycling ``oid`` will modify (for pre-flight core-lock checks)."""
    return [x for x in (oid, holder(db, oid), *_holds(db, oid), listed_in(db, oid)) if x is not None]


def listed_in(db: DB, oid: int) -> int | None:
    """Return the room whose ``exits`` list contains ``oid`` (via ``oid.source``), or ``None``."""
    room = _object(db, db.get_value(oid, "source"))
    if room is None:
        return None
    listed = db.get_value(room, EXITS)
    return room if isinstance(listed, list) and objref(oid) in listed else None


def holder(db: DB, oid: int) -> int | None:
    """Return ``oid``'s current container ID if it has a ``contents`` property, else ``None``."""
    where = _object(db, db.get_value(oid, "location"))
    return where if where is not None and has_prop(db, where, "contents") else None


def _holds(db: DB, oid: int) -> list[int]:
    """Return deduplicated objects in ``oid.contents`` whose ``location`` points back to ``oid``."""
    held = db.get_value(oid, "contents")
    things = dict.fromkeys(_object(db, c) for c in held) if isinstance(held, list) else {}
    return [t for t in things if t is not None and _object(db, db.get_value(t, "location")) == oid]


def relocate(db: DB, what: int, where: int | None) -> None:
    """Move ``what`` into ``where`` (or ``None`` for nowhere) without emitting events.

    Used by host-side operations such as recycling and moderation. Never creates missing
    ``location``/``contents`` properties and treats non-list ``contents`` as empty.
    """
    ref = objref(what)
    old = _object(db, db.get_value(what, "location"))
    if old is not None and has_prop(db, old, "contents"):
        db.set_value(old, "contents", [c for c in _held(db, old) if c != ref])
    if where is not None and has_prop(db, where, "contents"):
        db.set_value(where, "contents", [*(c for c in _held(db, where) if c != ref), ref])
    else:
        where = None
    if has_prop(db, what, "location"):
        db.set_value(what, "location", None if where is None else objref(where))


def _held(db: DB, oid: int) -> list:
    value = db.get_value(oid, "contents")
    return list(value) if isinstance(value, list) else []


# -- gallery --------------------------------------------------------------------


def gallery(db: DB, actor: int) -> list[dict]:
    """Return gallery prototypes creatable by ``actor``, ordered by child count descending then ID.

    Includes non-``sys`` objects whose own ``gallery`` property is ``True``.
    """
    counts = child_counts(db)
    out = []
    for oid in sorted(db.objects):
        record = db.objects[oid]["props"].get(GALLERY)
        if oid == SYS or record is None or record["value"] is not True:
            continue
        if not permissions.can_create_child(db, actor, oid):
            continue
        description = _readable(db, actor, oid, "description", "")
        out.append(
            {
                "id": oid,
                "name": db.name(oid),
                "description": description if isinstance(description, str) else "",
                "declared": declared_list(db, oid),
                "owner": ref(db, db.owner(oid)),
                "children": counts[oid],
                "fertile": db.is_fertile(oid),
                "can_create": True,
                "room": is_room(db, oid),
            }
        )
    return sorted(out, key=lambda e: (-e["children"], e["id"]))


def new_object(
    db: DB, actor: int, parent: int, name: Any, props: Any, where: Any, *, max_size: int | None = None
) -> tuple[str, dict, int | None]:
    """Validate a gallery object creation request and return ``(name, checked_props, destination_id)``.

    Verifies ``actor`` can create children of ``parent``, validates ``name`` and optional
    ``max_size``, resolves ``where`` (``"inventory"``, ``"here"``, or ``"nowhere"``), and
    coerces/authorizes each declared property in ``props``.
    """
    db.obj(parent)
    if not permissions.can_create_child(db, actor, parent):
        raise PermissionDenied(f"#{actor} may not create children of #{parent}, which is not fertile")
    if not isinstance(name, str) or not name.strip():
        raise InvalidValue("a new object needs a name")
    check_value(name, max_size, "a name")
    if where not in WHERE:
        raise InvalidValue(f"a new object goes in the 'inventory', 'here' or 'nowhere', not {where!r}")
    if where == "nowhere":
        destination = None  # e.g. exits or objects placed later by a verb
    else:
        destination = actor if where == "inventory" else _object(db, db.get_value(actor, "location"))
    if where == "here" and destination is None:
        raise InvalidValue(f"#{actor} is nowhere, so there is no here to put a new object")
    if not isinstance(props, dict):
        raise InvalidValue("a new object's properties are a dict of names to values")
    declared, checked = declarations(db, parent), {}
    for key, value in props.items():
        declaration = declared.get(key)
        if declaration is None or not has_prop(db, parent, key):
            raise InvalidValue(f"{key!r} is not a property #{parent} declares")
        checked[key] = coerce(db, key, declaration["type"], check_value(value, max_size, repr(key)))
        _definer, record = db.find_prop(parent, key)
        owner = actor if "c" in record["perms"] else record["owner"]  # 'c' props will belong to actor
        if not permissions.can_write(db, actor, record, owner):
            raise PermissionDenied(f"#{actor} may not set {key!r} on what is made from #{parent}")
    return name.strip(), checked, destination
