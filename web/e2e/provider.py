"""Serve the test fake OIDC provider (``tests/helpers/fakeprovider.py``) for E2E smoke tests.

``uv run python web/e2e/provider.py --port N`` starts an OIDC provider on
``http://127.0.0.1:N`` that auto-approves ``/authorize`` for ``--subject``
(``--username``), prints ``{"issuer", "client_id", "client_secret"}`` as JSON,
and is intended for local/CI smoke tests only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "helpers"))

from fakeprovider import FakeProvider  # noqa: E402 -- test helper outside the package


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--subject", default="smoke-1", help="who signs in, there, for good")
    parser.add_argument("--username", default="Erin", help="what the provider calls them")
    args = parser.parse_args(argv)
    fake = FakeProvider(issuer=f"http://127.0.0.1:{args.port}")
    fake.next = {"sub": args.subject, "preferred_username": args.username}
    print(
        json.dumps({"issuer": fake.issuer, "client_id": fake.client_id, "client_secret": fake.client_secret}),
        flush=True,
    )
    uvicorn.run(fake.app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
