# Quickstart: Photo Albums

1. `docker compose up -d db` starts PostgreSQL.
2. `cd backend && uvicorn src.main:app --reload` starts the API.
3. `cd frontend && npm run dev` opens the album grid at <http://localhost:5173>.
4. `pytest backend/tests` and `npx playwright test` run the test suites.
