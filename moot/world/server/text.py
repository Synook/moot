"""Rich Text value formatting, display-name hooks, and in-world object matching."""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    FAILURE,
    Frame,
    HostError,
    is_objref,
    is_text,
    objref,
)
from moot.runtime.host import SuspendTask
from moot.runtime.prelude import (
    PRONOUN_FIELDS,
    one_line,
    pronoun_words,
)
from moot.runtime.values import CAPITAL, OBJ, TEXT_KEY, WORDS, check_oid
from moot.world import editing, permissions
from moot.world.commands import (
    NO_CHOICES,
    NO_NAMES,
    NO_PRONOUNS,
    in_reach,
    match_among,
    question_key,
    quoted,
)
from moot.world.errors import (
    InvalidArgument,
    InvalidObject,
    PermissionDenied,
    PropertyNotFound,
    VerbNotFound,
)
from moot.world.server.types import (
    ASK_TIMEOUT,
    BLOCK_MOST,
    CARD,
    CHOICES,
    CHOSEN_META,
    CUT,
    EXIT_KIND,
    LINE_META,
    LINE_MOST,
    NAME_HOOK,
    PLAYER_KIND,
    ROOM_KIND,
    SYS,
    THING_KIND,
    _choices,
    _cut,
    _oid,
    _ref_id,
    _repr,
    _str,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


# -- Text helpers -------------------------------------------------------------------------------


def _then(result: Any, act: Callable[[Any], Any]) -> Any:
    """Apply ``act`` to ``result``, awaiting it via a generator if ``result`` is a generator."""
    if isinstance(result, Generator):
        return _then_later(result, act)
    return act(result)


def _then_later(result: Generator, act: Callable[[Any], Any]) -> Generator:
    return act((yield from result))


def _gen(result: Any) -> Generator:
    """Normalize ``result`` (either a plain value or a generator) into a generator for ``yield from``."""
    if isinstance(result, Generator):
        return (yield from result)
    return result


def _texts_in(event: dict) -> bool:
    """Return whether ``event`` contains a ``Text`` value that requires per-player rendering."""
    kind = event.get("type")
    return (kind == "text" and is_text(event.get("text"))) or (
        kind == CARD and is_text(event.get("description"))
    )


def _put(out: list, part: Any) -> None:
    """Append ``part`` to ``out``, coalescing adjacent strings and dropping empty ones."""
    if isinstance(part, str):
        if not part:
            return
        if out and isinstance(out[-1], str):
            out[-1] += part
            return
    out.append(part)


def _joined(parts: Iterable[Any]) -> list:
    """Normalize ``parts`` by coalescing adjacent strings and dropping empty ones."""
    out: list = []
    for part in parts:
        _put(out, part)
    return out


def _part_of(item: Any, what: str) -> Any:
    """Validate and normalize a non-``Text`` part: ``str``, objref, capital flag, or labeled link.

    Accepts ``{'obj': obj, 'capital': bool}`` (collapsing ``False`` to bare ``obj``) and
    ``{'obj': obj, 'words': str}``. Raises ``InvalidArgument`` for unsupported values.
    """
    if isinstance(item, str) or is_objref(item):
        return item
    if isinstance(item, dict) and len(item) == 2 and is_objref(item.get(OBJ)):
        if isinstance(item.get(CAPITAL), bool):
            return {OBJ: item[OBJ], CAPITAL: True} if item[CAPITAL] else item[OBJ]
        if isinstance(item.get(WORDS), str):
            return {OBJ: item[OBJ], WORDS: item[WORDS]}
    raise InvalidArgument(
        f"{what} hold str, objects and Texts, and objects with a flag, "
        "{'obj': obj, 'capital': True} or {'obj': obj, 'words': str}, "
        f"not {type(item).__name__}"
    )


def _unheld(held: Any) -> list:
    """Decode compact ``Text`` parts sent from the prelude without crossing object references.

    Strings pass through; ints become ``{"__obj__": n}``; ``[n]`` becomes a capitalized object part;
    ``[n, words]`` becomes a labeled link. Object IDs are validated with ``check_oid``.
    """
    if not isinstance(held, list):
        raise InvalidArgument(f"a Text's parts, held, are a list, not {type(held).__name__}")
    out: list = []
    for part in held:
        if type(part) is str:
            out.append(part)
        elif type(part) is int:
            out.append({"__obj__": check_oid(part)})
        elif type(part) is list and len(part) in (1, 2) and type(part[0]) is int:
            ref = {"__obj__": check_oid(part[0])}
            if len(part) == 1:
                out.append({OBJ: ref, CAPITAL: True})
            elif type(part[1]) is str:
                out.append({OBJ: ref, WORDS: part[1]})
            else:
                raise InvalidArgument(f"a link's words, held, are a str, not {type(part[1]).__name__}")
        else:
            raise InvalidArgument(
                "a Text's part, held, is a str, an object's number, [number] or [number, words], "
                f"not {type(part).__name__}"
            )
    return out


def _held(parts: list) -> list:
    """Encode validated ``Text`` parts into compact prelude form (inverse of ``_unheld``)."""
    out: list = []
    for part in parts:
        if isinstance(part, str):
            out.append(part)
        elif OBJ in part:
            n = part[OBJ]["__obj__"]
            out.append([n] if CAPITAL in part else [n, part[WORDS]])
        else:
            out.append(part["__obj__"])
    return out


def _part_id(part: Any) -> int:
    """Return the integer object ID referenced by a non-string ``Text`` part."""
    return part[OBJ]["__obj__"] if OBJ in part else part["__obj__"]


def _shows_words(part: Any) -> bool:
    """Return whether ``part`` is a labeled link with non-blank display text."""
    return isinstance(part, dict) and WORDS in part and bool(one_line(part[WORDS]).strip())


def _capital(name: str, part: Any) -> str:
    """Capitalize the first character of ``name`` if ``part`` requests capitalization."""
    return name[:1].upper() + name[1:] if isinstance(part, dict) and part.get(CAPITAL) is True else name


def _flat(part: Any) -> Any:
    """Flatten strings and link labels in ``part`` to a single line."""
    if isinstance(part, str):
        return one_line(part)
    if isinstance(part, dict) and WORDS in part:
        return {OBJ: part[OBJ], WORDS: one_line(part[WORDS])}
    return part


def _plain(told: list) -> str:
    """Render resolved ``Text`` parts to a plain string using each part's link text or name."""
    return "".join(p if isinstance(p, str) else p.get(WORDS, p["name"]) for p in told)


def _cut_told(told: list) -> list:
    """Truncate rendered ``Text`` parts to ``LINE_MOST`` per line and ``BLOCK_MOST`` overall.

    Appends ``CUT`` at each truncation point and drops any object part that would be split across
    the boundary so object names are never shown half-cut.
    """
    lined = _cut_at(told, LINE_MOST, by_line=True)
    return _cut_at(lined, BLOCK_MOST, by_line=False) if len(_plain(lined)) > BLOCK_MOST else lined


def _cut_at(told: list, most: int, *, by_line: bool) -> list:
    """Truncate ``told`` to ``most`` characters (per line when ``by_line`` is true), appending ``CUT``."""
    out: list = []
    length, cutting = 0, False
    for part in told:
        pieces = part.split("\n") if isinstance(part, str) and by_line else [part]
        for i, piece in enumerate(pieces):
            if i:  # Start a fresh line after each newline.
                _put(out, "\n")
                length, cutting = 0, False
            if cutting:
                continue
            shown = piece if isinstance(piece, str) else piece.get(WORDS, piece["name"])
            if length + len(shown) <= most:
                if isinstance(piece, str):
                    _put(out, piece)
                else:
                    out.append(piece)
                length += len(shown)
                continue
            _put(out, (piece[: most - length] if isinstance(piece, str) else "") + CUT)
            cutting = True
        if cutting and not by_line:
            break
    return out


def _shown_value(value: Any) -> str:
    """Format a non-``Text`` MOO value the same way ``str()`` formats it in the sandbox."""
    return value if isinstance(value, str) else _repr(value)


class _Parts(list):
    """Marker list for template field values inserted as structured ``Text`` parts."""


_UNFILLED = object()  # Sentinel for missing template fields (see fill_parts).


def fill_parts(template: str, given: Mapping[str, Any]) -> list:
    """Substitute ``{field}`` placeholders in ``template`` from ``given``, returning ``Text`` parts.

    Objects and ``Text`` values are inserted as structured parts; lowercase keys automatically
    provide capitalized variants (e.g. ``{Thing}``); other values are formatted with ``str.format``
    and flattened to one line. Missing or unformattable fields stay literal, and templates with
    width/precision numbers over 200 are returned unchanged. Values in ``given`` are never parsed
    as format templates.
    """
    if _too_wide(template):
        return [template]
    fields: dict[str, Any] = {}
    for key, value in given.items():
        if is_objref(value):
            fields[key] = _Parts([value])
        elif is_text(value):
            fields[key] = _Parts(value[TEXT_KEY])
        else:
            fields[key] = one_line(value) if isinstance(value, str) else value
    for key in list(fields):
        big = key[:1].upper() + key[1:]
        if key[:1].islower() and big not in fields:
            capital = _capitalised(fields[key])
            if capital is not None:
                fields[big] = capital
    out: list = []
    i = 0
    while i < len(template):  # Parse one field at a time, mirroring the prelude's _fill_each.
        opens, closes = template.find("{", i), template.find("}", i)
        if opens < 0 and closes < 0:
            _put(out, template[i:])
            break
        if opens < 0 or 0 <= closes < opens:
            _put(out, template[i : closes + 1])
            i = closes + 2 if template[closes + 1 : closes + 2] == "}" else closes + 1
            continue
        _put(out, template[i:opens])
        if template[opens + 1 : opens + 2] == "{":
            _put(out, "{")
            i = opens + 2
            continue
        end = template.find("}", opens)
        if end < 0:
            _put(out, template[opens:])
            break
        for part in _filled(template[opens : end + 1], fields):
            _put(out, part)
        i = end + 1
    return out


def _filled(field: str, fields: Mapping[str, Any]) -> list:
    """Resolve a single ``{field}`` placeholder from ``fields``, or return it unchanged on failure.

    Structured ``_Parts`` values are only substituted when the placeholder has no format spec or
    conversion; otherwise the placeholder is left literal.
    """
    inner = field[1:-1]
    key = inner
    for mark in "!:.[":
        at = key.find(mark)
        if at >= 0:
            key = key[:at]
    value = fields.get(key, _UNFILLED)
    if value is _UNFILLED:
        return [field]
    if isinstance(value, _Parts):
        return list(value) if inner == key else [field]
    try:
        return [field.format(**{key: _repr(value) if isinstance(value, (list, dict)) else value})]
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return [field]


def _capitalised(value: Any) -> Any:
    """Return a capitalized variant of ``value`` for ``{Field}`` placeholders, or ``None`` if N/A."""
    if isinstance(value, str):
        return value[:1].upper() + value[1:]
    if not isinstance(value, _Parts) or not value:
        return None
    first, rest = value[0], list(value[1:])
    if isinstance(first, str):
        return _Parts([first[:1].upper() + first[1:], *rest])
    if is_objref(first):
        return _Parts([{OBJ: first, CAPITAL: True}, *rest])
    if WORDS in first:
        return _Parts([{OBJ: first[OBJ], WORDS: first[WORDS][:1].upper() + first[WORDS][1:]}, *rest])
    return _Parts([first, *rest])  # Already capitalized.


def _too_wide(template: str) -> bool:
    """Return whether any placeholder in ``template`` contains a number over 200 or nested braces."""
    inside, number, i = False, 0, 0
    while i < len(template):
        c = template[i]
        if not inside:
            if c == "{":
                if template[i + 1 : i + 2] == "{":
                    i += 1
                else:
                    inside, number = True, 0
        elif c == "{":
            return True
        elif c == "}":
            inside = False
        elif c in "0123456789":
            number = number * 10 + int(c)
            if number > 200:
                return True
        else:
            number = 0
        i += 1
    return False


class TextMixin(_Base):
    def _name_of(self, frame: Frame, oid: Any) -> str | Generator[Any, Any, str]:
        """Return ``oid``'s display name for ``frame.player``.

        Uses the stored DB name unless an ancestor below root overrides ``get_display_name``, in
        which case that hook runs at most once per player per run (cached in ``_named``).
        """
        oid = _oid(oid)
        self.db.obj(oid)
        name = self._name_now(frame.player, oid)
        return self._ask_name(frame.player, oid) if name is None else name

    def _name_now(self, player: int, oid: int) -> str | None:
        """Return ``oid``'s display name for ``player`` if no verb call is needed, else ``None``.

        Returns the stored DB name when ``oid`` does not override ``get_display_name`` (clearing any
        prior remembered shown name), or a cached hook result from earlier in the current run.
        """
        if not self._names_itself(oid):
            self._remember_shown(player, oid, None)
            return self._name_written(oid)
        if self.db.version != self._named_at:
            self._fresh_names()
        by_player = self._named.get(oid)
        kept = None if by_player is None else by_player.get(player)
        if kept is None:
            return None
        name, shown = kept
        self._remember_shown(player, oid, shown)
        return name

    def _ask_name(self, player: int, oid: int) -> Generator[Any, Any, str]:
        """Call ``oid.get_display_name()`` for ``player`` and cache its result for the current run.

        If the hook returns a string, flatten it to one line and record it as the last name shown
        to ``player``. On non-string return or error (other than ``Failure``, which re-raises), fall
        back to the stored DB name and clear any previously shown name.
        """
        self._calling_as = player
        try:
            shown = yield ("call", oid, NAME_HOOK, [], {})
        except HostError as e:  # Hook raised or caller lacks permission to invoke it.
            self._keep_name(player, oid, self.db.name(oid), None)  # Cache fallback for this run.
            if e.exc_type == FAILURE:  # Propagate fail() to the caller like any verb call.
                raise
            return self.db.name(oid)
        finally:
            self._calling_as = None
        shown = one_line(shown) if isinstance(shown, str) else None
        name = self.db.name(oid) if shown is None else shown
        self._keep_name(player, oid, name, shown)
        return name

    def _keep_name(self, player: int, oid: int, name: str, shown: str | None) -> None:
        """Cache ``name`` for ``(oid, player)`` for this run and update the last shown name."""
        if self.db.version != self._named_at:
            self._fresh_names()  # Flush entries invalidated by writes inside the hook itself.
        self._named.setdefault(oid, {})[player] = (name, shown)
        self._remember_shown(player, oid, shown)

    def _fresh_names(self) -> None:
        """Evict per-run display-name cache entries for objects modified since ``_named_at``."""
        version = self.db.version
        if version == self._named_at:
            return
        if self._named:
            changes = self.db.changes_since(self._named_at)
            if changes is None:  # Change log unavailable; clear the cache conservatively.
                self._named.clear()
            else:
                for change in changes:
                    if change.obj is not None:
                        self._named.pop(change.obj, None)
        self._named_at = version

    # -- Rich Text operations -------------------------------------------------------------------

    def _text_make(self, frame: Frame, parts: Any, flat: Any) -> list | dict | Generator[Any, Any, Any]:
        """Construct a validated ``Text`` from ``parts``.

        When ``flat`` is false, return ``[parts, rendered_str]`` for ``frame.player`` (backing the
        prelude's ``Text()``). When ``flat`` is true (backing ``one_line()``), flatten all strings
        and link labels and return ``{"__text__": parts}`` without rendering names yet.
        """
        parts = self._text_in(parts, "a Text's parts", bool(flat))
        return {TEXT_KEY: parts} if flat else self._worded(frame.player, parts)

    def _text_words(self, frame: Frame, held: Any) -> str | Generator[Any, Any, Any]:
        """Render compact prelude ``Text`` parts ``held`` to a plain string for ``frame.player``.

        Decodes ``held`` via ``_unheld`` (avoiding raw objrefs crossing from the prelude), validates
        the parts, and resolves display names (running ``get_display_name`` hooks via a generator if
        needed). Players always use their stored DB name.
        """
        parts = self._text_in(_unheld(held), "a Text's parts")
        return _then(self._worded(frame.player, parts), lambda named: named[1])

    def _text_list(self, frame: Frame, words: Any, conjunction: Any) -> dict:
        """Join ``words`` with commas and ``conjunction`` into an unrendered ``{"__text__": parts}``."""
        if not isinstance(words, list):
            raise InvalidArgument(f"english_list() lists a list, not {type(words).__name__}")
        conjunction = _str(conjunction, "english_list()'s conjunction", self.sizes.max_name)
        parts: list = []
        for i, word in enumerate(words):
            if i:
                parts.append(", " if i < len(words) - 1 else f" {conjunction} ")
            parts.append(word if is_objref(word) or is_text(word) else _shown_value(word))
        return {TEXT_KEY: self._text_in(parts, "english_list()'s words")}

    def _text_fill(
        self, frame: Frame, template: Any, fields: Any, who: Any, named: Any
    ) -> list | dict | Generator[Any, Any, Any]:
        """Fill ``template`` with ``fields`` and optional subject ``who``, returning a ``Text``.

        Returns unrendered ``{"__text__": parts}`` when ``named`` is false, or ``[parts, words]``
        rendered for ``frame.player`` when ``named`` is true (used as a fallback by ``make_text()``
        and for pre-``_text_compose`` snapshots).
        """
        parts = self._filled(frame, template, fields, who)
        return self._worded(frame.player, parts) if named else {TEXT_KEY: parts}

    def _text_compose(
        self, frame: Frame, template: Any, fields: Any, held: Any, who: Any
    ) -> list | Generator[Any, Any, Any]:
        """Fill ``template`` with ``fields`` and compact ``held`` ``Text`` fields for ``make_text()``.

        ``held`` maps field names whose ``fields`` slot holds ``None`` to compact ``_unheld`` part
        lists so object references do not cross the sandbox boundary. Returns ``[held_parts, words]``
        rendered for ``frame.player``.
        """
        if not isinstance(held, dict):
            raise InvalidArgument(f"a Text's held fields are a dict, not {type(held).__name__}")
        texts = {key: {TEXT_KEY: _unheld(parts)} for key, parts in held.items()}
        if isinstance(fields, dict) and texts:
            if any(key not in fields or fields[key] is not None for key in texts):
                raise InvalidArgument("each held field of a Text has None in its place among its fields")
            fields = {key: texts.get(key, value) for key, value in fields.items()}
        parts = self._filled(frame, template, fields, who)
        return _then(self._worded(frame.player, parts), lambda named: [_held(named[0]), named[1]])

    def _filled(self, frame: Frame, template: Any, fields: Any, who: Any) -> list:
        """Validate ``template`` and ``fields``, inject ``who``'s name/pronouns, and fill parts."""
        template = _str(template, "a template", self.sizes.max_value)
        if not isinstance(fields, dict):
            raise InvalidArgument(f"a Text's fields are a dict, not {type(fields).__name__}")
        editing.check_value(fields, self.sizes.max_value, "a Text's fields")
        given: dict[str, Any] = {}
        if who is not None:
            given["name"] = who if is_objref(who) else _shown_value(who)
            given.update(zip(PRONOUN_FIELDS, self._pronouns_of(frame, who), strict=True))
        given.update(fields)
        return self._text_in(fill_parts(template, given), "a Text")

    def _pronouns_of(self, frame: Frame, who: Any) -> list[str]:
        """Return the five pronoun strings for ``who``, respecting ``frame``'s read permissions.

        Defaults to ``it`` when ``who`` has no ``pronouns`` property, or ``they`` if the value is
        invalid or unreadable by ``frame``.
        """
        value: Any = "it"
        if is_objref(who) and self.db.valid(who["__obj__"]):
            try:
                value = permissions.read_property(self.db, frame.meta["perms"], who["__obj__"], "pronouns")
            except PropertyNotFound:
                value = "it"
            except PermissionDenied:
                value = None
        return pronoun_words(value) or pronoun_words("they") or []

    def _text_in(self, value: Any, what: str, flat: bool = False) -> list:
        """Validate, flatten nested ``Text``s, and normalize ``value`` into a list of ``Text`` parts.

        Enforces ``Sizes.max_value``, coalesces adjacent strings, drops empty strings, and flattens
        newlines when ``flat`` is true. Raises ``InvalidArgument`` on invalid parts.
        """
        editing.check_value(value, self.sizes.max_value, what)
        out: list = []
        for item in value if isinstance(value, list) else [value]:
            # Fast path for plain strings and bare objrefs, which make up most Text parts.
            if type(item) is str:
                if item:
                    if out and type(out[-1]) is str:
                        out[-1] += item
                    else:
                        out.append(item)
                continue
            if type(item) is dict and len(item) == 1 and "__obj__" in item:
                out.append(item)
                continue
            for part in item[TEXT_KEY] if is_text(item) else [_part_of(item, what)]:
                _put(out, part)
        if flat:
            out = _joined([_flat(part) for part in out])
        return out

    def _worded(self, player: int, parts: list) -> list | Generator[Any, Any, list]:
        """Return ``[parts, rendered_str]`` for ``player``, running ``get_display_name`` if needed."""
        names, need, _kinds = self._naming(player, parts, links=False)
        if not need:
            return [parts, self._words(parts, names)]
        return self._worded_later(player, parts, names, need)

    def _worded_later(
        self, player: int, parts: list, names: dict, need: list[int]
    ) -> Generator[Any, Any, list]:
        names.update((yield from self._ask_names(player, need)))
        return [parts, self._words(parts, names)]

    def _words(self, parts: list, names: dict[int, str]) -> str:
        """Render ``parts`` to a plain string using pre-resolved ``names`` in a single pass."""
        db = self.db
        out: list[str] = []
        for part in parts:
            if type(part) is str:
                out.append(part)
                continue
            oid = part[OBJ]["__obj__"] if OBJ in part else part["__obj__"]
            if not db.valid(oid):  # Recycled/invalid object falls back to its #oid.
                out.append(f"#{oid}")
                continue
            words = one_line(part[WORDS]) if WORDS in part else ""
            if words.strip():
                out.append(words)
                continue
            name = names[oid] if oid in names else self._name_written(oid)
            out.append(_capital(name, part))
        return "".join(out)

    def _told_text(
        self, player: int, parts: list
    ) -> tuple[list, str] | Generator[Any, Any, tuple[list, str]]:
        """Render ``parts`` for delivery to ``player``, returning ``(wire_parts, plain_text)``.

        Valid object parts become ``{"id", "name", "kind"}`` (with optional ``"words"`` for labeled
        links); recycled objects become ``"#<id>"`` strings. Returns a generator when any
        ``get_display_name`` hook must run.
        """
        names, need, kinds = self._naming(player, parts, links=True)
        if not need:
            told = self._wired(parts, names, kinds)
            return told, _plain(told)
        return self._told_later(player, parts, names, need, kinds)

    def _told_later(
        self, player: int, parts: list, names: dict, need: list[int], kinds: dict[int, str]
    ) -> Generator[Any, Any, tuple[list, str]]:
        names.update((yield from self._ask_names(player, need)))
        told = self._wired(parts, names, kinds)
        return told, _plain(told)

    def _naming(
        self, player: int, parts: list, *, links: bool
    ) -> tuple[dict[int, str], list[int], dict[int, str]]:
        """Collect immediately available names, hook-needing IDs, and object kinds for ``parts``.

        Skips invalid objects and, when ``links`` is false, labeled links whose own text is shown.
        Players always use their stored DB name (never ``get_display_name``) so player links cannot
        spoof another identity.
        """
        names: dict[int, str] = {}
        need: list[int] = []
        kinds: dict[int, str] = {}
        db = self.db
        protos = self._kind_protos()
        known, self_named = self._facts()  # Cached per DB version; nothing in this loop mutates DB.
        written = self._written
        for part in parts:
            if type(part) is str or (not links and _shows_words(part)):
                continue
            oid = part[OBJ]["__obj__"] if OBJ in part else part["__obj__"]
            if oid in kinds or not db.valid(oid):
                continue
            kind = known.get(oid)
            kinds[oid] = kind = self._kind(oid, protos) if kind is None else kind
            if kind == PLAYER_KIND or self_named.get(oid) is False:
                # Use the stored DB name for players and objects without a display-name override.
                if kind != PLAYER_KIND:
                    kept = self._shown.get(player)
                    if kept:
                        kept.pop(oid, None)
                name = written.get(oid)
                names[oid] = written[oid] = db.name(oid) if name is None else name
                continue
            name = self._name_now(player, oid)
            if name is None:
                need.append(oid)
            else:
                names[oid] = name
        return names, need, kinds

    def _ask_names(self, player: int, oids: list[int]) -> Generator[Any, Any, dict[int, str]]:
        """Resolve display names for ``oids`` via ``get_display_name``, reusing any cached results."""
        names: dict[int, str] = {}
        for oid in oids:
            name = self._name_now(player, oid) if self.db.valid(oid) else None
            names[oid] = (yield from self._ask_name(player, oid)) if name is None else name
        return names

    def _wired(self, parts: list, names: dict[int, str], kinds: dict[int, str] | None) -> list:
        """Resolve ``parts`` using ``names`` into wire objects (when ``kinds`` is given) or plain strings.

        Invalid objects become ``"#<id>"``, capitalization flags are applied, and labeled links use
        their single-line label (falling back to the object name if blank).
        """
        db = self.db
        out: list = []
        for part in parts:
            if isinstance(part, str):
                _put(out, part)
                continue
            if (
                kinds is not None
                and len(part) == 1
                and part["__obj__"] in kinds
                and db.valid(part["__obj__"])
            ):
                # Fast path for bare object references with no flags.
                oid = part["__obj__"]
                out.append(
                    {
                        "id": oid,
                        "name": names[oid] if oid in names else self._name_written(oid),
                        "kind": kinds[oid],
                    }
                )
                continue
            oid = _part_id(part)
            if not db.valid(oid):  # Recycled/invalid object falls back to its #oid.
                _put(out, f"#{oid}")
                continue
            words = one_line(part[WORDS]) if _shows_words(part) else ""
            if words and kinds is None:
                _put(out, words)
                continue
            name = names[oid] if oid in names else self._name_written(oid)
            if kinds is None:
                _put(out, _capital(name, part))
                continue
            kind = kinds[oid] if oid in kinds else self._kind(oid, self._kind_protos())
            told = {"id": oid, "name": name if words else _capital(name, part), "kind": kind}
            if words:
                told[WORDS] = words
            out.append(told)
        return out

    def _kind(self, oid: int, protos: tuple[int | None, int | None, int | None]) -> str:
        """Classify ``oid`` as ``player``, ``exit``, ``room``, or ``thing`` from its prototype chain.

        Determined purely by ancestry against ``protos`` (and self-ownership for players), never by
        verbs, so non-player objects cannot masquerade as players.
        """
        kinds = self._facts()[0]
        if oid in kinds:
            return kinds[oid]
        player, exit, room = protos
        chain = set(self.db.ancestors(oid))
        if player in chain and self.db.obj(oid)["owner"] == oid:
            kind = PLAYER_KIND
        elif exit in chain:
            kind = EXIT_KIND
        else:
            kind = ROOM_KIND if room in chain else THING_KIND
        kinds[oid] = kind
        return kind

    def _facts(self) -> tuple[dict[int, str], dict[int, bool]]:
        """Return DB-version-cached ``(kinds, self_named)`` dicts, clearing caches on any DB write."""
        if self._facts_at != self.db.version:
            self._facts_at = self.db.version
            self._kinds.clear()
            self._self_named.clear()
            self._written.clear()
        return self._kinds, self._self_named

    def _name_written(self, oid: int) -> str:
        """Return ``oid``'s single-line stored DB name, cached for the current DB version."""
        self._facts()
        name = self._written.get(oid)
        if name is None:
            name = self._written[oid] = self.db.name(oid)
        return name

    def _kind_protos(self) -> tuple[int | None, int | None, int | None]:
        """Return cached ``(player, exit, room)`` prototype IDs from ``sys``, refreshed on DB writes."""
        db = self.db
        if self._protos is not None and self._protos[0] == db.version:
            return self._protos[1]
        found: tuple[int | None, int | None, int | None] = (None, None, None)
        if db.valid(SYS):
            player, exit, room = (_ref_id(db.get_value(SYS, key)) for key in ("player", "exit", "room"))
            found = (player, exit, room)
        self._protos = (db.version, found)
        return found

    def _names_itself(self, oid: int) -> bool:
        """Return whether ``oid`` inherits a ``get_display_name`` override below the root object."""
        db = self.db
        known = self._facts()[1]
        if oid in known:
            return known[oid]
        try:
            definer, _record = db.find_verb(oid, NAME_HOOK)
        except (VerbNotFound, InvalidObject):  # No get_display_name anywhere on the chain (e.g. sys).
            found = False
        else:
            found = db.obj(definer)["parent"] is not None
        known[oid] = found
        return found

    def _shown_name(self, player: int, oid: int) -> Generator[Any, Any, str]:
        """Invoke ``oid.get_display_name()`` and record the result as the last name shown to ``player``.

        Falls back to the stored DB name on non-string return or error (clearing the previously
        shown name), while re-raising ``Failure``.
        """
        try:
            shown = yield ("call", oid, NAME_HOOK, [], {})
        except HostError as e:  # Hook raised or caller lacks permission to invoke it.
            self._remember_shown(player, oid, None)  # Clear any previously shown name.
            if e.exc_type == FAILURE:  # Propagate fail() to the caller like any verb call.
                raise
            return self.db.name(oid)
        shown = one_line(shown) if isinstance(shown, str) else shown
        self._remember_shown(player, oid, shown)
        return shown if isinstance(shown, str) else self.db.name(oid)

    def _match_things(self, frame: Frame, text: Any, things: Any) -> list[dict]:
        """Match ``text`` against ``things`` using command-slot matching rules without running verbs.

        Respects the calling frame's property read permissions. Remembered display names and
        pronoun recall apply only when the frame runs with the player's own or wizard permissions;
        disambiguation choices from the current command line apply only when ``frame.player`` is
        the task's player. Invalid object IDs never match.
        """
        return [objref(t) for t in self._matched(frame, text, things, "match_things()")[0]]

    def _matched(
        self, frame: Frame, text: Any, things: Any, what: str
    ) -> tuple[list[int], Callable[[int], str | None]]:
        """Run ``match_among`` for ``match_things()``/``which()`` and return ``(matched_ids, name_fn)``.

        ``name_fn`` returns each candidate's readable display or DB name (or ``None`` if unreadable).
        """
        text = _str(text, f"{what}'s text", self.sizes.max_line)
        if not isinstance(things, list):
            raise InvalidArgument(f"{what} takes a list of objects, not {type(things).__name__}")
        ids = [_oid(t) for t in things]
        db, perms, task = self.db, frame.meta["perms"], self._task
        shown: Mapping[int, str] = NO_NAMES
        pronouns: Mapping[str, Any] = NO_PRONOUNS
        chosen: Mapping[str, int] = NO_CHOICES
        player = frame.player if task is not None else None
        if task is not None and player is not None and (perms == player or db.is_wizard(perms)):
            shown = self._shown.get(player, NO_NAMES)
            recall = self._recall.get(player)
            pronouns = recall.pronouns if recall is not None else NO_PRONOUNS
            if player == task.player:  # Line choices belong only to the player who typed the line.
                line_chosen = task.frames[0].meta.get(CHOSEN_META) if task.frames else None
                chosen = line_chosen if isinstance(line_chosen, dict) else NO_CHOICES

        def read(oid: int, name: str) -> Any:
            try:
                return permissions.read_property(db, perms, oid, name)
            except (PermissionDenied, PropertyNotFound):
                return None

        def named(oid: int) -> str | None:
            name = shown.get(oid)
            name = name if isinstance(name, str) and name.strip() else read(oid, "name")
            return one_line(name) if isinstance(name, str) and name.strip() else None

        if player is None or not db.valid(player):
            return [], named
        found = match_among(db, player, text, ids, shown=shown, pronouns=pronouns, chosen=chosen, read=read)
        return found, named

    def _which(self, frame: Frame, text: Any, things: Any) -> dict | None:
        """Resolve ``text`` to a single object from ``things``, or ``None`` if nothing matches.

        On multiple matches, suspend and prompt the task's player to disambiguate (like ``ask()``).
        If prompting is not allowed (outside a command task, inside an event handler, or in a verb
        not acting for the task's player), raise ``Failure`` with the disambiguation question.
        """
        found, named = self._matched(frame, text, things, "which()")
        found = list(dict.fromkeys(found))  # Deduplicate candidates while preserving order.
        if len(found) < 2:
            return objref(found[0]) if found else None
        called = {t: named(t) for t in found}
        names = [f"{called[t]} (#{t})" if called[t] is not None else f"#{t}" for t in found]
        words = quoted(" ".join(text.split()))  # Strip leading article to match parser prompts.
        question = f'Which "{words}" do you mean: {", ".join(names[:-1])} or {names[-1]}?'
        question = _cut(question, self.sizes.max_notify)
        db, perms, task = self.db, frame.meta["perms"], self._task
        line = task.frames[0].meta.get(LINE_META) if task is not None and task.frames else None
        known = task is not None and (perms == task.player or db.is_wizard(perms))
        for_player = (
            task is not None and frame.player == task.player and (known or frame.caller == task.player)
        )  # Frame acts for the commanding player (same rule as GUARD).
        if task is None or self._handling or line is None or not for_player:
            raise HostError(FAILURE, question)
        if self.prompt_for(task.player) is not None:  # Reject concurrent prompts with Failure.
            raise HostError(FAILURE, f"{db.name(task.player)} is being asked something already.")
        self._check_quota(perms)  # Suspended tasks count against the caller's quota.
        asker = frame.this
        owner = db.owner(asker) if db.valid(asker) else None
        asked = {"words": question_key(text), "things": found, "known": known}
        self._asking = {
            "player": task.player,
            "text": question,
            "from": asker,
            "owner": owner,
            "which": asked,
        }
        offered = _choices(found, lambda t: called[t] or f"#{t}")  # Match the labels in the question.
        if offered is not None:
            self._asking[CHOICES] = offered
        raise SuspendTask(ASK_TIMEOUT)

    def _in_reach(self, frame: Frame, who: Any, thing: Any) -> bool:
        """Return whether ``thing`` is reachable by ``who`` using the command parser's reach rules.

        Available to any verb because locations, room exits, and container visibility are public
        and no verbs are invoked. Returns ``False`` if ``who`` is invalid.
        """
        who, thing = _oid(who), _oid(thing)
        return self.db.valid(who) and in_reach(self.db, who, thing)
