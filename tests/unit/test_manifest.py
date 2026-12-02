"""extension.yml and the files it references are consistent: what Spec Kit's installer and the catalog rely on."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
COMMANDS = ("init", "sync", "route", "dispatch", "decisions", "status")


# squad_bridge is registered in sys.modules by tests/conftest.py.
@pytest.fixture(scope="module")
def manifest():
    from squad_bridge import load_yaml_subset

    return load_yaml_subset((REPO / "extension.yml").read_text(encoding="utf-8"))


def _command_names(manifest):
    names = []
    for cmd in manifest["provides"]["commands"]:
        names.append(cmd["name"])
        names.extend(cmd.get("aliases") or [])
    return names


def _frontmatter(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0] == "---", f"{path.name}: no frontmatter"
    end = lines.index("---", 1)
    return "\n".join(lines[1:end])


@pytest.mark.parametrize("field", [
    "schema_version", "extension.id", "extension.name", "extension.version", "extension.description",
    "extension.author", "extension.repository", "extension.license", "requires.speckit_version",
])
def test_required_field(manifest, field):
    value = manifest
    for key in field.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    assert value not in (None, ""), f"missing required field {field}"


def test_version_is_semver(manifest):
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["extension"]["version"])


def test_engine_version_matches_manifest(manifest, engine):
    assert engine.ENGINE_VERSION == manifest["extension"]["version"], \
        "ENGINE_VERSION is bumped by .releaserc.json prepareCmd together with extension.yml"


def test_speckit_minimum_matches_ci(manifest):
    workflow = (REPO / ".github/workflows/test.yml").read_text(encoding="utf-8")
    match = re.search(r"^\s*SPECKIT_MIN_REF:\s*[\"']?v?([\d.]+)", workflow, re.M)
    assert match, "SPECKIT_MIN_REF not found in .github/workflows/test.yml"
    assert manifest["requires"]["speckit_version"] == f">={match.group(1)}", \
        "bump requires.speckit_version and SPECKIT_MIN_REF together"


def test_requires_squad_v2(manifest):
    squad = [t for t in manifest["requires"]["tools"] if t["name"] in ("squad", "@bradygaster/squad-cli")]
    assert len(squad) == 1 and str(squad[0]["version"]).startswith(">=2.")


def test_command_names(manifest):
    ext_id = manifest["extension"]["id"]
    names = _command_names(manifest)
    bad = [n for n in names if not re.fullmatch(rf"speckit\.{re.escape(ext_id)}\.[a-z][a-z0-9-]*", n)]
    assert not bad, f"command names must match speckit.{ext_id}.<cmd>: {bad}"
    assert len(names) == len(set(names)), "duplicate command names or aliases"
    missing = [c for c in COMMANDS if f"speckit.{ext_id}.{c}" not in names]
    assert not missing, f"missing commands: {missing}"


def test_hooks_reference_known_commands(manifest):
    names = set(_command_names(manifest))
    for event, hooks in manifest["hooks"].items():
        for hook in hooks if isinstance(hooks, list) else [hooks]:
            assert hook["command"] in names, f"hook {event} references unknown command {hook['command']}"


def test_referenced_files_exist(manifest):
    provides = manifest["provides"]
    files = [c["file"] for c in provides["commands"]]
    files += [s["file"] for s in provides.get("scripts") or []]
    files += [c["template"] for c in provides.get("config") or []]
    files += ["templates/skills/speckit-workflow/SKILL.md", ".extensionignore"]
    missing = [f for f in files if not (REPO / f).is_file()]
    assert not missing, f"missing files: {missing}"


def test_command_frontmatter(manifest):
    from squad_bridge import load_yaml_subset

    for cmd in manifest["provides"]["commands"]:
        path = REPO / cmd["file"]
        front = load_yaml_subset(_frontmatter(path))
        assert front.get("description"), f"{cmd['file']}: frontmatter needs a description"
        scripts = front.get("scripts") or {}
        if "{SCRIPT}" in path.read_text(encoding="utf-8"):
            assert scripts, f"{cmd['file']} uses {{SCRIPT}} without a scripts: block"
        for kind, line in scripts.items():
            script = line.split()[0]
            assert (REPO / script).is_file(), f"{cmd['file']} scripts.{kind} references missing {script}"


def _ignored(patterns, entry):
    name = entry.strip("/")
    return any(p.strip("/") == name for p in patterns)


def test_extensionignore_keeps_dev_files_out():
    lines = (REPO / ".extensionignore").read_text(encoding="utf-8").splitlines()
    patterns = [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    for entry in (".git/", "tests/", ".github/", ".squad/", ".mcp.json", ".copilot/", ".vscode/", ".releaserc.json"):
        assert _ignored(patterns, entry), f".extensionignore must exclude {entry}"
    for entry in ("scripts/", "templates/", "commands/"):
        assert not _ignored(patterns, entry), f".extensionignore must not exclude {entry}"
