#!/usr/bin/env python3
"""Minimal fake of the squad CLI (v2.0.0) for unit tests.

Implements: --version, roles, init, hire/cast, roster add, copilot, health --json,
build --check. State lives in ./.squad like the real CLI. Every invocation is
appended (as a JSON array) to the file named by $FAKE_SQUAD_LOG, if set.
Set FAKE_SQUAD_ROLES to a comma-separated list to restrict `squad roles`.
Set FAKE_SQUAD_BUILD_FAIL=1 to make `build` (and `build --check`) fail like squad 2.0.0 on a fresh `init --sdk`;
FAKE_SQUAD_BUILD_FAIL=check fails only `build --check` (stale markdown that `squad build` regenerates).
Set FAKE_SQUAD_HIRE_FAIL to a comma-separated list of agent names (or 1 for all) to make `hire` fail for them.
"""
import json
import os
import re
import sys
from pathlib import Path

ROLES = {
    "lead": "Lead / Architect", "frontend": "Frontend Developer", "backend": "Backend Developer",
    "fullstack": "Full-Stack Developer", "reviewer": "Code Reviewer", "tester": "Test Engineer",
    "security": "Security Engineer", "data": "Data Engineer", "ai": "AI / ML Engineer",
    "fact-checker": "Fact Checker", "devops": "DevOps Engineer", "docs": "Technical Writer",
    "designer": "UI/UX Designer", "game-developer": "Game Developer",
}

TEAM_MD = """# Squad Team

> fixture

## Coordinator

| Name | Role | Notes |
|------|------|-------|
| Squad | Coordinator | Routes work. |

## Members

| Name | Role | Charter | Status |
|------|------|---------|--------|

## Built-in Support Agents

| Name | Role | Charter | Status |
|------|------|---------|--------|
| Scribe | Decision Merger | `.squad/agents/scribe/charter.md` | 📋 Silent |
| Ralph | Work Monitor | `.squad/agents/ralph/charter.md` | 🔄 Monitor |

## Project Context

- **Project:** fixture
"""

ROUTING_MD = """# Work Routing

How to decide who handles what.

## Routing Table

| Work Type | Route To | Examples |
|-----------|----------|----------|

Add rows only for registered agents.

## Issue Routing

| Label | Action | Who |
|-------|--------|-----|
| `squad` | Triage | Lead |
"""


def log(argv):
    path = os.environ.get("FAKE_SQUAD_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(argv) + "\n")


def opt(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def squad():
    return Path.cwd() / ".squad"


def registry():
    p = squad() / "casting" / "registry.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"agents": {}}


def health():
    checks = []
    team = squad() / "team.md"
    if not team.is_file():
        checks.append({"id": "team", "status": "fail", "message": "no .squad/team.md"})
    else:
        reg = registry()["agents"]
        checks.append({"id": "registry", "status": "pass" if reg else "fail", "message": f"{len(reg)} agents"})
        routing = (squad() / "routing.md").read_text(encoding="utf-8")
        bad = []
        for line in routing.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if line.startswith("|") and len(cells) >= 2 and "(Spec Kit)" in cells[0] and cells[1] not in reg:
                bad.append(cells[1])
        checks.append({"id": "routing", "status": "fail" if bad else "pass", "message": ",".join(bad)})
    status = "fail" if any(c["status"] == "fail" for c in checks) else "pass"
    print(json.dumps({"schema": "squad-health/v1", "status": status, "checks": checks}, indent=2))
    return 1 if status == "fail" else 0


def main(argv):
    log(argv)
    if not argv:
        return 1
    cmd = argv[0]
    if cmd in ("--version", "-v", "version"):
        print("2.0.0")
        return 0
    if cmd == "roles":
        allowed = os.environ.get("FAKE_SQUAD_ROLES")
        allowed = set(allowed.split(",")) if allowed else set(ROLES)
        print("\n📋 Built-in Roles\n\n  Software Development:")
        for rid, title in ROLES.items():
            if rid in allowed:
                print(f"    🔧  {rid:<13} {title:<21} \"tagline\"")
        return 0
    if cmd == "init":
        s = squad()
        (s / "casting").mkdir(parents=True, exist_ok=True)
        (s / "team.md").write_text(TEAM_MD, encoding="utf-8")
        (s / "routing.md").write_text(ROUTING_MD, encoding="utf-8")
        (s / "casting" / "registry.json").write_text(json.dumps({"agents": {}}), encoding="utf-8")
        (s / "config.json").write_text(json.dumps({"version": 1, "clients": [opt(argv, "--client", "copilot")]}),
                                       encoding="utf-8")
        return 0
    if cmd in ("hire", "cast"):
        name, role = opt(argv, "--name"), opt(argv, "--role")
        hire_fail = os.environ.get("FAKE_SQUAD_HIRE_FAIL", "")
        if hire_fail == "1" or name in hire_fail.split(","):
            print(f"✗ Failed to hire {name}: simulated failure", file=sys.stderr)
            return 1
        reg = registry()
        if not name or name in reg["agents"]:
            print(f"Agent {name} already exists", file=sys.stderr)
            return 1
        title = ROLES.get(role, role)
        reg["agents"][name] = {"persistent_name": name, "role": title, "status": "active"}
        (squad() / "casting" / "registry.json").write_text(json.dumps(reg, indent=2), encoding="utf-8")
        team = (squad() / "team.md").read_text(encoding="utf-8")
        row = f"| {name} | {title} | `.squad/agents/{name}/charter.md` | ✅ Active |\n"
        team = re.sub(r"(## Members\n\n(?:\|.*\n)+)", lambda m: m.group(1) + row, team, count=1)
        (squad() / "team.md").write_text(team, encoding="utf-8")
        (squad() / "agents" / name).mkdir(parents=True, exist_ok=True)
        (squad() / "agents" / name / "charter.md").write_text(f"# {name}\n", encoding="utf-8")
        return 0
    if cmd == "copilot":
        team = (squad() / "team.md").read_text(encoding="utf-8")
        team += "\n## Coding Agent\n\n| Name | Role | Charter | Status |\n|---|---|---|---|\n" \
                "| @copilot | Coding Agent | — | 🤖 Coding Agent |\n"
        (squad() / "team.md").write_text(team, encoding="utf-8")
        return 0
    if cmd == "health":
        return health()
    if cmd == "build" and os.environ.get("FAKE_SQUAD_BUILD_FAIL") in ("1", "check" if "--check" in argv else "1"):
        print("✗ Failed to load squad.config.ts: Expected ';', '}' or <eof>", file=sys.stderr)
        return 1
    if cmd in ("roster", "build"):
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # the real CLI (Node) always writes UTF-8
    sys.exit(main(sys.argv[1:]))
