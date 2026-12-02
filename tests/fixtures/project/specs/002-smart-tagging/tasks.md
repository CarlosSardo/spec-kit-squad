# Tasks: Smart Tagging

**Input**: Design documents from `/specs/002-smart-tagging/`

## Phase 1: Setup

- [ ] T001 Create Bicep template for Container Apps and Azure OpenAI in infra/main.bicep
- [ ] T002 [P] Add deploy workflow in .github/workflows/deploy-tagging.yml
- [ ] T003 [P] Add worker Dockerfile in worker/Dockerfile

## Phase 2: User Story 1 - Automatic tags (Priority: P1)

- [ ] T004 [P] [US1] Unit test for tag suggestion in worker/tests/test_tagger.py
- [ ] T005 [US1] Implement prompt and embedding client in worker/src/ai/tagger.py
- [ ] T006 [US1] Expose tagging endpoint in worker/src/api/tags.py

## Phase 3: User Story 2 - Search by tag (Priority: P2)

- [ ] T007 [US2] Implement embedding similarity search in worker/src/ai/search.py

## Phase 4: Polish

- [ ] T008 [P] Write tagging guide in docs/tagging.md
- [ ] T009 [P] Update README.md with tagging setup
