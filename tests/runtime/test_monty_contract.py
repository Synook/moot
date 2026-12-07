"""Behavioral contract tests for the pinned pydantic-monty version.

These tests verify the specific Monty interpreter, resource-limit, snapshot, and
type-checker semantics that Moot's runtime and verb typechecker depend on. Run
them whenever bumping the pinned ``pydantic-monty`` version.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time

import pytest
import pytest_asyncio
from pydantic_monty import (
    AsyncMonty,
    CollectString,
    MontyComplete,
    MontyRuntimeError,
    MontyTypingError,
)

BURN = """
import time
def burn(secs):
    start = time.process_time()
    while time.process_time() - start < secs:
        pass
"""
ELAPSED = {"process_time": "elapsed"}

COUNTED = """
n = 0
try:
    for i in range(COUNT):
        host(i)
        n += 1
except BaseException:
    n = -1
n
"""

GUARD_HEADER = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"


def _guarded(source: str) -> str:
    indented = "\n".join(("    " + line) if line else "" for line in source.splitlines())
    return GUARD_HEADER + indented + "\n"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def apool():
    async with AsyncMonty(max_processes=4) as pool:
        yield pool


async def _burn_then_suspend(pool, limits, secs: float, then: str) -> bytes:
    async with pool.checkout(limits=limits, os_policy=ELAPSED) as session:
        snap = await session.feed_start(BURN + f"burn({secs})\nsuspend()\n{then}\n")
        assert snap.function_name == "suspend"
        return snap.dump()


async def _run_to_timeout(pool, blob: bytes, limits) -> tuple[float, str]:
    async with pool.checkout(limits=limits) as session:
        snap = await session.load_snapshot(blob)
        start = time.perf_counter()
        with pytest.raises(MontyRuntimeError) as info:
            await snap.resume({"return_value": None})
        return time.perf_counter() - start, info.value.display("type-msg")


async def _drive(snap, limit: int | None = None) -> tuple[int, object]:
    answers = 0
    while not isinstance(snap, MontyComplete) and answers != limit:
        snap = await snap.resume({"return_value": None})
        answers += 1
    return answers, snap


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    ("restore_limit", "cap"),
    [
        (0.5, "500ms"),
        (2.0, "500ms"),
        (None, "500ms"),
        (0.25, "250ms"),
    ],
)
async def test_feed_time_carries_over_and_smaller_cap_wins(apool, restore_limit, cap):
    blob = await _burn_then_suspend(apool, {"max_feed_duration_secs": 0.5}, 0.2, "while True:\n    pass")
    limits = {} if restore_limit is None else {"max_feed_duration_secs": restore_limit}
    seconds, message = await _run_to_timeout(apool, blob, limits)
    assert re.fullmatch(rf"TimeoutError: feed time limit exceeded: .* > {cap}", message)
    assert seconds < (0.5 if cap == "500ms" else 0.25) - 0.1


@pytest.mark.asyncio(loop_scope="module")
async def test_turn_limit_restarts_on_host_answer_and_restore(apool):
    limits = {"max_turn_duration_secs": 0.25}
    code = BURN + "burn(0.15)\nhost()\nburn(0.15)\nsuspend()\nburn(0.15)\n'ok'"
    async with apool.checkout(limits=limits, os_policy=ELAPSED) as session:
        snap = await session.feed_start(code)
        snap = await snap.resume({"return_value": None})
        assert snap.function_name == "suspend"
        blob = snap.dump()
    async with apool.checkout(limits=limits, os_policy=ELAPSED) as session:
        snap = await session.load_snapshot(blob)
        snap = await snap.resume({"return_value": None})
    assert snap.output == "ok"


@pytest.mark.asyncio(loop_scope="module")
async def test_suspension_limit_default_raise_and_reset_on_restore(apool):
    async with apool.checkout(limits={"max_suspensions": None}) as session:
        snap = await session.feed_start(COUNTED.replace("COUNT", "1100"))
        _answered, snap = await _drive(snap, 999)
        assert snap.args == (999,)
        with pytest.raises(MontyRuntimeError, match=r"^RuntimeError: suspension limit 1000 exceeded$"):
            await snap.resume({"return_value": None})
        assert await session.feed_run("1 + 1") == 2

    async with apool.checkout(limits={"max_suspensions": 2000}) as session:
        _answered, snap = await _drive(await session.feed_start(COUNTED.replace("COUNT", "1100")))
    assert snap.output == 1100

    code = COUNTED.replace("COUNT", "1800")
    async with apool.checkout() as session:
        _answered, snap = await _drive(await session.feed_start(code), 900)
        blob = snap.dump()
    async with apool.checkout() as session:
        _answered, snap = await _drive(await session.load_snapshot(blob))
    assert snap.output == 1800


@pytest.mark.asyncio(loop_scope="module")
async def test_default_pool_size_and_blocking_checkout():
    held = []
    async with AsyncMonty(checkout_timeout=0.2) as pool:
        try:
            with pytest.raises(TimeoutError, match="no monty worker became available"):
                while True:
                    session = pool.checkout()
                    await session.__aenter__()
                    held.append(session)
        finally:
            for session in held:
                await session.__aexit__(None, None, None)
    expected = os.process_cpu_count() if hasattr(os, "process_cpu_count") else os.cpu_count()
    assert len(held) == expected

    async with AsyncMonty(max_processes=1) as pool:
        first = pool.checkout()
        await first.__aenter__()
        waiter = asyncio.ensure_future(pool.checkout().__aenter__())
        await asyncio.sleep(0.15)
        assert not waiter.done()
        await first.__aexit__(None, None, None)
        second = await asyncio.wait_for(waiter, 2)
        assert await second.feed_run("2 + 2") == 4
        await second.__aexit__(None, None, None)


def test_typecheck_json_diagnostics_and_code_point_columns(check_pool):
    with check_pool.checkout(type_check=True, type_check_format="json") as session:
        with pytest.raises(MontyTypingError) as info:
            session.feed_run('s = "\U0001d11e"; x: int = "a"\n')
    [diag] = json.loads(info.value.display())
    assert diag["code"] == "invalid-assignment"
    assert diag["location"] == {"row": 1, "column": 19}


def test_typecheck_gitlab_format_reports_severity(check_pool):
    source = "from typing import cast\ndef f(x: int) -> int:\n    y: str = 1\n    return cast(int, x)\n"
    with check_pool.checkout(type_check=True, type_check_format="gitlab") as session:
        with pytest.raises(MontyTypingError) as info:
            session.feed_run(_guarded(source))
    found = {d["check_name"]: d["severity"] for d in json.loads(info.value.display())}
    assert found == {"invalid-assignment": "major", "redundant-cast": "minor"}


def test_type_checking_guard_checks_without_running_and_rejects_unsupported_syntax(check_pool):
    out = CollectString()
    with check_pool.checkout(type_check=True, type_check_format="concise") as session:
        session.feed_run(_guarded("print('ran')\n"), print_callback=out)
        with pytest.raises(MontyTypingError):
            session.feed_run(_guarded("print('ran')\nx: int = 'a'\n"), print_callback=out)
    assert out.output == ""

    with check_pool.checkout(type_check=True) as session:
        with pytest.raises(MontyRuntimeError, match="does not yet support yield") as info:
            session.feed_run(_guarded("def gen():\n    x = 1\n    yield x\n"))
    [frame] = info.value.traceback()
    assert (frame.line - 2, frame.column - 4) == (3, 5)
