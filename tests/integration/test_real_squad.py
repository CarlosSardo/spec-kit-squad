"""apply-team, route and status against the real Squad CLI (skipped when `squad` is not on PATH).

Faster than tests/e2e: no Spec Kit install, only the engine plus a real `squad`.
"""

import json
import shutil
import subprocess

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.skipif(shutil.which("squad") is None or shutil.which("git") is None,
                                reason="real squad CLI (and git) required")]


def test_real_squad_apply_team_route_status(project, run, monkeypatch):
    monkeypatch.delenv("SQUAD_CLI", raising=False)
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    plan = ".specify/extensions/squad/team-plan.json"
    code, proposal = run("infer-team", "--out", plan)
    assert code == 0
    code, applied = run("apply-team", "--plan", plan, "--yes")
    assert code == 0, applied
    assert applied["health"]["status"] in ("pass", "warn")
    assert {h["name"] for h in applied["hired"]} == {a["name"] for a in proposal["proposal"]["add"]}

    health = subprocess.run(["squad", "health", "--json"], cwd=project, capture_output=True, text=True)
    assert json.loads(health.stdout[health.stdout.index("{"):])["status"] == "pass"
    routing = (project / ".squad/routing.md").read_text(encoding="utf-8")
    assert "speckit-squad:routing:start" in routing

    code, again = run("infer-team")
    assert again["proposal"]["add"] == [] and again["proposal"]["retire_candidates"] == []
    code, routed = run("route", "--annotate")
    assert code == 0 and not [t for t in routed["tasks"] if t["agent"] not in routed["roster"]]
    code, status = run("status")
    assert code == 0 and status["health"]["status"] == "pass"
