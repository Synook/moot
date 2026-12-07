"""Core command-set prototypes (building, programming, admin) and command restrictions."""

from moot.core.sets.admin import ADMIN
from moot.core.sets.building import BUILDING
from moot.core.sets.programming import PROGRAMMING
from moot.world.commands import WIZARD_COMMANDS

# -- the sets --------------------------------------------------------------------------------------

# Commands with extra access restrictions beyond their command set's grant, used by
# `help` and Tab completion to hide commands a player cannot run. Keys are
# "<sys_name>:<verb_name>". Values are a required grant name (`moot.world.permissions`),
# `"owner"` (object owner or wizard), `"nobody"` (hidden refusal-only stubs), or a
# per-pattern dict when a verb's patterns have different requirements. Verbs still
# enforce their own runtime checks; this table only controls visibility.
RESTRICTED: dict[str, str | dict[str, str]] = {
    **{f"{key}:{name}": "wizard" for key, name in WIZARD_COMMANDS},  # admin:make_wizard, and the rest
    "room:lock_room": "owner",
    "room:unlock_room": "owner",
    "room:allow": "owner",
    "room:disallow": "owner",
    "room:eject": "owner",
    "building:show_quota": {"@quota <person> is <n>": "admin", "@quota <person> schedules is <n>": "admin"},
    "thing:lock_thing": "owner",
    "thing:unlock_thing": "owner",
}


SETS = (BUILDING, PROGRAMMING, ADMIN)

__all__ = ["ADMIN", "BUILDING", "PROGRAMMING", "RESTRICTED", "SETS"]
