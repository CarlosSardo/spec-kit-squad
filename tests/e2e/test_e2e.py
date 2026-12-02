"""Runs tests/e2e/run.sh from pytest, so the end-to-end suite shows up in VS Code's Testing view.

Each case builds a real Spec Kit project, installs this extension and drives the real Squad CLI
(bash and PowerShell launchers, both including the SDK-mode scenario). It takes minutes and needs
bash, git, jq, python3, squad >= 2.0.0 and uvx (or `specify` with SPECKIT_REF=local); pwsh for `ps`.
Cases skip when a tool is missing. Deselect with: pytest -m "not e2e".
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RUN_SH = Path(__file__).resolve().parent / "run.sh"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform == "win32", reason="run.sh needs a POSIX shell"),
]


def _missing_tools(script_type):
    if os.environ.get("SPECIFY"):
        specify = shlex.split(os.environ["SPECIFY"])[0]
    else:
        specify = "specify" if os.environ.get("SPECKIT_REF") == "local" else "uvx"
    squad = (shlex.split(os.environ.get("SQUAD_CLI", "")) or ["squad"])[0]
    tools = ["bash", "git", "jq", "python3", specify, squad] + (["pwsh"] if script_type == "ps" else [])
    return [tool for tool in tools if shutil.which(tool) is None]


@pytest.mark.parametrize("script_type", ["sh", "ps"])
def test_run_sh(script_type, tmp_path):
    missing = _missing_tools(script_type)
    if missing:
        pytest.skip("missing tools: " + ", ".join(missing))
    env = dict(os.environ, SCRIPT_TYPE=script_type, RUN_SDK="1", KEEP="0", E2E_TMPDIR=str(tmp_path))
    proc = subprocess.run(["bash", str(RUN_SH)], env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=1800)
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    summary = re.search(r"Summary: (\d+) passed, (\d+) failed", proc.stdout)
    failures = [line.strip() for line in proc.stdout.splitlines() if line.lstrip().startswith("FAIL ")]
    assert proc.returncode == 0 and summary and summary.group(2) == "0", "\n".join(
        [summary.group(0) if summary else f"run.sh exited {proc.returncode} without a summary"] + failures)
