# Changelog

All notable changes to Moot will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed
- Upgraded `pydantic-monty` from `1.3.0` to `1.7.0` (pipelined session setup, compact ~50% smaller snapshots with automatic `1.3.0` snapshot loading, interpreter and string fast paths, type-checker memory release on session reset, sandbox hardening, and `decimal`/`statistics` stdlib support).
- Upgraded build and CI Node.js target from 22 LTS to 26 LTS (`Dockerfile`, CI workflow, and `web/package.json`).
- Updated Python, web client, and GitHub Actions dependencies.

## [0.1.0] - 2026-12-06

### Added
- Initial open-source pre-release of Moot: a browser-based Python MOO powered by Monty (`pydantic-monty`), Starlette, SQLite, and a React + CodeMirror 6 client.
- Sandboxed verb runtime supporting suspend/resume snapshots, per-task resource limits, AST attribute rewriting, and real-time verb type checking and formatting.
- Core world library (rooms, exits, things, players, locks, permissions, inbox messaging, moderation, and command parser) plus optional bundled packages (`containers`, `doors`, `notes`, `details`, `poses`, `examples`).
- Authentication via passwords, WebAuthn passkeys, and OpenID Connect providers, plus invite links and terms/age-consent flows.
- Portable Docker image and Docker Compose + Caddy self-hosting stack.

[Unreleased]: https://github.com/Synook/moot/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Synook/moot/releases/tag/v0.1.0
