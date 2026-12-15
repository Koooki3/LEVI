# Contributing / 贡献

Submit minimal, reproducible changes with real-dependency tests. Do not attach private data, credentials or raw robot captures to public issues.

```bash
export LEVI_WORKSPACE="$PWD/.state"
uv sync --locked --group dev --extra agent
uv run levi check && uv run levi docs check
uv run pytest --basetemp="$LEVI_WORKSPACE/tmp/build/levi-pytest"
bun run format && bun run validate
```

- Preserve Apache-2.0 attribution (`LICENSE`, `NOTICE`, `docs/UPSTREAM.md`, `THIRD_PARTY_NOTICES.md`).
- Keep bilingual docs (`docs/*.zh-CN.md`), locale catalogs (`src/i18n/`), and `CHANGELOG.md` in sync.
