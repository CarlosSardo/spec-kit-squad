import shutil
import subprocess

import pytest


def _git_init(path, branch):
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=path, check=True)


def test_resolution_order(engine, project):
    specs = project / "specs"
    f1, f2 = specs / "001-photo-albums", specs / "002-smart-tagging"
    env = {"SPECIFY_FEATURE_DIRECTORY": "specs/002-smart-tagging", "SPECIFY_FEATURE": "001-photo-albums"}

    assert engine.resolve_feature(project, "specs/001-photo-albums", env) == (f1.resolve(), "--feature-dir")
    assert engine.resolve_feature(project, None, env) == (f2.resolve(), "SPECIFY_FEATURE_DIRECTORY")
    # feature.json (points at 001) beats SPECIFY_FEATURE
    env.pop("SPECIFY_FEATURE_DIRECTORY")
    env["SPECIFY_FEATURE"] = "002-smart-tagging"
    assert engine.resolve_feature(project, None, env) == (f1.resolve(), ".specify/feature.json")
    (project / ".specify" / "feature.json").unlink()
    assert engine.resolve_feature(project, None, env) == (f2.resolve(), "SPECIFY_FEATURE")
    # no hints at all -> latest numbered feature
    assert engine.resolve_feature(project, None, {}) == (f2.resolve(), "latest-numbered")


def test_feature_json_absolute_path(engine, project):
    target = (project / "specs" / "002-smart-tagging").resolve()
    (project / ".specify" / "feature.json").write_text('{"feature_directory": "%s"}' % target.as_posix(), encoding="utf-8")
    assert engine.resolve_feature(project, None, {}) == (target, ".specify/feature.json")


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_git_branch_exact_and_prefix(engine, project):
    (project / ".specify" / "feature.json").unlink()
    _git_init(project, "001-photo-albums")
    assert engine.resolve_feature(project, None, {})[1] == "git-branch"
    prefix_project = project.parent / "prefix-project"
    shutil.copytree(project, prefix_project, ignore=shutil.ignore_patterns(".git"))
    _git_init(prefix_project, "feature/001-other-name")
    path, source = engine.resolve_feature(prefix_project, None, {})
    assert path.name == "001-photo-albums" and source == "git-branch-prefix"


def test_missing_feature_dir_is_an_error(engine, project):
    with pytest.raises(engine.BridgeError):
        engine.resolve_feature(project, "specs/999-nope", {})


def test_list_features_includes_nested_scope(engine, project):
    nested = project / "specs" / "mobile" / "003-offline"
    nested.mkdir(parents=True)
    (nested / "spec.md").write_text("# x\n", encoding="utf-8")
    names = [p.name for p in engine.list_features(project)]
    assert names == ["001-photo-albums", "002-smart-tagging", "003-offline"]


def test_parse_tasks_fixture(engine, project):
    tasks = engine.parse_tasks((project / "specs/001-photo-albums/tasks.md").read_text(encoding="utf-8"))
    ids = [t["id"] for t in tasks]
    assert ids == [f"T{n:03d}" for n in range(1, 17)]  # T999 inside the HTML comment is ignored
    by = {t["id"]: t for t in tasks}
    assert by["T001"]["done"] and by["T013"]["done"] and not by["T002"]["done"]
    assert by["T002"]["parallel"] and not by["T004"]["parallel"]
    assert by["T009"]["story"] == "US1" and by["T014"]["story"] == "US2" and by["T001"]["story"] is None
    assert by["T009"]["title"] == "Create Album model in backend/src/models/album.py"
    assert by["T009"]["paths"] == ["backend/src/models/album.py"]
    assert by["T009"]["phase"].startswith("Phase 3: User Story 1")
    assert by["T001"]["paths"] == ["backend/", "frontend/"]
    # URL routes are not file paths
    assert by["T014"]["paths"] == []
    assert by["T007"]["paths"] == ["backend/tests/contract/test_albums.py"]


@pytest.mark.parametrize("text,expected", [
    ("Add workflow in .github/workflows/ci.yml", [".github/workflows/ci.yml"]),
    ("Add Dockerfile and docker-compose.yml", ["Dockerfile", "docker-compose.yml"]),
    ("Add Dockerfile.prod", ["Dockerfile.prod"]),
    ("Update README.md, see https://example.com/docs/x.md", ["README.md"]),
    ("See https://example.com/docs/main.js?source=readme then edit app.js", ["app.js"]),
    ("Support read/write and UI/UX flows", []),
    ("Support pause/resume/restart and food/loss/victory with Node.js", []),
    ("Update Node.js and Express.js runtime versions", []),
    ("Use alpha/beta/gamma/delta and Runtime.js features", []),
    ("Update app.js, test.js and index.html", ["app.js", "test.js", "index.html"]),
    ("Edit `Custom.js` and `custom/runtime/cache`", ["Custom.js", "custom/runtime/cache"]),
    ("Edit `src/app.py` and src/lib/", ["src/app.py", "src/lib/"]),
    ("Bump version to 1.2.3", []),
    ("Contract test for GET /api/albums in tests/contract/albums.test.ts", ["tests/contract/albums.test.ts"]),
    ("Implement POST /api/v1/albums/ and /api/albums/{id}/photos.json in backend/src/api/albums.py",
     ["backend/src/api/albums.py"]),
    ("Use helpers from backend/src/lib/util.py in tests/unit/test_util.py",
     ["tests/unit/test_util.py", "backend/src/lib/util.py"]),
])
def test_extract_paths(engine, text, expected):
    assert engine.extract_paths(text) == expected


def test_annotate_skips_tasks_in_comment_blocks(engine):
    text = "<!--\n- [ ] T001 Example task in src/a.py\n-->\n- [ ] T001 Real task in src/a.py\n"
    assert [t["line"] for t in engine.parse_tasks(text)] == [4]
    out, changed = engine.annotate_tasks(text, {"T001": "backend"})
    assert changed == 1 and out.splitlines()[1] == "- [ ] T001 Example task in src/a.py"
    assert out.splitlines()[3].endswith("<!-- squad:agent=backend -->")


def test_annotate_is_idempotent_and_preserves_layout(engine):
    text = ("# Tasks\r\n\r\n- [ ] T001 [P] Do a in src/a.py\r\n"
            "- [x] T002 Do b <!-- squad:agent=old -->\r\nnot a task\r\n")
    once, changed = engine.annotate_tasks(text, {"T001": "backend", "T002": "lead"})
    assert changed == 2
    assert "- [ ] T001 [P] Do a in src/a.py <!-- squad:agent=backend -->\r\n" in once
    assert "- [x] T002 Do b <!-- squad:agent=lead -->\r\n" in once
    assert once.count("squad:agent=") == 2 and once.endswith("not a task\r\n")
    twice, changed2 = engine.annotate_tasks(once, {"T001": "backend", "T002": "lead"})
    assert twice == once and changed2 == 0
    # annotations never leak into parsed titles
    assert [t["title"] for t in engine.parse_tasks(once)] == ["Do a in src/a.py", "Do b"]
