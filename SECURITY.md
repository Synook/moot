# Security Policy

## Threat Model

Moot lets untrusted players write and run Python verbs inside a persistent shared world. The security boundary consists of:

1. **The Monty sandbox** (`pydantic-monty`): player verbs never execute directly in CPython and are bounded by per-task memory, time, and suspension limits.
2. **Host functions and permission checks** (`moot/world/`): player code can only read or mutate world state through host functions, which validate all arguments and check object/property/verb permissions at the moment of use.
3. **The gateway and authentication layer** (`moot/gateway/`): session cookies, WebSocket origin checks, OIDC/passkey authentication, and rate limits.

Bugs that allow sandbox escape, privilege escalation across object owners, bypassing resource limits or quotas, unauthorized access to accounts/sessions, or cross-site scripting in the browser client are high-priority security vulnerabilities.

## Reporting a Vulnerability

Please report security vulnerabilities privately through **GitHub Private Vulnerability Reporting**:

- Go to the **Security** tab of `https://github.com/Synook/moot` and select **Report a vulnerability**.

Do **not** open a public GitHub issue for security bugs.

When reporting, please include:
- A clear description of the vulnerability and its impact.
- Reproduction steps, verb code, or a minimal proof of concept.
- Affected Moot version or commit.

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.
