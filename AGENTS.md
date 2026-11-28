# AGENTS.md

Project-level guidance for Codex sessions and other coding agents working in this repository.

## Before editing
- Inspect the existing code and structure before making changes. Respect the layout under `backend/`, `frontend/`, `docs/`, and `scripts/`.
- Read any nested `AGENTS.md` files in directories you touch; they take precedence for that scope.
- Never overwrite or delete existing files unless you understand their purpose and the change is intentional.

## Destructive changes
- Avoid destructive operations such as force-pushing, deleting data/files, or dropping resources.
- Prefer reversible, non-destructive changes.

## Architectural decisions
- Explain significant architectural decisions in commits, PRs, or discussion rather than burying them in code.
- Document the rationale when adding new dependencies or services.
- Do not add application code, AI functionality, or database schemas beyond what the current task requires.

## Verification
- Verify changes before claiming completion: run available tests, linters, and builds.
- Report exactly what was verified and be honest about anything that was not.

## Secrets and commits
- Never commit secrets, tokens, API keys, or real `.env` files. Use `.env.example` placeholders.
- Keep commits focused and atomic.