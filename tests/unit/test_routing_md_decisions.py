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


def test_decisions_skip_titles_already_merged_by_scribe(run, squad_team, project):
    squad = squad_team(("lead", "lead"))
    run("decisions", "--write-inbox")
    inbox = squad / "decisions" / "inbox"
    merged = "".join(p.read_text(encoding="utf-8") for p in sorted(inbox.glob("*.md")) if "api-framework" in p.name)
    (squad / "decisions.md").write_text("# Decisions\n\n## Active Decisions\n\n" + merged, encoding="utf-8")
    for p in inbox.glob("*framework*"):
        p.unlink()  # Scribe merged + deleted the API file; the frontend one was superseded by the lead's entry
    (inbox / "lead-frontend.md").write_text("### 2026-01-01: frontend framework\n**What:** React\n", encoding="utf-8")
    code, data = run("decisions", "--write-inbox")
    assert sorted(data["skipped_existing"]) == ["API framework", "Frontend framework"]
    assert data["written"] == [] and len(data["unchanged"]) == 4
    assert not list(inbox.glob("speckit-*framework*"))


def test_decisions_only_restricts_writes(run, squad_team, project):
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
