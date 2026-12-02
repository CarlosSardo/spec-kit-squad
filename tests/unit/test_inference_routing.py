import argparse
import shutil

import pytest


def _ctx(engine, project, feature_dir=None):
    args = argparse.Namespace(repo_root=str(project), feature_dir=feature_dir)
    return engine.Context(args)


def _roles(result):
    return [a["role"] for a in result["proposal"]["agents"]]


def test_infer_union_across_features(engine, project, fake_squad):
    ctx = _ctx(engine, project)  # active feature is 001 (feature.json)
    result = engine.infer_team(ctx)
    roles = _roles(result)
    assert roles[0] == "lead"
    # 001 contributes frontend/backend/data/security/tester; 002 contributes ai/devops/docs
    assert set(roles) == {"lead", "frontend", "backend", "data", "ai", "security", "devops", "tester", "docs"}
    assert result["features_scanned"] == ["specs/001-photo-albums", "specs/002-smart-tagging"]
    # constitution-only evidence (WCAG -> designer) never creates an agent
    assert "designer" not in roles and result["domains"]["designer"] >= 1
    proposal = result["proposal"]
    assert [a["name"] for a in proposal["add"]] == [a["name"] for a in proposal["agents"]]
    assert proposal["keep"] == [] and proposal["retire_candidates"] == []
    ai = next(a for a in proposal["agents"] if a["role"] == "ai")
    assert ai["features"] == ["002-smart-tagging"]


def test_evidence_is_file_line_and_never_spec_md(engine, project, fake_squad):
    result = engine.infer_team(_ctx(engine, project))
    for agent in result["proposal"]["agents"][1:]:
        assert agent["evidence"], agent
        for ev in agent["evidence"]:
            path, line, _ = ev.split(":", 2)
            assert line.isdigit() and not path.endswith("spec.md")


def test_placeholders_and_clarifications_are_ignored(engine, project, fake_squad):
    plan = project / "specs/002-smart-tagging/plan.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\n## Technical Context\n**Storage**: [e.g., PostgreSQL]\n"
                    "**Auth**: NEEDS CLARIFICATION: OAuth?\n", encoding="utf-8")
    ev = engine.collect_evidence(project, project / "specs/002-smart-tagging")
    assert not [e for e in ev if e["file"].endswith("plan.md") and e["domain"] in ("data", "security")]


def test_infer_ignores_out_of_scope_alternatives_and_local_models(engine, project, fake_squad):
    shutil.rmtree(project / "specs")
    feature = project / "specs/001-offline"
    feature.mkdir(parents=True)
    (feature / "plan.md").write_text(
        "## Summary\nA browser app uses HTML and CSS.\n"
        "## Technical Context\n"
        "**Storage**: localStorage and in-memory state; no database.\n"
        "**Architecture**: No backend or API server, but a browser frontend.\n"
        "**Operations**: No Docker, cloud deployment, or Kubernetes.\n"
        "**Media**: embedding an image in a page; embedding a sound in HTML.\n",
        encoding="utf-8",
    )
    (feature / "research.md").write_text(
        "## Rejected alternatives\n"
        "- FastAPI backend, PostgreSQL, OpenAI embeddings, and Docker on Azure.\n"
        "## Decision\nUse browser storage instead of PostgreSQL.\n",
        encoding="utf-8",
    )
    (feature / "data-model.md").write_text(
        "# Data model\n## State schema\nEntities exist in memory and localStorage only.\n"
        "The browser database uses localStorage for an in-memory schema.\n",
        encoding="utf-8",
    )
    (feature / "tasks.md").write_text(
        "- [ ] T001 Implement browser state in src/models/state.js\n"
        "- [ ] T002 Do not deploy infra/main.bicep\n",
        encoding="utf-8",
    )
    (feature / "contracts").mkdir()
    (feature / "contracts/api.md").write_text(
        "# Out of scope\nNo API server or endpoint is in scope.\n", encoding="utf-8",
    )

    evidence = engine.collect_evidence(project, feature)
    result = engine.infer_team(_ctx(engine, project, str(feature)))

    assert "frontend" in _roles(result)
    assert not ({"backend", "data", "ai", "devops"} & set(_roles(result)))
    assert not [item for item in evidence if item["domain"] in {"backend", "data", "ai", "devops"}]


@pytest.mark.parametrize("line,domain,expected,excluded", [
    ("No backend or server; FastAPI provides an API.", "backend", "FastAPI", {"backend", "server"}),
    ("PostgreSQL is not used; SQLite is the database.", "data", "SQLite", {"PostgreSQL"}),
    ("A localStorage database has an in-memory schema.", "data", None, {"database", "schema"}),
    ("A persistent database schema stores user records.", "data", "database", set()),
    ("Use FastAPI instead of Django.", "backend", "FastAPI", {"Django"}),
    ("No Docker, but deploy with Bicep.", "devops", "deploy", {"Docker"}),
    ("No Docker and use Bicep.", "devops", "Bicep", {"Docker"}),
    ("No backend, frontend uses React.", "frontend", "frontend", set()),
    ("Backend server is out of scope.", "backend", None, {"Backend", "server"}),
    ("Alternatives considered: Django; selected FastAPI.", "backend", "FastAPI", {"Django"}),
    ("Generate text embeddings for vector search.", "ai", "embeddings", set()),
    ("Use the Canvas API and a browser storage API.", "backend", None, {"API"}),
    ("No backend; the browser consumes a third-party REST API.", "backend", None, {"REST", "API"}),
    ("Use the WebAudio API for sounds.", "backend", None, {"API"}),
    ("Embedding a video in a page is supported.", "ai", None, {"Embedding"}),
    ("Prompt the user to confirm the setting.", "ai", None, {"Prompt"}),
    ("Use a system prompt for the language model.", "ai", "prompt", set()),
])
def test_inference_uses_affirmative_matches_in_mixed_clauses(engine, line, domain, expected, excluded):
    evidence = []
    engine._scan_lines([(1, line)], "specs/001/plan.md", "001", [domain], evidence)
    matches = {item["match"] for item in evidence}
    if expected is None:
        assert matches == set()
    else:
        assert expected in matches
    assert not (matches & excluded)


def test_inference_positive_context_retains_precise_evidence(engine, project, fake_squad):
    feature = project / "specs/002-smart-tagging"
    (feature / "plan.md").write_text(
        "## Summary\nFastAPI provides a REST endpoint.\n"
        "## Technical Context\n"
        "**Storage**: No Redis; use PostgreSQL.\n"
        "**Models**: Generate text embeddings for vector search.\n"
        "**Operations**: No Kubernetes; deploy with Docker.\n",
        encoding="utf-8",
    )
    evidence = engine.collect_evidence(project, feature)
    positive = {(e["domain"], e["match"]) for e in evidence if e["file"].endswith("/plan.md")}
    assert {("backend", "FastAPI"), ("data", "PostgreSQL"), ("ai", "embeddings"),
            ("devops", "deploy")} <= positive
    assert not ({("data", "Redis"), ("devops", "Kubernetes")} & positive)
    proposal = engine.infer_team(_ctx(engine, project))["proposal"]
    ai = next(a for a in proposal["agents"] if a["role"] == "ai")
    assert any("002-smart-tagging/plan.md:" in item and "embeddings" in item for item in ai["evidence"])


@pytest.mark.parametrize("filename,content,expected", [
    ("schema.graphql", "type Query {\n  albums: [Album!]!\n}\n", "type Query"),
    ("albums.proto", 'syntax = "proto3";\nservice AlbumService {\n}\n', "service AlbumService"),
])
def test_inference_uses_actual_contract_declarations(engine, project, filename, content, expected):
    feature = project / "specs/001-photo-albums"
    contract = feature / "contracts" / filename
    contract.write_text(content, encoding="utf-8")
    evidence = engine.collect_evidence(project, feature)
    assert any(e["domain"] == "backend" and e["file"].endswith(filename)
               and e["match"] == expected for e in evidence)


@pytest.mark.parametrize("filename,content", [
    ("alternative.graphql", "# Rejected alternative\ntype Query { example: String }\n"),
    ("future.proto", "// Out of scope\nservice API { }\n"),
])
def test_inference_ignores_out_of_scope_contract_declarations(engine, project, filename, content):
    feature = project / "specs/001-photo-albums"
    (feature / "contracts" / filename).write_text(content, encoding="utf-8")
    evidence = engine.collect_evidence(project, feature)
    assert not [e for e in evidence if e["domain"] == "backend" and e["file"].endswith(filename)]


def test_inference_resumes_at_the_selected_contract(engine, project):
    feature = project / "specs/001-photo-albums"
    (feature / "contracts/selected.graphql").write_text(
        "# Rejected alternative\ntype Query { example: String }\n"
        "# Decision\ntype Query { albums: String }\n",
        encoding="utf-8",
    )
    evidence = engine.collect_evidence(project, feature)
    assert any(e["domain"] == "backend" and e["file"].endswith("selected.graphql")
               and e["match"] == "type Query" and e["line"] == 4 for e in evidence)


def test_only_roles_listed_by_squad_roles(engine, project, fake_squad, monkeypatch):
    monkeypatch.setenv("FAKE_SQUAD_ROLES", "lead,frontend,backend,tester")
    roles = _roles(engine.infer_team(_ctx(engine, project)))
    assert roles == ["lead", "frontend", "backend", "tester"]


def test_keep_and_retire_candidates(engine, project, squad_team):
    squad_team(("lead", "lead"), ("web", "frontend"), ("ux", "designer"), ("gamer", "game-developer"))
    proposal = engine.infer_team(_ctx(engine, project))["proposal"]
    keep = {k["name"] for k in proposal["keep"]}
    assert {"lead", "web", "gamer"} <= keep
    assert [r["name"] for r in proposal["retire_candidates"]] == ["ux"]
    added = {a["role"]: a["name"] for a in proposal["add"]}
    assert "frontend" not in added and added["backend"] == "backend"
    # roster agents are reused under their own names
    assert next(a for a in proposal["agents"] if a["role"] == "frontend")["name"] == "web"


def test_name_collision_gets_suffix(engine, project, squad_team):
    squad_team(("backend", "docs"))  # an agent called "backend" that is a writer
    added = {a["role"]: a["name"] for a in engine.infer_team(_ctx(engine, project))["proposal"]["add"]}
    assert added["backend"] == "backend-2" and "docs" not in added


# --------------------------------------------------------------------------- routing


def _roster(engine, *pairs):
    return engine.Roster([{"name": n, "role": r, "role_id": r, "status": "active", "kind": "specialist"}
                          for n, r in pairs])


def _task(engine, line):
    return engine.parse_tasks(line + "\n")[0]


CFG = {"routing": {"strategy": "path-first", "unrouted": "lead", "ownership": {}}}


def test_routing_priority_ownership_path_keyword(engine):
    roster = _roster(engine, ("lead", "lead"), ("api", "backend"), ("web", "frontend"), ("qa", "tester"),
                     ("sec", "security"))
    cfg = {"routing": {"strategy": "path-first", "unrouted": "lead",
                       "ownership": {"backend/src/auth/**": "sec", "frontend/**/*.test.tsx": "qa"}}}
    tasks = [_task(engine, x) for x in (
        "- [ ] T001 Login in backend/src/auth/login.py",
        "- [ ] T002 Grid test in frontend/src/components/Grid.test.tsx",
        "- [ ] T003 Build REST API endpoint for albums in frontend/src/pages/Albums.tsx",
        "- [ ] T004 Build REST API endpoint for albums",
        "- [ ] T005 Think about naming",
    )]
    routed = {t["id"]: t for t in engine.route_tasks(tasks, roster, cfg)}
    assert routed["T001"]["agent"] == "sec" and routed["T001"]["confidence"] == 1.0
    assert routed["T002"]["agent"] == "qa" and routed["T002"]["reason"].startswith("ownership")
    assert routed["T003"]["agent"] == "web" and routed["T003"]["reason"].startswith("path")
    assert routed["T004"]["agent"] == "api" and routed["T004"]["reason"].startswith("keyword")
    assert routed["T005"]["agent"] == "lead" and routed["T005"]["unrouted"]

    cfg["routing"]["strategy"] = "keyword"
    t3 = engine.route_tasks([tasks[2]], roster, cfg)[0]
    assert t3["agent"] == "api" and t3["reason"].startswith("keyword")


def test_url_routes_do_not_beat_real_paths(engine):
    roster = _roster(engine, ("lead", "lead"), ("api", "backend"), ("qa", "tester"))
    tasks = [_task(engine, x) for x in (
        "- [ ] T011 [P] [US1] Contract test for GET /api/albums in tests/contract/albums.test.ts",
        "- [ ] T012 [US1] Wire GET /api/v1/albums/ and /backend/routes/ in tests/e2e/albums.spec.ts",
    )]
    routed = engine.route_tasks(tasks, roster, CFG)
    assert [(t["agent"], t["reason"]) for t in routed] == [
        ("qa", "path: tests/contract/albums.test.ts -> tester"),
        ("qa", "path: tests/e2e/albums.spec.ts -> tester"),
    ]


@pytest.mark.parametrize("citation", [
    "(canonical constraints: specs/001-snake/data-model.md and specs/001-snake/plan.md)",
    "(reference: specs/001-snake/data-model.md)",
    "(see specs/001-snake/data-model.md)",
    "as defined in specs/001-snake/data-model.md",
    "following helpers from specs/001-snake/data-model.md",
])
def test_cited_sources_do_not_override_writable_targets(engine, citation):
    roster = _roster(engine, ("lead", "lead"), ("web", "frontend"))
    cfg = {"routing": {"ownership": {"specs/**": "lead", "src/**": "web"}}}
    task = _task(engine, f"- [ ] T001 Implement controls in src/main.js {citation}")
    routed = engine.route_tasks([task], roster, cfg)[0]
    assert routed["paths"] == ["src/main.js"]
    assert "specs/001-snake/data-model.md" in routed["reference_paths"]
    assert routed["agent"] == "web"
    assert routed["confidence"] == 1.0 and routed["reason"] == "ownership: src/** -> web"


def test_source_before_target_does_not_hide_target(engine):
    task = _task(engine, "- [ ] T001 Use helpers from backend/src/lib/util.py in tests/unit/test_util.py")
    assert task["paths"] == ["tests/unit/test_util.py"]
    assert task["reference_paths"] == ["backend/src/lib/util.py"]


def test_reference_cue_does_not_leak_to_later_target_clause(engine):
    roster = _roster(engine, ("lead", "lead"), ("api", "backend"), ("web", "frontend"))
    cfg = {"routing": {"ownership": {"backend/**": "api", "frontend/**": "web", "specs/**": "lead"}}}
    task = _task(engine, "- [ ] T001 Update backend/api.py based on specs/001/data-model.md and frontend/main.py")

    routed = engine.route_tasks([task], roster, cfg)[0]

    assert routed["paths"] == ["backend/api.py", "frontend/main.py"]
    assert routed["reference_paths"] == ["specs/001/data-model.md"]
    assert routed["confidence"] < 1.0 and "ambiguous targets:" in routed["reason"]
    assert "backend/api.py -> api" in routed["reason"]
    assert "frontend/main.py -> web" in routed["reason"]


def test_reference_only_glob_does_not_create_certain_ownership(engine):
    roster = _roster(engine, ("lead", "lead"), ("web", "frontend"))
    cfg = {"routing": {"ownership": {"specs/**": "lead"}}}
    task = _task(engine, "- [ ] T001 Implement controls in src/main.js "
                 "(canonical constraints: specs/001-snake/data-model.md)")
    routed = engine.route_tasks([task], roster, cfg)[0]
    assert routed["confidence"] < 1.0 and not routed["reason"].startswith("ownership")


def test_reference_filenames_do_not_override_targets_via_keywords(engine):
    roster = _roster(engine, ("lead", "lead"), ("web", "frontend"), ("qa", "tester"))
    cfg = {"routing": {"strategy": "keyword", "ownership": {}}}
    task = _task(engine, "- [ ] T001 Implement controls in frontend/main.js "
                 "(reference: specs/001-snake/tests.md)")
    routed = engine.route_tasks([task], roster, cfg)[0]
    assert routed["agent"] == "web" and routed["reason"] == "keyword: frontend"


def test_reference_words_within_paths_do_not_reclassify_later_targets(engine):
    task = _task(engine, "- [ ] T001 Update src/source.js and src/main.js "
                 "(reference: specs/001-snake/data-model.md) and src/app.js")
    assert task["paths"] == ["src/source.js", "src/main.js", "src/app.js"]
    assert task["reference_paths"] == ["specs/001-snake/data-model.md"]


def test_explicit_config_precedence_among_targets_and_ambiguous_owners(engine):
    roster = _roster(engine, ("lead", "lead"), ("api", "backend"), ("web", "frontend"), ("qa", "tester"))
    cfg = {"routing": {"ownership": {"frontend/**": "web", "backend/**": "api",
                                    "frontend/**/*.test.ts": "qa"}}}
    task = _task(engine, "- [ ] T001 Update backend/api.py and frontend/main.test.ts")
    routed = engine.route_tasks([task], roster, cfg)[0]
    assert routed["agent"] == "web"  # Config glob precedence still wins over path order/specificity.
    assert routed["reason"].startswith("ownership: frontend/** -> web")
    assert routed["confidence"] < 1.0
    assert "ambiguous targets:" in routed["reason"]
    assert "backend/api.py -> api" in routed["reason"]
    assert "frontend/main.test.ts -> web" in routed["reason"]


def test_heuristic_multi_target_ownership_exposes_uncertainty(engine):
    roster = _roster(engine, ("lead", "lead"), ("api", "backend"), ("web", "frontend"))
    task = _task(engine, "- [ ] T001 Update backend/api.py and frontend/main.js")
    routed = engine.route_tasks([task], roster, CFG)[0]
    assert routed["confidence"] < 0.9 and "ambiguous targets:" in routed["reason"]


def test_fallback_chain_only_routes_to_roster(engine):
    roster = _roster(engine, ("boss", "lead"), ("full", "fullstack"))
    cfg = {"routing": {"strategy": "path-first", "unrouted": "docs", "ownership": {"infra/**": "devops"}}}
    tasks = [_task(engine, x) for x in (
        "- [ ] T001 Migration in backend/migrations/001.sql",   # data -> backend -> fullstack
        "- [ ] T002 Bicep in infra/main.bicep",                 # ownership devops -> fallback fullstack
        "- [ ] T003 Write the user guide in docs/guide.md",     # docs has no fallback -> unrouted
    )]
    routed = engine.route_tasks(tasks, roster, cfg)
    assert [t["agent"] for t in routed] == ["full", "full", "boss"]
    assert "fallback to fullstack" in routed[0]["reason"] and routed[0]["confidence"] == 0.7
    assert routed[1]["reason"].startswith("ownership") and "fallback" in routed[1]["reason"]
    assert routed[2]["unrouted"] and routed[2]["agent"] == "boss"  # unrouted target missing -> lead


def test_unrouted_config_target(engine):
    roster = _roster(engine, ("boss", "lead"), ("qa", "tester"))
    cfg = {"routing": {"strategy": "path-first", "unrouted": "qa", "ownership": {}}}
    t = engine.route_tasks([_task(engine, "- [ ] T001 Ponder")], roster, cfg)[0]
    assert t["agent"] == "qa" and t["unrouted"] and t["confidence"] == 0.2


def test_round_robin_skips_lead(engine):
    roster = _roster(engine, ("boss", "lead"), ("a", "backend"), ("b", "frontend"))
    cfg = {"routing": {"strategy": "round-robin", "unrouted": "lead", "ownership": {}}}
    tasks = [_task(engine, f"- [ ] T00{i} Work item") for i in range(1, 5)]
    assert [t["agent"] for t in engine.route_tasks(tasks, roster, cfg)] == ["a", "b", "a", "b"]


def test_empty_roster_routes_to_unrouted_name(engine):
    t = engine.route_tasks([_task(engine, "- [ ] T001 X in src/a.py")], engine.Roster([]), CFG)[0]
    assert t["agent"] == "lead" and t["unrouted"]


@pytest.mark.parametrize("line,role,fit", [
    ("- [ ] T001 [P] Contract test in tests/contract/test_a.py", "tester", True),
    ("- [ ] T002 [P] Document setup in docs/setup.md", "docs", True),
    ("- [ ] T003 [P] Add AlbumCard in frontend/src/AlbumCard.tsx", "frontend", True),
    ("- [ ] T004 Add AlbumCard in frontend/src/AlbumCard.tsx", "frontend", False),
    ("- [ ] T005 [P] Implement OAuth token refresh in src/auth.py", "backend", False),
    ("- [ ] T006 [P] Write tests for prompts in tests/test_ai.py", "ai", False),
    ("- [ ] T007 Refactor the architecture of services", "backend", False),
])
def test_copilot_fit(engine, line, role, fit):
    assert engine.copilot_fit(_task(engine, line), role) is fit


@pytest.mark.parametrize("pattern,path,match", [
    ("src/web/**", "src/web/a/b.tsx", True),
    ("src/web/**", "src/webx/a.tsx", False),
    ("**/*.sql", "db/m/001.sql", True),
    ("**/*.sql", "001.sql", True),
    ("infra/", "infra/main.bicep", True),
    ("src/*.py", "src/a/b.py", False),
    ("./docs/*.md", "docs/a.md", True),
])
def test_glob_to_regex(engine, pattern, path, match):
    assert bool(engine.glob_to_regex(pattern).match(path)) is match
