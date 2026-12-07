"""Bundled optional prototype packages shipped alongside the core library.

Packages (`containers`, `doors`, `notes`, `details`, `poses`, `examples`) are
installed into new worlds by default and tracked independently for upgrades via
`moot.core.prototype.Package` and `moot.world.packages`.
"""

from moot.bundled import containers, details, doors, examples, notes, poses
from moot.core.prototype import Package

# Installed in dependency order when creating a new world.
BUNDLED: tuple[Package, ...] = (
    containers.PACKAGE,
    notes.PACKAGE,
    doors.PACKAGE,
    poses.PACKAGE,
    examples.PACKAGE,
    details.PACKAGE,
)

# Maps each bundled prototype sys name to its package key (e.g., "container" -> "containers").
PROVIDERS: dict[str, str] = {proto.key: package.key for package in BUNDLED for proto in package.prototypes}


def named(key: str) -> Package:
    """Return the bundled package with the given key, or raise KeyError."""
    for package in BUNDLED:
        if package.key == key:
            return package
    raise KeyError(key)
