import pytest

ROUTING = """# Work Routing

## Routing Table

| Work Type | Route To | Examples |
|-----------|----------|----------|
| Manual row | lead | kept as-is |

Prose after the table.

## Issue Routing

| Label | Action | Who |
|-------|--------|-----|
| `squad` | Triage | Lead |
"""

ROWS = ["| APIs & services (Spec Kit) | backend | backend/** |"]


def test_upsert_inserts_inside_routing_table(engine):
    text, changed, err = engine.upsert_routing_block(ROUTING, ROWS)
    assert changed and err is None
    lines = text.splitlines()
    start = lines.index(f"| {engine.ROUTING_START} | | |")
    assert lines[start - 1] == "| Manual row | lead | kept as-is |"
    assert lines[start + 1] == ROWS[0]
    assert lines[start + 2] == f"| {engine.ROUTING_END} | | |"
    assert lines[start + 3] == ""  # table still ends before the prose
    # block is contiguous table rows (no bare comment lines that would split the table)
    assert all(line.startswith("|") for line in lines[start - 3:start + 3])
    assert text.count("Issue Routing") == 1 and text.endswith("| `squad` | Triage | Lead |\n")


def test_upsert_is_idempotent_and_replaces_only_marker_rows(engine):
    once, _, _ = engine.upsert_routing_block(ROUTING, ROWS)
    again, changed, _ = engine.upsert_routing_block(once, ROWS)
    assert again == once and not changed
    new_rows = ["| Tests & quality (Spec Kit) | qa | tests/** |"]
    replaced, changed, _ = engine.upsert_routing_block(once, new_rows)
    assert changed and ROWS[0] not in replaced and new_rows[0] in replaced
    assert "| Manual row | lead | kept as-is |" in replaced
    assert replaced.count(engine.ROUTING_START) == 1


def test_upsert_creates_table_when_section_has_none(engine):
    text, changed, err = engine.upsert_routing_block("# R\n\n## Routing Table\n\nNothing yet.\n", ROWS)
    assert changed and err is None
    assert "| Work Type | Route To | Examples |" in text and ROWS[0] in text


def test_upsert_without_routing_table_heading_is_reported(engine):
    text, changed, err = engine.upsert_routing_block("# R\n\n## Other\n", ROWS)
    assert not changed and err and text == "# R\n\n## Other\n"


def test_build_routing_rows_only_known_roles(engine):
    roster = engine.Roster([
        {"name": "api", "role": "Backend Developer", "role_id": "backend", "status": "active", "kind": "specialist"},
        {"name": "gone", "role": "Tester", "role_id": "tester", "status": "retired", "kind": "specialist"},
        {"name": "x", "role": "Game Developer", "role_id": "game-developer", "status": "active", "kind": "specialist"},
    ])
    rows = engine.build_routing_rows(roster, {"svc/**": "api", "a|b/**": "backend"})
    assert rows == ["| APIs & services (Spec Kit) | api | svc/**, a/b/**, backend/**, api/**, services, endpoints |"]


# --------------------------------------------------------------------------- decisions


def test_extract_constitution(engine, project):
    entries = engine.extract_constitution(project)
    assert [e["title"] for e in entries] == ["I. Test-First (NON-NEGOTIABLE)", "II. Security by Default",
                                             "III. Accessible UI"]  # [PRINCIPLE_4_NAME] placeholder skipped
    first = entries[0]
    assert first["why"].startswith("regressions in photo ordering")
    assert "Rationale" not in first["what"] and first["what"].startswith("Every user story")
    assert first["source"] == ".specify/memory/constitution.md:5" and first["kind"] == "constitution"
    assert entries[2]["why"]  # default rationale when none is given


def test_extract_research_dash_and_bold_forms(engine, project):
    entries = engine.extract_research(project, project / "specs/001-photo-albums")
    assert [(e["title"], e["what"]) for e in entries] == [
        ("Frontend framework", "React 19 with Vite"),
        ("API framework", "FastAPI with SQLAlchemy 2.0"),
        ("Album storage", "PostgreSQL with Alembic migrations"),
    ]
    assert entries[1]["why"] == "Async endpoints with typed request models; OpenAPI generated automatically from the code."
    assert entries[0]["source"] == "specs/001-photo-albums/research.md:5"


def test_decisions_write_inbox(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad_team(("lead", "lead"))
    code, data = run("decisions", "--write-inbox")
    assert code == 0 and data["ok"] and len(data["entries"]) == 6
    inbox = project / ".squad" / "decisions" / "inbox"
    files = sorted(p.name for p in inbox.iterdir())
    assert "speckit-001-photo-albums-api-framework.md" in files and len(files) == 6
    assert "speckit-constitution-ii-security-by-default.md" in files
    body = (inbox / "speckit-001-photo-albums-api-framework.md").read_text(encoding="utf-8")
    assert "**What:** FastAPI with SQLAlchemy 2.0" in body and "**Source:** `specs/001-photo-albums/research.md:11`" in body
    code, data = run("decisions", "--write-inbox")
    assert data["written"] == [] and len(data["unchanged"]) == 6 and data["skipped_existing"] == []


def test_decisions_compare_merged_entries_and_preserve_unrelated_titles(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad = squad_team(("lead", "lead"))
    run("decisions", "--write-inbox")
    inbox = squad / "decisions" / "inbox"
    merged = "".join(p.read_text(encoding="utf-8") for p in sorted(inbox.glob("*.md")) if "api-framework" in p.name)
    (squad / "decisions.md").write_text("# Decisions\n\n## Active Decisions\n\n" + merged, encoding="utf-8")
    for p in inbox.glob("*framework*"):
        p.unlink()  # Scribe merged + deleted the API file; the frontend one was superseded by the lead's entry
    (inbox / "lead-frontend.md").write_text("### 2026-01-01: frontend framework\n**What:** React\n", encoding="utf-8")
    code, data = run("decisions", "--write-inbox")
    assert data["skipped_existing"] == ["API framework"]
    assert data["conflicts"] == ["Frontend framework"]
    assert any("no source identity" in w for w in data["warnings"])
    assert data["written"] == [] and len(data["unchanged"]) == 4
    assert not list(inbox.glob("speckit-*framework*"))
    assert (inbox / "lead-frontend.md").read_text(encoding="utf-8").endswith("**What:** React\n")


@pytest.mark.parametrize("merged", [False, True], ids=["pending", "merged"])
@pytest.mark.parametrize("field", ["what", "why"])
def test_decisions_same_title_amendment_requires_approval_and_supersedes(
    run, squad_team, project, merged, field,
):
    _resolve_fixture_constitution(project)
    squad = squad_team(("lead", "lead"))
    title = "I. Test-First (NON-NEGOTIABLE)"
    run("decisions", "--write-inbox", "--only", title)
    inbox = squad / "decisions/inbox"
    original_path = next(inbox.glob("speckit-constitution-*.md"))
    original = original_path.read_text(encoding="utf-8")
    if merged:
        original_path = squad / "decisions.md"
        original_path.write_text("# Decisions\n\n" + original, encoding="utf-8")
        for path in inbox.glob("*.md"):
            path.unlink()
    constitution = project / ".specify/memory/constitution.md"
    before = constitution.read_text(encoding="utf-8")
    old, new = (
        ("Every user story starts with a failing test", "Every user story requires an approved test plan")
        if field == "what" else
        ("regressions in photo ordering are invisible until users lose work.", "prevent test-gate drift.")
    )
    constitution.write_text(before.replace(old, new), encoding="utf-8")
    code, proposed = run("decisions", "--write-inbox")
    assert code == 0
    amendment = proposed["amendments"][0]
    assert amendment["title"] == title and not amendment["approved"]
    assert amendment["previous"][field] != amendment["proposed"][field]
    assert new in amendment["proposed"][field]
    assert title not in proposed["skipped_existing"]
    assert original_path.read_text(encoding="utf-8") == ("# Decisions\n\n" + original if merged else original)
    assert not list(inbox.glob("speckit-constitution-i-test-first-non-negotiable-*.md"))

    code, approved = run("decisions", "--write-inbox", "--only", title)
    assert code == 0 and approved["amendments"][0]["approved"]
    assert len(approved["written"]) == 1
    replacement = project / approved["written"][0]
    content = replacement.read_text(encoding="utf-8")
    assert new in content and "**Supersedes:** `" in content and "**Source:** `" in content
    revision = original.split("**Revision:** `", 1)[1].split("`", 1)[0]
    assert f"**Supersedes:** `{revision}`" in content
    assert original_path.read_text(encoding="utf-8") == ("# Decisions\n\n" + original if merged else original)
    code, repeated = run("decisions", "--write-inbox", "--only", title)
    assert repeated["written"] == [] and repeated["amendments"] == []
    (squad / "decisions.md").write_text("# Decisions\n\n" + original + "\n" + content, encoding="utf-8")
    for path in inbox.glob("*test-first*"):
        path.unlink()
    code, merged_again = run("decisions", "--write-inbox", "--only", title)
    assert merged_again["written"] == merged_again["amendments"] == []
    assert merged_again["skipped_existing"] == [title]


def test_decisions_can_explicitly_revert_to_a_previous_policy(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad = squad_team(("lead", "lead"))
    title = "III. Accessible UI"
    constitution = project / ".specify/memory/constitution.md"
    original = constitution.read_text(encoding="utf-8")
    run("decisions", "--write-inbox", "--only", title)
    constitution.write_text(original.replace("WCAG 2.1 AA", "WCAG 2.2 AA"), encoding="utf-8")
    run("decisions", "--write-inbox", "--only", title)
    constitution.write_text(original, encoding="utf-8")
    code, reverted = run("decisions", "--write-inbox", "--only", title)
    assert code == 0 and len(reverted["written"]) == 1
    assert "WCAG 2.1 AA" in (project / reverted["written"][0]).read_text(encoding="utf-8")
    assert len(list((squad / "decisions/inbox").glob("*accessible-ui*.md"))) == 3
    code, repeated = run("decisions", "--write-inbox", "--only", title)
    assert repeated["written"] == repeated["amendments"] == []


def test_decisions_line_shift_and_wrapped_rationale_are_unchanged(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad = squad_team(("lead", "lead"))
    run("decisions", "--write-inbox")
    inbox = squad / "decisions/inbox"
    merged = "\n".join(p.read_text(encoding="utf-8") for p in inbox.glob("*.md"))
    merged = merged.replace("regressions in photo ordering", "regressions in\nphoto ordering")
    (squad / "decisions.md").write_text(merged, encoding="utf-8")
    for path in inbox.glob("*.md"):
        path.unlink()
    constitution = project / ".specify/memory/constitution.md"
    constitution.write_text("\n\n" + constitution.read_text(encoding="utf-8"), encoding="utf-8")
    code, data = run("decisions", "--write-inbox")
    assert code == 0 and len(data["skipped_existing"]) == 6
    assert data["written"] == data["amendments"] == []


def test_constitution_adopted_after_planning_requires_explicit_review(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad_team(("lead", "lead"))
    constitution = project / ".specify/memory/constitution.md"
    ratified = constitution.read_text(encoding="utf-8")
    constitution.unlink()
    artifacts = sorted(p for p in (project / "specs").glob("*/*.md") if p.name in ("plan.md", "tasks.md"))
    before = {p: p.read_bytes() for p in artifacts}
    constitution.write_text(ratified, encoding="utf-8")
    code, data = run("decisions", "--write-inbox")
    review = data["constitution"]
    assert code == 0 and review["status"] == "ratified" and review["review_required"]
    assert review["affected_artifacts"] == sorted(str(p.relative_to(project)) for p in artifacts)
    assert "specs/001-photo-albums/plan.md" in review["affected_artifacts"]
    assert "specs/001-photo-albums/tasks.md" in review["affected_artifacts"]
    assert "/speckit-analyze" in review["follow_up"] and "approval" in review["follow_up"]
    assert any("Constitution adoption/amendment" in w for w in data["warnings"])
    assert all(p.read_bytes() == body for p, body in before.items())


@pytest.mark.parametrize("status", ["missing", "template", "unratified"])
def test_decisions_warns_and_does_not_promote_unratified_constitution(run, squad_team, project, status):
    squad = squad_team(("lead", "lead"))
    constitution = project / ".specify/memory/constitution.md"
    if status == "missing":
        constitution.unlink()
    elif status == "template":
        constitution.write_text("# Constitution\n\n## Core Principles\n\n### [PRINCIPLE_1_NAME]\n\n"
                                "[PRINCIPLE_1_DESCRIPTION]\n", encoding="utf-8")
    else:
        _resolve_fixture_constitution(project)
        constitution.write_text(constitution.read_text(encoding="utf-8").replace(
            "**Ratified**: 2025-01-15", "**Ratified**: Pending"), encoding="utf-8")
    code, data = run("decisions", "--write-inbox")
    assert code == 0 and data["constitution"]["status"] == status
    assert any(f"constitution is {status}" in w and "ratify" in w for w in data["warnings"])
    assert not list((squad / "decisions/inbox").glob("*constitution*"))


def test_decisions_only_restricts_writes(run, squad_team, project):
    _resolve_fixture_constitution(project)
    squad_team(("lead", "lead"))
    code, data = run("decisions", "--write-inbox", "--only", "api framework", "--only", "III. Accessible UI",
                     "--only", "Nope")
    assert code == 0 and len(data["entries"]) == 6
    assert [p.rsplit("/", 1)[-1] for p in data["written"]] == ["speckit-constitution-iii-accessible-ui.md",
                                                               "speckit-001-photo-albums-api-framework.md"]
    assert len(data["skipped_unselected"]) == 4 and any("Nope" in w for w in data["warnings"])


def test_decisions_same_title_in_two_features_both_written(run, squad_team, project):
    squad_team(("lead", "lead"))
    (project / "specs/002-smart-tagging/research.md").write_text(
        "# Research\n\n## API framework\n\n- **Decision**: FastAPI worker endpoints\n- **Rationale**: reuse\n", encoding="utf-8")
    code, data = run("decisions", "--write-inbox", "--all-features")
    names = [p.rsplit("/", 1)[-1] for p in data["written"]]
    assert {"speckit-001-photo-albums-api-framework.md", "speckit-002-smart-tagging-api-framework.md"} <= set(names)
    assert data["skipped_existing"] == []


def test_decisions_refuse_inbox_for_non_local_backend(run, squad_team, project):
    squad = squad_team(("lead", "lead"))
    (squad / "config.json").write_text('{"version": 1, "stateBackend": "git-notes"}', encoding="utf-8")
    code, data = run("decisions")
    assert code == 0 and "mcp_guidance" in data and data["state_backend"] == "git-notes"
    code, data = run("decisions", "--write-inbox")
    assert code == 1 and data["ok"] is False and "git-notes" in data["error"]
    assert not (squad / "decisions").exists()


def test_decisions_feature_scope(run, project):
    (project / "specs/002-smart-tagging/research.md").write_text(
        "# Research\n\n## Tagging model\n\n- **Decision**: CLIP embeddings\n- **Rationale**: zero-shot\n",
        encoding="utf-8")
    code, active = run("decisions")
    assert code == 0 and len(active["entries"]) == 6
    assert {e["scope"] for e in active["entries"]} == {"constitution", "001-photo-albums"}
    code, every = run("decisions", "--all-features")
    assert code == 0 and len(every["entries"]) == 7
    assert [e["title"] for e in every["entries"] if e["scope"] == "002-smart-tagging"] == ["Tagging model"]


def _resolve_fixture_constitution(project):
    constitution = project / ".specify/memory/constitution.md"
    text = constitution.read_text(encoding="utf-8")
    text = text.replace("### [PRINCIPLE_4_NAME]\n\n[PRINCIPLE_4_DESCRIPTION]\n\n", "")
    constitution.write_text(text, encoding="utf-8")


def test_constitution_diagnostics_include_nested_feature_artifacts(run, project):
    nested_feature = project / "specs/platform/003-nested-feature"
    nested_feature.mkdir(parents=True)
    (nested_feature / "plan.md").write_text("# Plan\n", encoding="utf-8")
    (nested_feature / "tasks.md").write_text("# Tasks\n", encoding="utf-8")

    code, data = run("decisions")

    assert code == 0
    assert {
        "specs/platform/003-nested-feature/plan.md",
        "specs/platform/003-nested-feature/tasks.md",
    } <= set(data["constitution"]["affected_artifacts"])


def test_constitution_placeholders_block_promotion_until_resolved(run, squad_team, project):
    squad = squad_team(("lead", "lead"))
    constitution = project / ".specify/memory/constitution.md"
    _resolve_fixture_constitution(project)
    text = constitution.read_text(encoding="utf-8")
    text = text.replace("## Governance", "### [PRINCIPLE_4_NAME]\n\n"
                        "[PRINCIPLE_4_DESCRIPTION]\n\n## Governance")
    constitution.write_text(text, encoding="utf-8")

    code, unresolved = run("decisions", "--write-inbox")

    assert code == 0
    assert "**Ratified**: 2025-01-15" in text
    assert "I. Test-First (NON-NEGOTIABLE)" in text
    assert unresolved["constitution"]["has_placeholders"]
    assert unresolved["constitution"]["status"] == "template"
    assert any(entry["scope"] == "constitution" for entry in unresolved["entries"])
    assert any("unresolved template placeholders" in warning for warning in unresolved["warnings"])
    inbox = squad / "decisions/inbox"
    assert not list(inbox.glob("speckit-constitution-*.md"))

    text = constitution.read_text(encoding="utf-8")
    text = text.replace("[PRINCIPLE_4_NAME]", "IV. Operational readiness")
    text = text.replace("[PRINCIPLE_4_DESCRIPTION]", "Deployments require verified health checks.")
    constitution.write_text(text, encoding="utf-8")

    code, resolved = run("decisions", "--write-inbox")

    assert code == 0
    assert resolved["constitution"]["status"] == "ratified"
    assert not resolved["constitution"]["has_placeholders"]
    assert list(inbox.glob("speckit-constitution-*.md"))
