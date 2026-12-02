---
description: "Task list for Photo Albums"
---

# Tasks: Photo Albums

**Input**: Design documents from `/specs/001-photo-albums/`
**Prerequisites**: plan.md (required), spec.md, research.md, data-model.md, contracts/

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g., US1, US2, US3)

<!--
  ============================================================================
  IMPORTANT: The tasks below are SAMPLE TASKS for illustration purposes only.
  - [ ] T999 [P] Sample task inside a comment that must be ignored in src/sample.py
  ============================================================================
-->

## Phase 1: Setup (Shared Infrastructure)

- [x] T001 Create project structure per implementation plan in backend/ and frontend/
- [ ] T002 [P] Initialize Vite + React project in frontend/package.json
- [ ] T003 [P] Initialize FastAPI project in backend/pyproject.toml

## Phase 2: Foundational (Blocking Prerequisites)

- [ ] T004 Create Alembic migration for albums and photos in backend/migrations/versions/001_albums.py
- [ ] T005 [P] Implement OAuth sign-in dependency in backend/src/auth/oauth.py
- [ ] T006 [P] Configure pytest fixtures in backend/tests/conftest.py

## Phase 3: User Story 1 - Organize photos into albums (Priority: P1) 🎯 MVP

### Tests for User Story 1

- [ ] T007 [P] [US1] Contract test for GET /api/albums in backend/tests/contract/test_albums.py
- [ ] T008 [P] [US1] Playwright test for album creation in frontend/tests/e2e/albums.spec.ts

### Implementation for User Story 1

- [ ] T009 [P] [US1] Create Album model in backend/src/models/album.py
- [ ] T010 [US1] Implement AlbumService in backend/src/services/album_service.py
- [ ] T011 [US1] Implement GET /api/albums endpoint in backend/src/api/albums.py
- [ ] T012 [P] [US1] Build AlbumGrid component in frontend/src/components/AlbumGrid.tsx

## Phase 4: User Story 2 - Reorder albums (Priority: P2)

- [x] T013 [US2] Add drag-and-drop reordering in frontend/src/pages/AlbumsPage.tsx
- [ ] T014 [US2] Persist album positions via PATCH /api/albums/{id}

## Phase 5: Polish & Cross-Cutting Concerns

- [ ] T015 [P] Document local setup in docs/quickstart.md
- [ ] T016 Review performance of thumbnail rendering
