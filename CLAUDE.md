# Claude Code Project Instructions — auren-api

@AGENTS.md

## Operating rules

- Read and follow this module's [`AGENTS.md`](AGENTS.md) and the canonical parent policy
  (`../../AGENTS.md` inside the parent checkout, or
  <https://github.com/ChamathDilshanC/auren/blob/main/AGENTS.md>). If the import is
  unavailable, open the files directly.
- Follow the source header, author/date and docstring standards for every changed file.
- Follow the branching, validation, documentation, commit, PR, safe-merge and branch
  preservation policies. No `Co-authored-by` or generated-by trailers.
- Run all four gates (`ruff check`, `ruff format --check`, `mypy`, `pytest`) with `uv run`
  before committing, and report their real results.
- If instructions conflict, investigate and report before proceeding.
