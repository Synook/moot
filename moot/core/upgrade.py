"""Upgrade a world's core library and bundled packages in place.

A world records its core version in ``meta["core_version"]`` as
``{"line": CORE_LINE, "version": V}``, and each installed bundled package's
version in ``meta["packages"]``.

``upgrade()`` installs missing objects, properties, dict keys, and verbs from
the current core description (``core_package()``). Any core verb whose stored
fingerprint matches an entry in ``SHIPPED`` is updated automatically; verbs
modified by users are left untouched and reported. Bundled packages are offered
when newer versions exist and installed only when explicitly requested via
``packages``.

Worlds from ``OLDEST`` (32) onward and the corresponding bundled package
baselines are supported directly; older baselines raise ``Outdated``.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from moot.bundled import BUNDLED
from moot.core.prototype import Package
from moot.core.world import (
    CORE_LINE,
    CORE_VERSION,
    PACKAGES,
    SYS,
    bundled_package,
    core_package,
    install,
    install_package,
    retire,
)
from moot.world.db import DB

OLD_LINE = 0  # legacy worlds that stored core_version as a bare integer or omitted it
OLD_LAST = 28  # last bare integer core_version on the legacy line
OLDEST = 32  # minimum supported core version on CORE_LINE
ALL = "all"  # package selector that installs every bundled package

# Verbs retired from the core since OLDEST, keyed by sys object name.
RETIRED: dict[str, tuple[str, ...]] = {}

# Whole-core fingerprints indexed by CORE_VERSION, starting at OLDEST.
VERSIONS: dict[int, str] = {
    32: "f2add1b9f7f13c47",
}

# Known shipped fingerprints for each core verb ("<sys name>:<verb>"), oldest first.
SHIPPED: dict[str, tuple[str, ...]] = {
    "sys:check_quota": ("a36c65408afe27a3",),
    "sys:huh": ("d7c22e6eb96e8e7d",),
    "sys:welcome": ("9db63ab23c6fac01",),
    "sys:read_as": ("6ac1e4e62c0d935a",),
    "root:tell": ("5da08c9f9a981667",),
    "root:look_self": ("19a19fbaf7236183",),
    "root:get_display_description": ("a943a2b30ce6be79",),
    "root:announce": ("04ee6082335d9f20",),
    "root:announce_text": ("a8738b8b8e4da527",),
    "root:is_unlocked_for": ("28445f9108a3a25f",),
    "root:get_display_name": ("a5713c6315cf6438",),
    "root:message": ("83d5ab7176a3035e",),
    "root:before_move": ("302117529336fdb4",),
    "root:set_name": ("6cc07ffb9f5c6ca0",),
    "root:set_description": ("dbedcd47bbb6f661",),
    "root:set_message": ("039fbbf49fe6b568",),
    "thing:take": ("2244049d62d7a036",),
    "thing:drop": ("c69be7845f77ab80",),
    "thing:give": ("2ac1603c9e04c988",),
    "thing:lock_thing": ("89aaeeeb52da5f1f",),
    "thing:unlock_thing": ("59c147b223d1f44f",),
    "thing:obey": ("4f870e2f409b3fe1",),
    "room:look": ("658ad1e036043496",),
    "room:say": ("5723d9086099cc07",),
    "room:emote": ("5c40d56fe5759265",),
    "room:go": ("5e0f9c5f38f462ee",),
    "room:huh": ("cc89ef6465aca8f3",),
    "room:look_self": ("07fade9f0ae1db80",),
    "room:get_display_contents": ("df004110edd87ff1",),
    "room:get_display_exits": ("2e181a8e527e57ef",),
    "room:find_exit": ("56b52fb561e1935c",),
    "room:before_move": ("08ad5dcf1aa63502",),
    "room:admits": ("0abf1cd5a2592ddd",),
    "room:on_move": ("feacd51a19c114c6",),
    "room:entered": ("f11aa7c29fee41b6",),
    "room:left": ("43c5d2f4ab52e2eb",),
    "room:lock_room": ("acb8b8340e6f239a",),
    "room:unlock_room": ("faa71a210026427f",),
    "room:allow": ("79b301bd70fed384",),
    "room:disallow": ("a59feb6775830c84",),
    "room:eject": ("02a682634baf9723",),
    "room:show_exits": ("c95e5a9c03040c39",),
    "room:tell_exits": ("f2b61dd9a0905ec9",),
    "room:add_exit": ("177e559a7c4cf573",),
    "room:remove_exit": ("14599794adbb21c5",),
    "exit:use": ("289aa4efb1cc1d70",),
    "exit:before_move": ("518365524eee0fa2",),
    "exit:connect": ("9b31becb76a48e03",),
    "player:tell": ("4d47eae4e52a83e6",),
    "player:inventory": ("89e54ff8fce36acb",),
    "player:take": ("0973a4663079497c",),
    "player:drop": ("f5fd88635fb13a0c",),
    "player:give": ("24ce8fabc011ae9a",),
    "player:go_home": ("d7dede33529d311f",),
    "player:go_to": ("0000d493a2870c99",),
    "player:add_room": ("99d3381464e32c86",),
    "player:remove_room": ("87845545fe743bbc",),
    "player:show_rooms": ("31315f9e258cd2cc",),
    "player:join": ("e98ab29ede611bb8",),
    "player:set_home": ("9fbbd138535d3762",),
    "player:make_home": ("0035b46fb3320e1a",),
    "player:show_who": ("1c284c01553c4545",),
    "player:show_lastlog": ("85f5c29e8c91f737",),
    "player:set_name": ("b617d33d48b6c85c",),
    "player:show_grants": ("bccdd47f9b012624",),
    "player:examine": ("5a3c187da18aaf2c",),
    "player:gag": ("fe685f53094dfa67",),
    "player:ungag": ("96f08f2031102c2c",),
    "player:show_gags": ("3d2c7935ecf56a68",),
    "player:make_report": ("83417812dcae9dac",),
    "player:look_self": ("baaf2d20ec826e88",),
    "player:get_display_contents": ("1d16fcb881d6844a",),
    "player:set_pronouns": ("3e92f57ced514820",),
    "player:add_feature": ("69004c7e5bcc7a02",),
    "player:remove_feature": ("92b281e9db10cd89",),
    "player:show_features": ("b65ef0a414a5ab04",),
    "player:page": ("8731d5a227ec2a31",),
    "player:whisper": ("77c70a230a658e43",),
    "player:send_message": ("516fa3f5efca4c2a",),
    "player:reply": ("b3e090ff21ecfad5",),
    "player:show_inbox": ("f691353bb4b8cf3e",),
    "player:read_messages": ("1064072ecdcf010d",),
    "player:delete_messages": ("14ea1d9eec080b67",),
    "player:report_message": ("fbc477aaeaa03e79",),
    "player:away": ("93eb46ba3edace8f",),
    "player:back": ("8c3be671c43597e0",),
    "player:quit": ("4f10bcd263835b7f",),
    "player:help": ("88eaec49a8bbb777",),
    "player:on_move": ("edb7411d72a2d03b",),
    "player:came_online": ("9a295da74ff15894",),
    "player:went_offline": ("d26d357d8998006d",),
    "building:dig": ("5cab95044ab430e6",),
    "building:create_thing": ("9c804cc23c07db30",),
    "building:create_from": ("7736370eb4dd5442",),
    "building:move_thing": ("fdffc74ce948e44b",),
    "building:connect_exit": ("208d406626953542",),
    "building:describe_thing": ("87edd8780fab1093",),
    "building:name_thing": ("9ec325f692424169",),
    "building:show_quota": ("6d08d2f96faa6539",),
    "building:make_fertile": ("2f085f48db9288c4",),
    "building:make_infertile": ("fd4302e0701f23f5",),
    "building:messages": ("6bd9a4cbe97b73b4",),
    "building:change_parent": ("7a472e220a5d22af",),
    "building:recycle_thing": ("2b714af49b896f09",),
    "building:remove_verb": ("4d28cfc3b4403dc2",),
    "building:define_property": ("56791bf91bf74652",),
    "programming:define_verb": ("29525eeaf12b4f59",),
    "admin:give_grant": ("820b7c7f5cf779d2",),
    "admin:take_grant": ("f5e2542d22ebd6c0",),
    "admin:make_wizard": ("9b3912a45f3fbf23",),
    "admin:unmake_wizard": ("0266856475518c9b",),
    "admin:make_invite": ("dc6d5ebc4d49f07f",),
    "admin:boot": ("85625b2cab13d399",),
    "admin:disable": ("119dbc27c86dab43",),
    "admin:enable": ("d635bdc14f974c68",),
    "admin:toad": ("0e2f8b67ca2efd3d",),
    "admin:chown_thing": ("2a14303d2d584187",),
}


def core_fingerprint(core: dict) -> str:
    """Return a 16-hex-character SHA-256 digest of a serialized core description."""
    text = json.dumps(core, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class Outdated(ValueError):
    """Raised when a world's core or bundled packages are older than this Moot supports."""

    def __init__(
        self, path: str | os.PathLike | None = None, *, core: bool = True, packages: Sequence[str] = ()
    ):
        self.path, self.core, self.packages = path, core, tuple(packages)
        world = "This world" if path is None else os.fspath(path)
        if core:
            message = (
                f"{world} uses an older core before version {OLDEST}. This version of Moot can't open it."
            )
        elif len(self.packages) == 1:
            message = (
                f"{world} has an older {self.packages[0]} package that this version of Moot can't upgrade."
            )
        else:
            message = (
                f"{world} has older packages that this version of Moot can't upgrade: "
                f"{_listed(self.packages)}."
            )
        super().__init__(message)


def core_line(db: DB) -> int:
    """Return the recorded core line number (``CORE_LINE`` for current worlds, ``OLD_LINE`` for legacy)."""
    return _recorded(db)[0]


def world_version(db: DB) -> int:
    """Return the recorded core version number on its line, or 0 for an empty or unversioned DB."""
    return _recorded(db)[1]


def _recorded(db: DB) -> tuple[int, int]:
    recorded = db.meta.get("core_version")
    if recorded is None:
        return (OLD_LINE if db.objects else CORE_LINE), 0
    if _whole(recorded):
        if 0 <= recorded <= OLD_LAST:
            return OLD_LINE, recorded
    elif isinstance(recorded, dict) and set(recorded) == {"line", "version"}:
        line, version = recorded["line"], recorded["version"]
        if _whole(line) and _whole(version) and line >= 1 and version >= 1:
            return line, version
    raise ValueError(f"this world's core_version is {recorded!r}, which is no version")


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def outdated(db: DB, bundled: Sequence[Package] | None = None) -> tuple[bool, list[str]]:
    """Return ``(core_is_outdated, outdated_package_keys)`` for ``db``."""
    bundled = BUNDLED if bundled is None else bundled
    line, version = _recorded(db)
    old_core = line == OLD_LINE or (line == CORE_LINE and 1 <= version < OLDEST)
    keys = []
    for package in bundled:
        have = package_version(db, package.key)
        if have is not None and have < min(package.versions, default=package.version):
            keys.append(package.key)
    return old_core, keys


def check_world(
    db: DB, path: str | os.PathLike | None = None, bundled: Sequence[Package] | None = None
) -> None:
    """Raise ``Outdated`` if ``db`` is older than this version of Moot supports."""
    old_core, keys = outdated(db, bundled)
    if old_core or keys:
        raise Outdated(path, core=old_core, packages=keys)


def pending(db: DB) -> str | None:
    """Return a status string if ``db``'s core version differs from ``CORE_VERSION``, else ``None``."""
    old_core, keys = outdated(db)
    if old_core or keys:
        return str(Outdated(core=old_core, packages=keys))
    line, version = _recorded(db)
    if (line, version) < (CORE_LINE, CORE_VERSION):
        return f"this world's core is version {version}, older than this Moot's, {CORE_VERSION}"
    if (line, version) > (CORE_LINE, CORE_VERSION):
        return f"this world's core is {_named(line, version)}, newer than this Moot's, {CORE_VERSION}"
    return None


def _named(line: int, version: int) -> str:
    return f"version {version}" if line == CORE_LINE else f"version {version} of line {line}"


def _listed(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def package_version(db: DB, key: str) -> int | None:
    """Return the installed version of bundled package ``key``, or ``None`` if not recorded."""
    recorded = db.meta.get(PACKAGES)
    record = recorded.get(key) if isinstance(recorded, dict) else None
    version = record.get("version") if isinstance(record, dict) else None
    return version if _whole(version) else None


class _Steps:
    """Mixin grouping installation steps by change kind."""

    steps: list[dict]

    @property
    def added(self) -> list[dict]:
        return [s for s in self.steps if s["change"] == "added"]

    @property
    def updated(self) -> list[dict]:
        return [s for s in self.steps if s["change"] == "updated"]

    @property
    def kept(self) -> list[dict]:
        return [s for s in self.steps if s["change"] == "kept"]

    @property
    def removed(self) -> list[dict]:
        return [s for s in self.steps if s["change"] == "removed"]


@dataclass(frozen=True)
class PackageReport(_Steps):
    """Summary of one bundled package inspected or installed during an upgrade."""

    name: str
    from_version: int | None
    to_version: int
    installed: bool = False
    steps: list[dict] = field(default_factory=list)

    @property
    def offered(self) -> bool:
        """True when a newer version is available and was not installed."""
        return not self.installed and (self.from_version is None or self.from_version < self.to_version)

    @property
    def nothing_to_do(self) -> bool:
        """True when the package was already installed and unchanged."""
        return (
            self.installed
            and self.from_version == self.to_version
            and not self.added
            and not self.updated
            and not self.removed
        )

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "installed": self.installed,
            "added": self.added,
            "updated": self.updated,
            "kept": self.kept,
            "removed": self.removed,
        }

    def lines(self, db: DB) -> list[str]:
        """Format installation steps as human-readable lines."""
        return [_line(db, step, f"the {self.name} package") for step in self.steps]


@dataclass(frozen=True)
class Report(_Steps):
    """Summary of a core and bundled-package upgrade run."""

    from_version: int
    to_version: int
    steps: list[dict] = field(default_factory=list)
    packages: list[PackageReport] = field(default_factory=list)

    @property
    def offered(self) -> list[PackageReport]:
        """Bundled packages with newer versions that were not installed."""
        return [p for p in self.packages if p.offered]

    @property
    def nothing_to_do(self) -> bool:
        """True when the core was already at the target version with no changes."""
        return (
            self.from_version == self.to_version and not self.added and not self.updated and not self.removed
        )

    def to_json(self) -> dict:
        return {
            "from_version": self.from_version,
            "to_version": self.to_version,
            "added": self.added,
            "updated": self.updated,
            "kept": self.kept,
            "removed": self.removed,
            "packages": [p.to_json() for p in self.packages],
        }

    def lines(self, db: DB) -> list[str]:
        """Format core upgrade steps as human-readable lines."""
        return [_line(db, step) for step in self.steps]


def upgrade(
    db: DB,
    core: dict | None = None,
    *,
    known: Mapping[str, Collection[str]] | None = None,
    packages: Collection[str] = (),
    bundled: Sequence[Package] | None = None,
    dry_run: bool = False,
) -> Report:
    """Upgrade ``db``'s core library and any requested bundled packages in place.

    Raises ``Outdated`` for worlds older than ``OLDEST``, and ``ValueError`` if
    the world's core or a requested package is newer than this Moot, or if an
    unknown package name is requested.
    """
    del dry_run  # callers discard the in-memory DB on dry runs
    core = core_package() if core is None else core
    known = SHIPPED if known is None else known
    bundled = BUNDLED if bundled is None else tuple(bundled)
    check_world(db, bundled=bundled)
    line, before = _recorded(db)
    target = core["core_version"]
    if (line, before) > (target["line"], target["version"]):
        raise ValueError(
            f"this world's core is {_named(line, before)}, newer than this Moot's, {target['version']}"
        )
    asked = _asked(packages, bundled)
    for package in bundled:
        have = package_version(db, package.key)
        if package.key in asked and have is not None and have > package.version:
            raise ValueError(
                f"this world's {package.key} package is version {have}, newer than this Moot's, "
                f"{package.version}"
            )
    with db.writing_core():
        steps = install(db, core, known=known, as_core=True)
        steps += retire(db, RETIRED, known=known)
        if db.meta.get("core_version") != target:
            db.set_meta("core_version", dict(target))
        reports = []
        for package in bundled:
            have = package_version(db, package.key)
            if package.key in asked:
                described = bundled_package(package)
                done = install_package(db, described, known=package.shipped, retired=package.retired)
                reports.append(PackageReport(package.key, have, package.version, True, done))
            elif have is None or have < package.version:
                reports.append(PackageReport(package.key, have, package.version))
    return Report(before, target["version"], steps, reports)


def _asked(names: Collection[str], bundled: Sequence[Package]) -> set[str]:
    keys = [package.key for package in bundled]
    if isinstance(names, str):
        names = [names]
    unknown = [name for name in names if name not in keys and name != ALL]
    if unknown:
        raise ValueError(
            f"there is no bundled package called {unknown[0]}: the bundled packages are {', '.join(keys)}"
        )
    return set(keys) if ALL in names else set(names)


def _label(db: DB, oid: int) -> str:
    return "sys" if oid == SYS else f"#{oid} ({db.name(oid)})"


def _line(db: DB, step: dict, whose: str = "the core") -> str:
    what, oid, name = step["what"], step["object"], step["name"]
    where = _label(db, oid)
    match step["change"], what:
        case "added", "object":
            return f"made {where}, {whose}'s {name}"
        case "added", "property" if oid == SYS:
            return f"added sys.{name}"
        case "added", "property":
            return f"added the property {name} to {where}"
        case "added", "key":
            return f"added {step['key']!r} to {name} on {where}"
        case "added", "verb":
            return f"added the verb {name} to {where}"
        case "updated", "verb":
            return f"brought the verb {name} on {where} up to date"
        case "kept", "perms":
            perms, core = step["perms"], step["core"]
            return f"kept the perms of {name} on {where}, {perms!r}, where {whose}'s are {core!r}"
        case "kept", "verb":
            return f"kept the verb {name} on {where} as it is, since someone has changed it from {whose}'s"
        case "removed", "verb":
            return f"removed the verb {name} from {where}, since {whose} has it no more"
        case "removed", "property":
            values = len(step.get("values") or [])
            also = (
                "" if not values else f" and its value from {values} object{'s' * (values != 1)} made from it"
            )
            return f"removed the property {name} from {where}{also}, since {whose} has it no more"
        case "removed", "key":
            return f"removed {step['key']!r} from {name} on {where}"
        case change, _:
            return f"{change} the {what} {name} on {where}"
