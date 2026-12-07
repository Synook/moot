import pytest

from moot.runtime import UnsupportedValue, decode, is_objref, objref
from moot.runtime.values import MAX_NESTING


def test_objref():
    assert objref(3) == {"__obj__": 3}
    assert is_objref(objref(3))
    assert not is_objref({"__obj__": 3, "x": 1})
    assert not is_objref([3])


def test_decode_passes_json_and_turns_tuples_into_lists():
    v = {"a": (1, [2.5, None, True]), "b": "s", "r": objref(4)}
    assert decode(v) == {"a": [1, [2.5, None, True]], "b": "s", "r": objref(4)}


@pytest.mark.parametrize("v", [{1, 2}, b"x", {1: "a"}, objref("x"), objref(True), [object()]])
def test_decode_rejects_values_that_are_not_moo_values(v):
    with pytest.raises(UnsupportedValue):
        decode(v)


def test_decode_turns_sandbox_obj_into_references(pool):
    with pool.checkout() as s:
        out = s.feed_run(
            "class Obj:\n    def __init__(self, id):\n        self.id = id\n"
            "class Other:\n    pass\n"
            "[Obj(1), {'k': (Obj(2),)}, Other()]"
        )
    assert decode(out[:2]) == [objref(1), {"k": [objref(2)]}]
    with pytest.raises(UnsupportedValue, match="Other"):
        decode(out[2])


def nested(depth):
    value = []
    for _ in range(depth - 1):
        value = [value]
    return value


def test_decode_refuses_a_value_nested_too_deep_for_the_host():
    # Deeply nested values would overflow Python's recursion limit on the host during decoding.
    assert decode(nested(MAX_NESTING)) == nested(MAX_NESTING)
    for value in (nested(MAX_NESTING + 1), nested(100_000), {"a": nested(MAX_NESTING)}):
        with pytest.raises(UnsupportedValue, match="nested more than 100 deep"):
            decode(value)


def test_decode_refuses_an_object_id_too_large_to_be_one():
    assert decode(objref(2**63 - 1)) == objref(2**63 - 1)
    for oid in (2**63, -(2**63), 10**5000):
        with pytest.raises(UnsupportedValue, match="fit in 64 bits"):
            decode(objref(oid))
