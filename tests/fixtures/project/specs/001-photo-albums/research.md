# Research: Photo Albums

## Frontend framework

- Decision: React 19 with Vite
- Rationale: Team familiarity and fast dev server; drag-and-drop libraries are mature.
- Alternatives considered: Vue 3, SvelteKit

## API framework

**Decision**: FastAPI with SQLAlchemy 2.0
**Rationale**: Async endpoints with typed request models; OpenAPI generated
automatically from the code.
**Alternatives considered**: Django REST Framework, Flask

## Album storage

- Decision: PostgreSQL with Alembic migrations
- Rationale: Relational ordering queries and transactional reordering.
- Alternatives considered: SQLite (no concurrent writers)
