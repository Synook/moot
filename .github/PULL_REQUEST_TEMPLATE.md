## Summary

<!-- Describe what this PR changes and why. -->

## Related Issue

<!-- Link any related issue, e.g. Closes #123 -->

## Checklist

- [ ] Added or updated tests covering the change
- [ ] Backend checks pass (`uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `uv run pytest -q`)
- [ ] Frontend checks pass, if `web/` was touched (`npm run lint`, `npm test`, `npm run build`)
- [ ] Updated docs if behavior, architecture, or host functions changed
- [ ] If player-facing text changed, verified it follows `docs/writing.md`
- [ ] If runtime, rewriter, or host permissions changed, reviewed security-boundary invariants
