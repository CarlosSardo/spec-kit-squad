# Photo Albums Constitution

## Core Principles

### I. Test-First (NON-NEGOTIABLE)

Every user story starts with a failing test: pytest for the API, Playwright for
end-to-end flows. Red-Green-Refactor is enforced in review.
Rationale: regressions in photo ordering are invisible until users lose work.

### II. Security by Default

Secrets live in environment variables or Key Vault, never in the repository.
All endpoints require authentication; uploads are validated against OWASP guidance.
Rationale: albums contain personal photos (PII).

### III. Accessible UI

The web UI meets WCAG 2.1 AA; every interactive element is keyboard reachable.

### [PRINCIPLE_4_NAME]

[PRINCIPLE_4_DESCRIPTION]

## Governance

Amendments require a documented decision and a version bump.

**Version**: 1.0.0 | **Ratified**: 2025-01-15 | **Last Amended**: 2025-01-15
