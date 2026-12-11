# Rules for AI coding agents

## Project
Akasha V2: FastAPI backend (backend/), React + Vite + TypeScript frontend (frontend/),
Neon Postgres + pgvector, Neon Managed Better Auth (GitHub sign-in, JWT verified in FastAPI).
The API must stay client-agnostic (a desktop app will reuse it later).

## Hard rules
- Every DB query goes through backend/app/repositories/ and requires user_id.
  Never query user data directly from route handlers.
- Never store raw diffs. Store summaries and embeddings only.
- Never copy the GitHub token out of neon_auth.account. Read it inside jobs only.
- User API keys (BYOK) are never stored or logged. They live in the browser and
  are sent per request.
- Embeddings are 768 dimensions. Do not change this.
- Config comes only from env vars via Pydantic Settings. Update .env.example
  whenever a setting is added.
- LLM output uses Pydantic structured output. Log every LLM call to llm_calls.
- Pin exact versions for LangChain and LangGraph. Do not upgrade them unasked.
- Schema changes go through Alembic migrations, one migration per logical change.

## Workflow
- Work on main, small logical commits (schema in its own commit).
- Ask before large refactors or adding dependencies.
- No CI/CD, extra branches or tooling until after V2 is deployed.
- Mark finished work in the tracker, not in this file.