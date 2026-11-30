# AGENTS.md

Project-level guidance for Codex sessions and other coding agents working in this repository.

## Before editing
- Always inspect existing code and structure before modifying anything. Respect the layout under `backend/`, `frontend/`, `docs/`, and `scripts/`.
- Read any nested `AGENTS.md` files in directories you touch; they take precedence for that scope.
- Work incrementally: make small, focused changes and verify each step before moving on.

## Safety
- Never delete or overwrite user data without explicit permission.
- Avoid destructive operations such as force-pushing, deleting data, or dropping resources.
- Avoid unnecessary complexity and premature abstractions.

## Architecture
- Explain important architectural decisions briefly, in commits, PRs, or discussion, rather than burying them in code.
- Ask before making major architectural changes or adding new dependencies or services.
- Document the rationale for anything that changes how the system is structured.

## Organization
- Keep backend, frontend, and documentation organized in their respective folders.
- Do not implement features outside the current task scope.

## Secrets
- Use environment variables for secrets. Never hardcode or commit tokens, API keys, or real `.env` files. Use `.env.example` placeholders.

## Verification
- Validate and test changes before claiming they are complete: run available tests, linters, and builds.
- Report exactly what was verified and be honest about anything that was not.
- Keep commits focused and atomic.