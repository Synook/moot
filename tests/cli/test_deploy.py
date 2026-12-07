"""Tests for the container entrypoint script (``deploy/docker-entrypoint.sh``)."""

from __future__ import annotations

import shutil
import subprocess

import pytest
from conftest import REPO_ROOT

ENTRYPOINT = REPO_ROOT / "deploy" / "docker-entrypoint.sh"
pytestmark = pytest.mark.skipif(not shutil.which("sh"), reason="requires sh")


@pytest.fixture
def entrypoint(tmp_path):
    """Run ``docker-entrypoint.sh`` with stub ``id`` and ``python`` binaries."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"id": "echo 1000", "python": 'printf "%s\\n" "$@"'}.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    db = tmp_path / "world.sqlite"
    db.touch()

    def run(*args: str, status: int = 0, **env: str) -> list[str]:
        environ = {"PATH": f"{bin_dir}:/usr/bin:/bin", "MOOT_DB": str(db), **env}
        done = subprocess.run(
            ["sh", str(ENTRYPOINT), *args], env=environ, capture_output=True, text=True, timeout=30
        )
        assert done.returncode == status, done.stderr
        run.stderr = done.stderr
        return done.stdout.splitlines()

    run.bin = bin_dir
    run.serve = ["-m", "moot", "serve", "--db", str(db), "--host", "0.0.0.0", "--port", "8000"]
    return run


def test_entrypoint_passes_presence_grace_from_env_and_allows_cli_override(entrypoint):
    serve = entrypoint.serve
    assert entrypoint() == serve
    assert entrypoint(MOOT_PRESENCE_GRACE="30") == [*serve, "--presence-grace", "30"]
    assert entrypoint(MOOT_PRESENCE_GRACE="0") == [*serve, "--presence-grace", "0"]
    given = entrypoint("--presence-grace", "5", MOOT_PRESENCE_GRACE="30")
    assert given == [*serve, "--presence-grace", "30", "--presence-grace", "5"]


def test_entrypoint_passes_default_quotas_from_env_and_allows_cli_override(entrypoint):
    serve = entrypoint.serve
    assert entrypoint(MOOT_DEFAULT_SCHEDULES="3") == [*serve, "--default-schedules", "3"]
    both = entrypoint(MOOT_DEFAULT_QUOTA="5", MOOT_DEFAULT_SCHEDULES="0")
    assert both == [*serve, "--default-schedules", "0", "--default-quota", "5"]
    given = entrypoint("--default-schedules", "1", MOOT_DEFAULT_SCHEDULES="3")
    assert given == [*serve, "--default-schedules", "3", "--default-schedules", "1"]


def test_entrypoint_aborts_before_serving_when_upgrade_fails(entrypoint):
    refusal = "python -m moot upgrade: world.sqlite uses an older core"
    (entrypoint.bin / "python").write_text(
        f'#!/bin/sh\nif [ "$3" = upgrade ]; then echo "{refusal}" >&2; exit 1; fi\nprintf "%s\\n" "$@"\n'
    )
    for env in ({"MOOT_UPGRADE": "1"}, {"MOOT_UPGRADE_ONLY": "1"}):
        assert entrypoint(status=1, **env) == [], env
        assert entrypoint.stderr == refusal + "\n", env
    assert entrypoint() == entrypoint.serve
