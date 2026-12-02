"""Unit-test fixtures: the Squad CLI is replaced by tests/unit/fake_squad.py through SQUAD_CLI.

    uv run --no-project --with pytest python -m pytest tests/unit -q

Shared fixtures (engine, project, run) are in tests/conftest.py; tests/integration uses a real ``squad``.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FAKE_SQUAD = Path(__file__).resolve().parent / "fake_squad.py"


@pytest.fixture
def fake_squad(tmp_path, monkeypatch):
    """Point SQUAD_CLI at the fake CLI; returns a function reading the call log."""
    log = tmp_path / "squad-calls.log"
    monkeypatch.setenv("SQUAD_CLI", str(FAKE_SQUAD))
    monkeypatch.setenv("FAKE_SQUAD_LOG", str(log))

    def calls():
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]

    return calls


@pytest.fixture
def squad_team(project, fake_squad):
    """Initialize .squad/ with the fake CLI and hire the given (name, role) pairs."""

    def _team(*members):
        env = dict(os.environ)
        subprocess.run([sys.executable, str(FAKE_SQUAD), "init", "--client", "copilot"], cwd=project, env=env,
                       check=True)
        for name, role in members:
            subprocess.run([sys.executable, str(FAKE_SQUAD), "hire", "--name", name, "--role", role],
                           cwd=project, env=env, check=True, stdout=subprocess.DEVNULL)
        return project / ".squad"

    return _team
