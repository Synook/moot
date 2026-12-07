"""Core world library installed into every fresh Moot world.

Main entrypoints:
- ``build_world(db)`` installs ``sys`` (``#0``), ``root`` (``#1``), rooms, exits,
  things, players, and grant-attached command sets (``CORE_VERSION = 32``).
- ``make_player(db, name)`` creates a player object in the starting room.
- ``moot.core.world.core_package()`` builds the declarative package dict used for
  fresh installs and fingerprint-tracked upgrades (``moot.core.upgrade``).

See ``docs/architecture/world-model.md`` for design invariants.
"""

from moot.core.world import build_world, make_player

__all__ = ["build_world", "make_player"]
