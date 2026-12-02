import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ENGINE_PATH = REPO / "scripts" / "python" / "squad_bridge.py"

PLAN = ".specify/extensions/squad/team-plan.json"


def _hires(calls):
    return [c for c in calls if c and c[0] == "hire"]


def test_context_shape(run, fake_squad, project):
    code, data = run("context")
    assert code == 0 and data["ok"] and data["command"] == "context"
    assert data["repo_root"] == str(project.resolve())
    assert data["feature_dir"] == "specs/001-photo-albums" and data["feature_source"] == ".specify/feature.json"
    assert [f["name"] for f in data["features"]] == ["001-photo-albums", "002-smart-tagging"]
    assert data["features"][0]["has_tasks"] and not data["features"][0]["has_routing"]
    assert data["speckit"]["integration"] == "claude" and data["speckit"]["script_type"] == "sh"
    sq = data["squad"]
    assert sq["cli_version"] == "2.0.0" and sq["cli_source"] == "SQUAD_CLI"
    assert sq["initialized"] is False and sq["members"] == [] and sq["health"] is None
    assert sq["state_backend"] == "local" and sq["sdk_mode"] is False
    assert data["config"]["routing"]["ownership"] == {"backend/src/auth/**": "security"}
    assert data["config"]["init_workflows"] is False
    assert isinstance(data["warnings"], list)


def test_infer_apply_route_dispatch_status_flow(run, fake_squad, project):
    code, plan = run("infer-team", "--out", PLAN)
    assert code == 0 and plan["schema"] == "speckit-squad-team-proposal/v1" and plan["out"] == PLAN
    assert json.loads((project / PLAN).read_text(encoding="utf-8"))["proposal"] == plan["proposal"]

    # dry run: nothing is executed
    code, dry = run("apply-team", "--plan", PLAN)
    assert code == 0 and dry["dry_run"] and all(a["status"] == "planned" for a in dry["actions"])
    assert not (project / ".squad").exists() and not any(c[0] in ("init", "hire") for c in fake_squad())

    code, applied = run("apply-team", "--plan", PLAN, "--yes")
    assert code == 0, applied
    assert applied["health"]["status"] == "pass"
    calls = fake_squad()
    assert ["init", "--no-workflows", "--client", "claude"] in calls
    assert sorted(c[2] for c in _hires(calls)) == sorted(a["name"] for a in plan["proposal"]["add"])
    routing = (project / ".squad/routing.md").read_text(encoding="utf-8")
    assert routing.count("(Spec Kit)") == len(plan["proposal"]["agents"])
    assert (project / ".squad/skills/speckit-workflow/SKILL.md").is_file()

    # idempotent re-apply: no hires, no file changes
    before = {p: (project / p).read_text(encoding="utf-8") for p in (".squad/team.md", ".squad/routing.md")}
    n_hires = len(_hires(fake_squad()))
    code, again = run("apply-team", "--plan", PLAN, "--yes")
    assert code == 0 and again["hired"] == [] and len(again["skipped"]) == len(plan["proposal"]["add"])
    assert len(_hires(fake_squad())) == n_hires and not again["routing"]["changed"]
    assert before == {p: (project / p).read_text(encoding="utf-8") for p in before}

    code, routed = run("route", "--annotate")
    assert code == 0 and routed["routing_file"] == "specs/001-photo-albums/squad-routing.json"
    agents = {t["id"]: t["agent"] for t in routed["tasks"]}
    assert agents["T004"] == "data" and agents["T005"] == "security" and agents["T007"] == "tester"
    assert agents["T009"] == "backend" and agents["T012"] == "frontend" and agents["T016"] == "lead"
    assert routed["annotated"] == 16 and routed["summary"]["total"] == 16 and routed["summary"]["done"] == 2
    saved = json.loads((project / "specs/001-photo-albums/squad-routing.json").read_text(encoding="utf-8"))
    assert saved["schema"] == "speckit-squad-routing/v1" and len(saved["tasks"]) == 16
    code, routed2 = run("route", "--annotate")
    assert routed2["annotated"] == 0

    code, dispatch = run("dispatch-plan")
    assert code == 0 and dispatch["copilot"] == {"requested": False, "on_roster": False, "applied": False}
    first = dispatch["labels"][0]
    assert first == {"task_id": "T001", "title_prefix": "T001:", "title": first["title"],
                     "labels": ["squad", "squad:backend"], "agent": "backend", "phase": first["phase"],
                     "story": None, "done": True}
    assert "squad:copilot" not in dispatch["all_labels"]

    code, status = run("status")
    assert code == 0 and status["health"]["status"] == "pass" and status["progress"] == {"done": 2, "total": 16}
    by = {a["name"]: (a["done"], a["total"]) for a in status["agents"]}
    assert by["frontend"] == (1, 3) and by["backend"][1] == 6
    assert status["unrouted"] == [{"id": "T016", "title": "Review performance of thumbnail rendering",
                                   "agent": "lead"}]
    assert status["domain_gaps"] == [] and status["routing_source"].endswith("squad-routing.json")


def test_installed_workflow_preserves_approval_and_verification_gates(run, squad_team, project):
    squad_team(("lead", "lead"))
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": []}}), encoding="utf-8")
    code, result = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 0 and result["skill"]["installed"]
    installed = project / ".squad/skills/speckit-workflow/SKILL.md"
    template = REPO / "templates/skills/speckit-workflow/SKILL.md"
    assert installed.read_bytes() == template.read_bytes()

    def assert_gates():
        text = installed.read_text(encoding="utf-8")
        for gate in (
            "obtain explicit user approval",
            "report the task, blocker, required decision",
            "Reporting a check, writing an acceptance report, and executing the check are different",
            "A story is **PASS** only when every approved criterion and every required check",
            "cannot silently substitute for",
            "report the exact error",
            "new disposable browser context/profile and a dedicated test origin",
            "Never clear another origin or delete a user's data",
        ):
            assert gate in text, f"{installed}: missing safeguard {gate!r}"

    assert_gates()
    content = installed.read_text(encoding="utf-8")
    installed.write_text(content.replace("A story is **PASS** only when", "A story is **PASS** whenever", 1),
                         encoding="utf-8")
    with pytest.raises(AssertionError, match="missing safeguard"):
        assert_gates()


def test_dispatch_copilot_labels(run, squad_team, project, monkeypatch):
    squad_team(("lead", "lead"), ("backend", "backend"), ("frontend", "frontend"), ("qa", "tester"),
               ("docs", "docs"))
    subprocess.run([sys.executable, str(REPO / "tests/unit/fake_squad.py"), "copilot"], cwd=project, check=True)
    monkeypatch.setenv("SPECKIT_SQUAD_DISPATCH_COPILOT", "true")
    run("route")
    code, dispatch = run("dispatch-plan")
    assert dispatch["copilot"]["applied"] is True
    labels = {lab["task_id"]: lab["labels"] for lab in dispatch["labels"]}
    assert labels["T007"] == ["squad", "squad:qa", "squad:copilot"]
    assert labels["T005"] == ["squad", "squad:backend"]  # auth work is never copilot-fit
    assert "squad:copilot" in dispatch["all_labels"]


def test_dispatch_warns_when_copilot_missing(run, squad_team, monkeypatch):
    squad_team(("lead", "lead"))
    monkeypatch.setenv("SPECKIT_SQUAD_DISPATCH_COPILOT", "1")
    run("route")
    _, dispatch = run("dispatch-plan")
    assert dispatch["copilot"]["applied"] is False and any("@copilot" in w for w in dispatch["warnings"])


def test_apply_team_skips_unknown_roles_and_bad_names(run, fake_squad, project):
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": [
        {"name": "lead", "role": "lead"}, {"name": "x", "role": "wizard"}, {"name": "Bad Name", "role": "docs"}]}}), encoding="utf-8")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 0 and [h["name"] for h in data["hired"]] == ["lead"]
    assert any("wizard" in w for w in data["warnings"]) and any("Bad Name" in w for w in data["warnings"])


def test_apply_team_health_gate_exit_2(run, fake_squad, project):
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": []}}), encoding="utf-8")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 2 and data["ok"] is False and data["health"]["status"] == "fail"
    assert "health" in data["error"]


def test_apply_team_models_roster_extras_and_retire(run, squad_team, project, monkeypatch, fake_squad):
    squad_team(("lead", "lead"), ("ux", "designer"))
    monkeypatch.setenv("SPECKIT_SQUAD_ROSTER_EXTRAS", "rai,bogus")
    monkeypatch.setenv("SPECKIT_SQUAD_MODELS_DEFAULT_MODEL", "claude-sonnet-4.6")
    monkeypatch.setenv("SPECKIT_SQUAD_MODELS_AGENT_OVERRIDES", '{"lead": "claude-opus-4.6"}')
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": []}}), encoding="utf-8")
    code, data = run("apply-team", "--plan", "plan.json", "--yes", "--retire", "ux", "lead", "--retire", "scribe")
    assert code == 0
    assert ["roster", "add", "rai"] in fake_squad() and data["roster_extras"] == ["rai"]
    cfg = json.loads((project / ".squad/config.json").read_text(encoding="utf-8"))
    assert cfg["defaultModel"] == "claude-sonnet-4.6" and cfg["agentModelOverrides"] == {"lead": "claude-opus-4.6"}
    assert cfg["clients"] == ["copilot"]  # existing keys preserved
    assert [(r["name"], r["status"]) for r in data["retire"]] == [("ux", "manual"), ("lead", "refused"),
                                                                 ("scribe", "refused")]
    assert data["retire"][0]["steps"] and "squad health --json" in data["retire"][0]["steps"]
    assert "ux" in (project / ".squad/team.md").read_text(encoding="utf-8")  # never removed automatically


def test_apply_team_sdk_mode(run, squad_team, project, fake_squad):
    squad_team(("lead", "lead"))
    (project / "squad.config.ts").write_text("export default {}\n", encoding="utf-8")
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": [{"name": "qa", "role": "tester"}]}}), encoding="utf-8")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 0 and data["ok"] and data["build"] == {"check": "ok", "build": None}
    assert data["sdk_mode"] and "defineAgent({ name: 'qa', role: 'tester' })" in data["sdk_guidance"]["define_agent"]
    assert ["build", "--check"] in fake_squad() and not any(c[0] == "hire" and "qa" in c for c in fake_squad())


def test_apply_team_sdk_stale_markdown_is_rebuilt(run, squad_team, project, fake_squad, monkeypatch):
    squad_team(("lead", "lead"))
    (project / "squad.config.ts").write_text("export default {}\n", encoding="utf-8")
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": []}}), encoding="utf-8")
    monkeypatch.setenv("FAKE_SQUAD_BUILD_FAIL", "check")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 0 and data["build"] == {"check": "failed", "build": "ok"} and ["build"] in fake_squad()


def test_apply_team_sdk_health_gate_exit_2(run, squad_team, project, fake_squad, monkeypatch):
    squad_team()  # fresh `init --sdk`: no members yet, health fails
    (project / "squad.config.ts").write_text("const fact-checker = defineAgent({});\n", encoding="utf-8")
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": [{"name": "lead", "role": "lead"}]}}), encoding="utf-8")
    monkeypatch.setenv("FAKE_SQUAD_BUILD_FAIL", "1")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert code == 2 and data["ok"] is False and data["health"]["status"] == "fail"
    assert data["build"] == {"check": "failed", "build": "failed"}
    assert "squad.config.ts" in data["hint"] and "Expected ';'" in data["hint"] and data["sdk_guidance"]
    assert not any(c[0] == "hire" for c in fake_squad())


def test_apply_team_failed_hire_is_partial_failure(run, squad_team, project, monkeypatch):
    squad_team(("lead", "lead"))
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": [{"name": "qa", "role": "tester"}]}}),
                                       encoding="utf-8")
    monkeypatch.setenv("FAKE_SQUAD_HIRE_FAIL", "qa")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    assert data["health"]["status"] == "pass"  # health alone would have reported success
    assert code == 3 and data["ok"] is False and data["hired"] == []
    assert data["failed_actions"] == ["squad hire --name qa --role tester"] and "squad hire" in data["error"]
    assert [a["status"] for a in data["actions"] if a["action"] == "hire"] == ["failed"]


def test_route_refuses_without_squad_team(run, fake_squad, project):
    tasks = project / "specs/001-photo-albums/tasks.md"
    before = tasks.read_bytes()
    code, data = run("route", "--annotate")
    assert code == 1 and data["ok"] is False and "speckit.squad.init" in data["hint"]
    assert not (project / "specs/001-photo-albums/squad-routing.json").exists() and tasks.read_bytes() == before


def test_route_rejects_non_utf8_tasks_without_writing(run, squad_team, project):
    squad_team(("lead", "lead"))
    run("route")
    routing = project / "specs/001-photo-albums/squad-routing.json"
    saved = routing.read_bytes()
    tasks = project / "specs/001-photo-albums/tasks.md"
    tasks.write_bytes(tasks.read_bytes() + "- [ ] T099 caf\u00e9 in src/x.py\n".encode("latin-1"))
    broken = tasks.read_bytes()
    for args in (["route"], ["route", "--annotate"], ["status"], ["dispatch-plan"]):
        code, data = run(*args)
        assert code == 1 and data["ok"] is False and "not valid UTF-8" in data["error"], args
    assert routing.read_bytes() == saved and tasks.read_bytes() == broken


def test_routing_reused_with_changed_roster_refuses_dispatch(run, squad_team, project, fake_squad):
    squad_team(("lead", "lead"))
    run("route")
    code, data = run("dispatch-plan")
    assert code == 0 and data["next"] == [] and not any("roster" in w for w in data["warnings"])
    subprocess.run([sys.executable, str(REPO / "tests/unit/fake_squad.py"), "hire", "--name", "backend", "--role",
                    "backend"], cwd=project, check=True)
    code, data = run("dispatch-plan")
    assert code == 1 and not data["ok"] and "labels" not in data
    assert "roster" in data["error"] and "backend" in data["error"] and "re-run route" in data["hint"]
    code, status = run("status")
    assert any(n.startswith("speckit.squad.route") and "roster" in n for n in status["next"])
    run("route")
    code, data = run("dispatch-plan")
    assert data["next"] == []


@pytest.mark.parametrize("mutation,reason", [
    ("same-id-path", "tasks"),
    ("same-id-title", "tasks"),
    ("added-task", "tasks"),
    ("deleted-task", "tasks"),
    ("ownership-config", "routing"),
    ("ownership-order", "routing"),
    ("roster-role", "roster"),
    ("roster-status", "roster"),
    ("legacy", "fingerprints"),
])
def test_stale_routing_requires_reroute(run, squad_team, project, mutation, reason):
    squad = squad_team(("lead", "lead"), ("backend", "backend"), ("qa", "tester"))
    feature = project / "specs/001-photo-albums"
    tasks = feature / "tasks.md"
    config = project / ".specify/extensions/squad/squad-config.yml"
    if mutation == "ownership-order":
        config.write_text('squad:\n  routing:\n    ownership:\n'
                          '      "backend/**": backend\n      "backend/src/**": qa\n', encoding="utf-8")
    code, routed = run("route")
    assert code == 0
    routing = feature / "squad-routing.json"
    before = routing.read_bytes()
    if mutation == "same-id-path":
        tasks.write_text(tasks.read_text(encoding="utf-8").replace("backend/src/models/album.py",
                                                                 "frontend/src/Album.tsx"), encoding="utf-8")
    elif mutation == "same-id-title":
        tasks.write_text(tasks.read_text(encoding="utf-8").replace("Create Album model", "Review Album model"),
                         encoding="utf-8")
    elif mutation == "added-task":
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n- [ ] T099 Add in frontend/main.js\n",
                         encoding="utf-8")
    elif mutation == "deleted-task":
        tasks.write_text("\n".join(line for line in tasks.read_text(encoding="utf-8").splitlines()
                                    if "T009" not in line), encoding="utf-8")
    elif mutation == "ownership-config":
        config.write_text(config.read_text(encoding="utf-8").replace('"backend/src/auth/**": security',
                                                                   '"backend/src/auth/**": qa'), encoding="utf-8")
    elif mutation == "ownership-order":
        config.write_text('squad:\n  routing:\n    ownership:\n'
                          '      "backend/src/**": qa\n      "backend/**": backend\n', encoding="utf-8")
    elif mutation == "roster-role":
        team = squad / "team.md"
        team.write_text(team.read_text(encoding="utf-8").replace("| Backend Developer |",
                                                               "| Frontend Developer |", 1),
                        encoding="utf-8")
    elif mutation == "roster-status":
        registry = squad / "casting/registry.json"
        data = json.loads(registry.read_text(encoding="utf-8"))
        data["agents"]["backend"]["status"] = "retired"
        registry.write_text(json.dumps(data), encoding="utf-8")
    else:
        saved = json.loads(before)
        saved.pop("input_fingerprints")
        routing.write_text(json.dumps(saved), encoding="utf-8")
        before = routing.read_bytes()

    code, status = run("status")
    assert code == 0 and any(n.startswith("speckit.squad.route") and reason in n for n in status["next"])
    assert "speckit.squad.dispatch" not in status["next"]
    code, dispatch = run("dispatch-plan")
    assert code == 1 and dispatch["ok"] is False
    assert "stale" in dispatch["error"] and reason in dispatch["error"]
    assert "speckit.squad.route" in dispatch["hint"] and "labels" not in dispatch
    assert routing.read_bytes() == before
    assert run("route")[0] == 0
    assert run("dispatch-plan")[0] == 0


def test_dispatch_refuses_unreadable_config_instead_of_using_defaults(run, squad_team, project):
    squad_team(("lead", "lead"))
    assert run("route")[0] == 0
    config = project / ".specify/extensions/squad/squad-config.yml"
    config.write_text("squad:\n  routing:\n    ownership:\n      *.sql: data\n", encoding="utf-8")
    code, data = run("dispatch-plan")
    assert code == 1 and not data["ok"] and "labels" not in data
    assert "config" in data["error"]
    code, status = run("status")
    assert code == 0 and any(n.startswith("speckit.squad.route") and "config" in n for n in status["next"])


def test_live_checkbox_progress_does_not_require_reroute(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    code, routed = run("route")
    assert code == 0
    feature = project / "specs/001-photo-albums"
    tasks = feature / "tasks.md"
    routing = feature / "squad-routing.json"
    before = routing.read_bytes()
    text = tasks.read_text(encoding="utf-8")
    text = text.replace("- [ ] T009", "- [X] T009").replace("- [x] T001", "- [ ] T001")
    tasks.write_text(text.replace("T009 ", "T009  ") + "\n", encoding="utf-8")
    code, dispatch = run("dispatch-plan")
    assert code == 0 and dispatch["next"] == []
    done = {task["task_id"]: task["done"] for task in dispatch["labels"]}
    assert done["T009"] is True and done["T001"] is False
    code, status = run("status")
    assert code == 0 and status["progress"] == {"done": 2, "total": 16}
    assert not any(n.startswith("speckit.squad.route") for n in status["next"])
    assert routing.read_bytes() == before


def _status_evidence(project):
    feature = project / "specs/001-photo-albums"
    digest = lambda name: hashlib.sha256((feature / name).read_bytes()).hexdigest()
    return {
        "schema": "speckit-squad-status/v1",
        "blockers": {"T009": {"reason": "Awaiting approval", "evidence": "review record #17"}},
        "stories": {
            "US1": {
                "approval": {
                    "source": "Approved criterion inventory in review record #12",
                    "complete": True,
                    "spec_sha256": digest("spec.md"),
                    "plan_sha256": digest("plan.md"),
                    "quickstart_sha256": digest("quickstart.md"),
                },
                "criteria": [
                    {"id": "AC1", "description": "Albums are ordered",
                     "required_checks": ["synthetic", "live"]},
                    {"id": "AC2", "description": "Output is usable on the device",
                     "required_checks": ["physical"]},
                ],
                "checks": [
                    {"criterion": "AC1", "kind": "synthetic", "result": "PASS",
                     "environment": "Python 3", "evidence": "unit test run #31"},
                    {"criterion": "AC1", "kind": "live", "result": "PASS",
                     "environment": "Firefox on Linux", "evidence": "browser run #32"},
                    {"criterion": "AC2", "kind": "physical", "result": "PASS",
                     "environment": "Named device and display", "evidence": "manual observation #33"},
                ],
            }
        },
    }


def _write_status_evidence(project, data):
    path = project / "specs/001-photo-albums/squad-status.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_status_open_tasks_are_live_plans_not_authorship(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"), ("frontend", "frontend"), ("qa", "tester"))
    _, routing = run("route")
    tasks = project / "specs/001-photo-albums/tasks.md"
    tasks.write_text(tasks.read_text(encoding="utf-8").replace("- [ ] T009", "- [X] T009")
                     .replace("- [x] T001", "- [ ] T001"), encoding="utf-8")

    code, status = run("status")
    assert code == 0 and status["progress"] == {"done": 2, "total": 16}
    assert status["ownership"]["kind"] == "planned" and status["ownership"]["source"] == "saved-routing"
    assert status["contributor_attribution"] is None
    expected_owner = next(t["agent"] for t in routing["tasks"] if t["id"] == "T001")
    open_tasks = {a["name"]: a["open_tasks"] for a in status["agents"]}
    task = next(t for t in open_tasks[expected_owner] if t["id"] == "T001")
    assert task["title"] == "Create project structure per implementation plan in backend/ and frontend/"
    assert task["blocker"] is None
    assert all(t["id"] != "T009" for items in open_tasks.values() for t in items)
    assert status["status_evidence"]["state"] == "missing"
    stories = {story["story"]: story for story in status["acceptance"]["stories"]}
    assert stories["US1"]["status"] == stories["US2"]["status"] == "INCONCLUSIVE"
    assert stories["US1"]["coverage"] == "UNKNOWN"

    out = subprocess.run([sys.executable, str(ENGINE_PATH), "status"], cwd=project, capture_output=True, text=True)
    assert out.returncode == 0 and "Planned" in out.stdout and "T001" in out.stdout
    assert "blocker: unknown" in out.stdout and "US1: INCONCLUSIVE" in out.stdout
    assert "Contributor attribution: unavailable" in out.stdout


def test_status_uses_current_suggestions_when_saved_routing_is_stale(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"), ("frontend", "frontend"))
    run("route")
    tasks = project / "specs/001-photo-albums/tasks.md"
    tasks.write_text(tasks.read_text(encoding="utf-8").replace("backend/src/models/album.py",
                                                              "frontend/src/Album.tsx"), encoding="utf-8")
    _, status = run("status")
    assert status["ownership"]["source"] == "live-suggestion"
    frontend = next(a for a in status["agents"] if a["name"] == "frontend")
    assert any(t["id"] == "T009" and "frontend/src/Album.tsx" in t["title"] for t in frontend["open_tasks"])
    assert "speckit.squad.dispatch" not in status["next"]


@pytest.mark.parametrize("damage", ["missing", "duplicate", "invalid"])
def test_status_does_not_label_damaged_routing_as_current(run, squad_team, project, damage):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    routing = project / "specs/001-photo-albums/squad-routing.json"
    saved = json.loads(routing.read_text(encoding="utf-8"))
    if damage == "missing":
        saved["tasks"].pop()
    elif damage == "duplicate":
        saved["tasks"][-1] = dict(saved["tasks"][0])
    else:
        saved["tasks"][0].pop("agent")
    routing.write_text(json.dumps(saved), encoding="utf-8")

    code, status = run("status")
    assert code == 0 and status["ownership"]["source"] == "live-suggestion"
    assert any("routing task" in warning for warning in status["warnings"])
    assert any(n.startswith("speckit.squad.route") for n in status["next"])
    assert "speckit.squad.dispatch" not in status["next"]
    assert sum(len(a["open_tasks"]) for a in status["agents"]) == 14


def test_checked_tasks_do_not_prove_story_acceptance(run, squad_team, project):
    squad_team(("lead", "lead"))
    run("route")
    tasks = project / "specs/001-photo-albums/tasks.md"
    tasks.write_text(tasks.read_text(encoding="utf-8").replace("- [ ] T", "- [X] T"), encoding="utf-8")
    _, status = run("status")
    assert status["progress"] == {"done": 16, "total": 16}
    assert all(story["status"] == "INCONCLUSIVE" for story in status["acceptance"]["stories"])


def test_status_reports_explicit_blocker_and_attested_acceptance(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    _write_status_evidence(project, _status_evidence(project))
    code, status = run("status")
    assert code == 0 and status["status_evidence"]["state"] == "available"
    backend = next(a for a in status["agents"] if a["name"] == "backend")
    task = next(t for t in backend["open_tasks"] if t["id"] == "T009")
    assert task["blocker"] == {"reason": "Awaiting approval", "evidence": "review record #17"}
    stories = {item["story"]: item for item in status["acceptance"]["stories"]}
    assert stories["US1"]["status"] == stories["US1"]["declared_result"] == "PASS"
    assert stories["US1"]["coverage"] == "ATTESTED"
    assert stories["US1"]["approval_source"] == "Approved criterion inventory in review record #12"
    assert [item["id"] for item in stories["US1"]["criteria"]] == ["AC1", "AC2"]
    assert stories["US2"]["status"] == "INCONCLUSIVE"
    out = subprocess.run([sys.executable, str(ENGINE_PATH), "status"], cwd=project, capture_output=True, text=True)
    assert out.returncode == 0 and "blocked: Awaiting approval" in out.stdout
    assert "US1: PASS" in out.stdout and "coverage: ATTESTED" in out.stdout
    assert "Firefox on Linux" in out.stdout and "browser run #32" in out.stdout
    assert "approval source:" in out.stdout and "not independently verified" in out.stdout
    _, brief = run("status", "--brief")
    assert brief["progress"] == status["progress"]
    assert all("open_tasks" not in agent for agent in brief["agents"])
    assert "stories" not in brief["acceptance"] and brief["acceptance"]["counts"]["PASS"] == 1


@pytest.mark.parametrize("change,declared,coverage", [
    ("approval-missing", "PASS", "UNKNOWN"),
    ("approval-incomplete", "PASS", "UNKNOWN"),
    ("missing-criterion-check", "INCONCLUSIVE", "ATTESTED"),
    ("synthetic-not-live", "INCONCLUSIVE", "ATTESTED"),
    ("missing-evidence", "INCONCLUSIVE", "ATTESTED"),
    ("missing-environment", "INCONCLUSIVE", "ATTESTED"),
    ("placeholder-evidence", "INCONCLUSIVE", "ATTESTED"),
    ("placeholder-description", "INCONCLUSIVE", "ATTESTED"),
    ("empty-criteria", "INCONCLUSIVE", "UNKNOWN"),
    ("missing-quickstart-approval", "PASS", "UNKNOWN"),
    ("changed-spec", "PASS", "STALE"),
    ("changed-plan", "PASS", "STALE"),
    ("changed-quickstart", "PASS", "STALE"),
])
def test_status_never_passes_without_coverage_or_criterion_evidence(run, squad_team, project,
                                                                      change, declared, coverage):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    story = sidecar["stories"]["US1"]
    if change == "approval-missing":
        story.pop("approval")
    elif change == "approval-incomplete":
        story["approval"]["complete"] = False
    elif change == "missing-criterion-check":
        story["checks"].pop()
    elif change == "synthetic-not-live":
        story["checks"] = [c for c in story["checks"] if c["kind"] != "live"]
    elif change == "missing-evidence":
        story["checks"][0].pop("evidence")
    elif change == "missing-environment":
        story["checks"][0].pop("environment")
    elif change == "placeholder-evidence":
        story["checks"][0]["evidence"] = "not executed"
    elif change == "placeholder-description":
        story["criteria"][0]["description"] = "TBD"
    elif change == "empty-criteria":
        story["criteria"] = []
        story["checks"] = []
    elif change == "missing-quickstart-approval":
        story["approval"].pop("quickstart_sha256")
    else:
        filename = {"changed-spec": "spec.md", "changed-plan": "plan.md",
                    "changed-quickstart": "quickstart.md"}[change]
        path = project / "specs/001-photo-albums" / filename
        path.write_text(path.read_text(encoding="utf-8") + "\nChanged after approval.\n", encoding="utf-8")
    _write_status_evidence(project, sidecar)

    code, status = run("status")
    assert code == 0 and status["status_evidence"]["state"] == "available"
    result = next(s for s in status["acceptance"]["stories"] if s["story"] == "US1")
    assert result["declared_result"] == declared and result["coverage"] == coverage
    assert result["status"] == "INCONCLUSIVE" and result["reasons"]
    if change == "synthetic-not-live":
        assert "live" in result["criteria"][0]["missing_checks"]


def test_status_reports_failure_and_incomplete_failure_separately(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    sidecar["stories"]["US1"]["checks"][1]["result"] = "FAIL"
    _write_status_evidence(project, sidecar)
    _, status = run("status")
    story = next(s for s in status["acceptance"]["stories"] if s["story"] == "US1")
    assert story["status"] == story["declared_result"] == "FAIL"
    assert story["criteria"][0]["result"] == "FAIL"
    sidecar["stories"]["US1"]["checks"].pop()
    _write_status_evidence(project, sidecar)
    _, status = run("status")
    story = next(s for s in status["acceptance"]["stories"] if s["story"] == "US1")
    assert story["status"] == "INCONCLUSIVE" and story["criteria"][0]["result"] == "FAIL"


@pytest.mark.parametrize("missing_field", [None, "evidence", "environment"])
def test_status_preserves_only_evidenced_failures_when_other_checks_are_missing(
        run, squad_team, project, missing_field):
    squad_team(("lead", "lead"))
    run("route")
    sidecar = _status_evidence(project)
    checks = sidecar["stories"]["US1"]["checks"]
    checks[0]["result"] = "FAIL"
    if missing_field:
        checks[0].pop(missing_field)
    checks.pop(1)  # AC1's live check is missing, regardless of the synthetic result.
    _write_status_evidence(project, sidecar)

    code, status = run("status")
    assert code == 0
    story = next(s for s in status["acceptance"]["stories"] if s["story"] == "US1")
    criterion = next(c for c in story["criteria"] if c["id"] == "AC1")
    assert story["coverage"] == "ATTESTED"
    assert story["status"] == story["declared_result"] == "INCONCLUSIVE"
    if missing_field:
        assert criterion["result"] == "INCONCLUSIVE"
        assert criterion["missing_checks"] == ["synthetic", "live"]
        assert "One or more declared criterion checks failed." not in story["reasons"]
    else:
        assert criterion["result"] == "FAIL"
        assert criterion["missing_checks"] == ["live"]
        assert "One or more declared criterion checks failed." in story["reasons"]
        out = subprocess.run([sys.executable, str(ENGINE_PATH), "status"], cwd=project,
                             capture_output=True, text=True)
        assert out.returncode == 0
        assert "US1: INCONCLUSIVE" in out.stdout and "AC1: FAIL" in out.stdout
        assert "missing/unverified: live" in out.stdout


@pytest.mark.parametrize("with_quickstart", [False, True])
def test_readme_approval_hash_example_handles_optional_quickstart(project, with_quickstart):
    feature = project / "specs/001-photo-albums"
    if not with_quickstart:
        (feature / "quickstart.md").unlink()
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    example = readme.split("For example, compute the hashes from the feature directory", 1)[1]
    snippet = example.split("```sh\n", 1)[1].split("\n```", 1)[0]
    command = shlex.split(snippet.replace("\\\n", " "))
    assert command[:2] == ["python3", "-c"]
    command[0] = sys.executable
    result = subprocess.run(command, cwd=feature, capture_output=True, text=True, check=True)
    hashes = {name: digest for digest, name in (line.split(" ", 1) for line in result.stdout.splitlines())}
    names = ["spec.md", "plan.md"] + (["quickstart.md"] if with_quickstart else [])
    assert hashes == {name: hashlib.sha256((feature / name).read_bytes()).hexdigest() for name in names}


def test_status_does_not_require_a_nonexistent_quickstart(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    sidecar["stories"]["US1"]["approval"].pop("quickstart_sha256")
    (project / "specs/001-photo-albums/quickstart.md").unlink()
    _write_status_evidence(project, sidecar)
    _, status = run("status")
    story = next(s for s in status["acceptance"]["stories"] if s["story"] == "US1")
    assert story["coverage"] == "ATTESTED" and story["status"] == "PASS"


def test_status_surfaces_stale_blocker_for_completed_task(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    sidecar["blockers"]["T001"] = sidecar["blockers"].pop("T009")
    _write_status_evidence(project, sidecar)
    _, status = run("status")
    assert status["status_evidence"]["state"] == "available"
    assert any("completed task T001" in warning for warning in status["warnings"])
    assert all(t["id"] != "T001" for agent in status["agents"] for t in agent["open_tasks"])


def test_status_accepts_a_specific_pending_blocker(run, squad_team, project):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    sidecar["blockers"]["T009"]["reason"] = "Pending API approval"
    _write_status_evidence(project, sidecar)
    _, status = run("status")
    backend = next(a for a in status["agents"] if a["name"] == "backend")
    task = next(t for t in backend["open_tasks"] if t["id"] == "T009")
    assert task["blocker"]["reason"] == "Pending API approval"


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks may require privileges")
def test_status_reports_broken_sidecar_symlink(run, squad_team, project):
    squad_team(("lead", "lead"))
    run("route")
    (project / "specs/001-photo-albums/squad-status.json").symlink_to("missing-status.json")
    code, status = run("status")
    assert code == 0 and status["status_evidence"]["state"] == "invalid"
    assert any("squad-status.json" in warning for warning in status["warnings"])


@pytest.mark.parametrize("change,description", [
    ("bad-json", "JSON"),
    ("bad-schema", "schema"),
    ("unknown-field", "unknown"),
    ("duplicate-check", "duplicate"),
    ("unknown-criterion", "criterion"),
    ("unknown-task", "T999"),
    ("bad-result", "result"),
    ("unknown-blocker-evidence", "known reason and evidence"),
    ("duplicate-json-key", "duplicate JSON key"),
])
def test_status_does_not_silently_ignore_invalid_evidence(run, squad_team, project, change, description):
    squad_team(("lead", "lead"), ("backend", "backend"))
    run("route")
    sidecar = _status_evidence(project)
    story = sidecar["stories"]["US1"]
    if change == "bad-schema":
        sidecar["schema"] = "unknown"
    elif change == "unknown-field":
        story["critera"] = []
    elif change == "duplicate-check":
        story["checks"].append(dict(story["checks"][0]))
    elif change == "unknown-criterion":
        story["checks"][0]["criterion"] = "missing"
    elif change == "unknown-task":
        sidecar["blockers"]["T999"] = sidecar["blockers"].pop("T009")
    elif change == "bad-result":
        story["checks"][0]["result"] = "MAYBE"
    elif change == "unknown-blocker-evidence":
        sidecar["blockers"]["T009"]["evidence"] = "unknown"
    path = _write_status_evidence(project, sidecar)
    if change == "bad-json":
        path.write_text('{"schema": ', encoding="utf-8")
    elif change == "duplicate-json-key":
        path.write_text('{"schema":"speckit-squad-status/v1","schema":"speckit-squad-status/v1"}',
                        encoding="utf-8")

    code, status = run("status", "--brief")
    assert code == 0 and status["progress"] == {"done": 2, "total": 16}
    assert status["status_evidence"]["state"] == "invalid"
    assert description.lower() in status["status_evidence"]["error"].lower()
    assert any("squad-status.json" in warning for warning in status["warnings"])
    assert run("dispatch-plan")[0] == 0


def test_route_preserves_bytes_mtime_and_timestamp_on_noop(run, engine, squad_team, project, monkeypatch):
    squad_team(("lead", "lead"), ("backend", "backend"))
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-12-01T10:00:00Z")
    code, first = run("route", "--annotate")
    assert code == 0 and first["annotated"] == 16
    feature = project / "specs/001-photo-albums"
    routing = feature / "squad-routing.json"
    tasks = feature / "tasks.md"
    before, annotated = routing.read_bytes(), tasks.read_bytes()
    sentinel = 1_700_000_000_000_000_000
    os.utime(routing, ns=(sentinel, sentinel))
    os.utime(tasks, ns=(sentinel, sentinel))
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-12-02T10:00:00Z")
    for args in (["route"], ["route", "--annotate"]):
        code, again = run(*args)
        assert code == 0 and again["generated_at"] == first["generated_at"]
        assert routing.read_bytes() == before and routing.stat().st_mtime_ns == sentinel
        assert tasks.read_bytes() == annotated and tasks.stat().st_mtime_ns == sentinel
        if "--annotate" in args:
            assert again["annotated"] == 0
    tasks.write_text(tasks.read_text(encoding="utf-8").replace("backend/src/models/album.py",
                                                             "frontend/src/Album.tsx"), encoding="utf-8")
    code, changed = run("route")
    assert code == 0 and changed["generated_at"] == "2026-12-02T10:00:00Z"
    assert routing.read_bytes() != before
    assert changed["input_fingerprints"]["tasks"] != first["input_fingerprints"]["tasks"]


def test_infer_team_fresh_project_has_lead_only(run, fake_squad, project):
    shutil.rmtree(project / "specs")
    (project / ".specify/feature.json").unlink()
    code, result = run("infer-team", "--out", PLAN)
    assert code == 0 and result["features_scanned"] == []
    assert [(a["name"], a["role"]) for a in result["proposal"]["agents"]] == [("lead", "lead")]
    assert result["proposal"]["add"] == [{"name": "lead", "role": "lead", "domains": ["architecture", "triage"]}]
    assert json.loads((project / PLAN).read_text(encoding="utf-8"))["proposal"] == result["proposal"]
    assert not (project / "specs").exists()


def test_apply_team_keeps_crlf_routing_md(run, squad_team, project):
    squad = squad_team(("lead", "lead"))
    routing = squad / "routing.md"
    routing.write_bytes(routing.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (project / "plan.json").write_text(json.dumps({"proposal": {"add": []}}), encoding="utf-8")
    code, data = run("apply-team", "--plan", "plan.json", "--yes")
    raw = routing.read_bytes()
    assert code == 0 and data["routing"]["changed"]
    assert b"(Spec Kit) | lead |" in raw and raw.count(b"\n") == raw.count(b"\r\n")


def test_squad_cli_quoted_path_and_windows_split(engine, tmp_path):
    cli = tmp_path / "Program Files" / "squad.py"
    cli.parent.mkdir()
    cli.write_text("", encoding="utf-8")
    resolved = engine.resolve_squad_cli(tmp_path, {"SQUAD_CLI": f'"{cli}"'})
    assert resolved.argv == [sys.executable, str(cli)]
    parts = engine._split_command(r'"C:\Program Files\nodejs\node.exe" "C:\a b\squad.mjs" --x', posix=False)
    assert parts == [r"C:\Program Files\nodejs\node.exe", r"C:\a b\squad.mjs", "--x"]


def test_error_contract(run, fake_squad):
    code, data = run("route", "--feature-dir", "specs/999-missing")
    assert code == 1 and data["ok"] is False and data["error"] and "hint" in data
    code, data = run("dispatch-plan")
    assert code == 1 and "route" in data["hint"]
    code, data = run("apply-team")  # missing --plan
    assert code == 1 and data["ok"] is False


def test_missing_squad_cli(run, project, monkeypatch):
    monkeypatch.setenv("PATH", str(project))  # no squad, no node
    code, data = run("context")
    assert code == 0 and data["squad"]["cli"] is None and any("squad CLI not found" in w for w in data["warnings"])


LAUNCHERS = [
    pytest.param([str(REPO / "scripts/bash/squad-bridge.sh")], id="bash",
                 marks=pytest.mark.skipif(sys.platform == "win32", reason="the bash launcher targets POSIX shells")),
    pytest.param(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(REPO / "scripts/powershell/squad-bridge.ps1")],
                 id="pwsh", marks=pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")),
]


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_launcher_text_json_and_utf8(project, squad_team, launcher):
    squad_team(("lead", "lead"))
    plan = project / "specs/001-photo-albums/plan.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\n## Technical Context\n**Storage**: PostgreSQL \u2014 caf\u00e9 \u2713\n",
                    encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="cp1252")  # a legacy code page (Windows default) must not break output
    out = subprocess.run(launcher + ["route"], cwd=project, capture_output=True, env=env)
    text = out.stdout.decode("utf-8")
    assert out.returncode == 0 and "T001" in text and "unrouted" in text
    out = subprocess.run(launcher + ["infer-team", "--json"], cwd=project, capture_output=True, env=env)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout.decode("utf-8"))
    assert data["ok"] and "PostgreSQL \u2014 caf\u00e9 \u2713" in json.dumps(data, ensure_ascii=False)


def test_status_brief(project, fake_squad):
    out = subprocess.run([sys.executable, str(ENGINE_PATH), "status", "--brief", "--json"], cwd=project,
                         capture_output=True, text=True, encoding="utf-8")
    data = json.loads(out.stdout)
    assert out.returncode == 0 and "retire_candidates" not in data and data["squad_initialized"] is False
    assert data["next"][0] == "speckit.squad.init"
