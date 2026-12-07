.PHONY: sync test lint format typecheck check web-install web-test web-lint web-build web-e2e

sync:
	uv sync --group dev

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .

typecheck:
	uv run pyright

web-install:
	cd web && npm ci

web-test:
	cd web && npm test

web-lint:
	cd web && npm run lint

web-build:
	cd web && npm run build

web-e2e:
	cd web && npm run e2e

check: lint typecheck test web-lint web-test web-build
