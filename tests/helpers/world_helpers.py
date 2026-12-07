"""Shared test helpers for world and host-function tests."""

from __future__ import annotations

from conftest import ALICE, ROOT, WIZARD

from moot.runtime import objref


def lines_for(server, who):
    return [line for p, line in server.drain() if p == who]


# Runs each attempt callback and records 'ok' or the raised exception summary.
ATTEMPTS = """
def attempt(*args):
    out = []
    for i, attempt in enumerate(attempts(*args)):
        try:
            attempt()
            out.append('ok')
        except Exception as e:
            out.append(type(e).__name__ + ': ' + str(e)[:120])
    return out
"""


def attempts(db, oid, body: str, owner: int = ALICE) -> str:
    """Install an ``attempt`` verb on ``oid`` that runs each lambda listed in ``body``."""
    source = ATTEMPTS + "\ndef attempts(*args):\n    return [\n" + body + "\n    ]\n"
    db.add_verb(oid, "attempt", source, owner=owner)
    return "attempt"


def place(db, name, owner, where=None):
    oid = db.create(ROOT, owner=owner)
    db.add_prop(oid, "name", name, owner=owner)
    if where is not None:
        db.objects[oid]["props"]["location"] = {"value": objref(where), "owner": WIZARD, "perms": "r"}
        db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(oid)])
    return oid
