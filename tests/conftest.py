"""Fixtures shared by tests/unit and tests/integration: the engine loaded in-process and a fixture project.

    python3 -m pytest -m "not e2e"     # unit + real-Squad integration (fast)
    python3 -m pytest tests/unit -q    # fake Squad CLI only, no network

The fake Squad CLI fixtures live in tests/unit/conftest.py.
"""

import importlib.util
import io
import json
import os
import shutil
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ENGINE_PATH = REPO / "scripts" / "python" / "squad_bridge.py"
FIXTURE_PROJECT = REPO / "tests" / "fixtures" / "project"


def _load_engine():
    spec = importlib.util.spec_from_file_location("squad_bridge", ENGINE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["squad_bridge"] = module
    spec.loader.exec_module(module)
    return module


ENGINE = _load_engine()


@pytest.fixture
def engine():
    return ENGINE


@pytest.fixture(autouse=True)
def clean_env(request, monkeypatch):
    """Isolate engine tests from the developer's Spec Kit / Squad environment (e2e keeps it)."""
    if request.node.get_closest_marker("e2e"):
        return
    for key in list(os.environ):
        if key.startswith(("SPECKIT_SQUAD_", "SPECIFY_", "FAKE_SQUAD_")) or key in ("SQUAD_CLI", "SQUAD_ALLOW_NPX"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A copy of tests/fixtures/project; cwd is set to it."""
    dest = tmp_path / "project"
    shutil.copytree(FIXTURE_PROJECT, dest)
    monkeypatch.chdir(dest)
    return dest


@pytest.fixture
def run(project):
    """Run the engine in-process: run(*args) -> (exit_code, parsed JSON)."""

    def _run(*args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ENGINE.main(list(args) + ["--json"])
        return code, json.loads(buf.getvalue())

    return _run
