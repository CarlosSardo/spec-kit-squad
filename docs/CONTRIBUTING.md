# Contributing to spec-kit-squad

## Prerequisites

- Python 3.11 or later (the engine uses only the standard library; PyYAML is optional)
- [Spec Kit](https://github.github.io/spec-kit/), latest release (`>=1.4.7`)
- [Squad CLI](https://github.com/github/squad) `>=2.0.0`: `npm i -g @bradygaster/squad-cli`
- Bash. PowerShell 7 (`pwsh`) is needed only to test the `.ps1` wrapper (`run.sh --ps`).

To try the latest Spec Kit without changing your global install:

```bash
uvx --from git+https://github.com/github/spec-kit.git@v1.4.7 specify version
```

## Development setup

1. Fork and clone the repository, then create a branch:
   `git checkout -b feat/my-change`.
2. Install your checkout into a scratch Spec Kit project:

   ```bash
   mkdir ../sk-sandbox && cd ../sk-sandbox
   git init
   specify init . --integration copilot
   specify extension add github
   specify extension add --dev ../spec-kit-squad
   specify extension list
   ```

3. Exercise the engine directly:

   ```bash
   python3 .specify/extensions/squad/scripts/python/squad_bridge.py context --json
   ```

   After you edit the extension, re-run `specify extension add --dev ... --force`
   to refresh the installed copy.

## Repository layout

```text
spec-kit-squad/
├── extension.yml                 # Manifest: commands, aliases, hooks, requirements
├── squad-config.template.yml     # Config template (copied to squad-config.yml)
├── commands/                     # Agent prompts, one per speckit.squad.* command
│                                 # (init, sync, route, dispatch, decisions, status)
├── scripts/
│   ├── python/squad_bridge.py    # Engine: context, infer-team, apply-team, route,
│   │                             # dispatch-plan, decisions, status
│   ├── bash/squad-bridge.sh      # Wrapper: finds python3/python, forwards args
│   └── powershell/squad-bridge.ps1
├── templates/
│   └── skills/speckit-workflow/SKILL.md   # Installed into .squad/skills/
├── tests/
│   ├── conftest.py               # Shared fixtures: in-process engine, fixture project
│   ├── fixtures/project/         # Sample project with two features (all test levels)
│   ├── unit/                     # Engine tests against a fake Squad CLI (fast, offline)
│   ├── integration/              # Engine against the real Squad CLI (no Spec Kit)
│   └── e2e/
│       ├── run.sh                # specify + squad + installed extension, ~200 checks
│       └── test_e2e.py           # Runs run.sh from pytest / VS Code (sh and ps)
├── docs/                         # Developer docs (not installed)
├── .github/                      # CI, catalog submission (not installed)
├── .extensionignore              # Paths excluded from the installed copy
└── README.md                     # User guide (installed)
```

Command files declare their engine call in frontmatter:

```yaml
scripts:
  sh: scripts/bash/squad-bridge.sh <subcommand> --json
  ps: scripts/powershell/squad-bridge.ps1 <subcommand> --json
```

The prompt body consumes the result through `{SCRIPT}`. Additional engine
calls in the body use the installed path
`.specify/extensions/squad/scripts/...`. Keep the deterministic logic in the
engine and leave only judgment calls to the prompt.

### Engine contract

```bash
python3 scripts/python/squad_bridge.py <subcommand> [--json] [--repo-root PATH] [--feature-dir PATH]
```

| Exit code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | Usage or prerequisite error. Prints `{"ok": false, "error": …, "hint": …}`. |
| `2` | The `squad health --json` gate failed |
| `3` | `apply-team` partly applied: health passed, but a Squad command (`hire`, `roster add`, `build`) failed. Prints `failed_actions`. |

The Squad CLI is resolved from `$SQUAD_CLI`, then `squad` on `PATH`, then
`.squad/squad.mjs`, then `npx -y @bradygaster/squad-cli@2.0.0` (only when
`SQUAD_ALLOW_NPX=1`).

Flags with side effects:

- `apply-team` is a dry run unless you pass `--yes`. `--retire <name>` is
  repeatable (`--retire a --retire b`). Squad 2.0.0 has no retire CLI, so
  retirements come back as `status: "manual"` entries with the steps to follow.
- `decisions --write-inbox` writes only on the `local`/`worktree` backends. It
  skips titles already in `.squad/decisions.md` or the inbox. Pass `--only <title>`
  (repeatable) to write only the entries the user confirmed.

Rules the engine must keep:

- Change the team only through the Squad CLI (`squad init`, `squad hire`,
  `squad roster add`). Never hand-edit `team.md` rosters or `casting/*.json`.
- Edit `routing.md` only inside the `speckit-squad:routing` markers, and only
  for registered agents.
- Hire no one in SDK mode (`squad.config.ts` exists).
- Write no runtime state directly unless `.squad/config.json` `stateBackend` is
  `local` or `worktree`.

## Running tests

The tests come in three levels. Each one skips cleanly when a tool it needs
is missing.

| Level | Folder | Needs | Time |
| --- | --- | --- | --- |
| Unit | `tests/unit` | Python 3.11+ and pytest (Squad is faked) | seconds |
| Integration | `tests/integration` | plus `squad` >= 2.0.0 and git | seconds |
| E2E | `tests/e2e` | plus uv/uvx (Spec Kit), jq, and pwsh for the `ps` case | about a minute |

```bash
# Unit tests (no network, no squad needed)
uv run --no-project --with pytest python -m pytest tests/unit -q

# Unit + integration (fast); drop -m to include the e2e cases too
uv run --no-project --with-requirements requirements-dev.txt python -m pytest -m "not e2e"

# E2E directly (needs uv/uvx, squad >= 2.0.0, git, and jq)
tests/e2e/run.sh             # Spec Kit v1.4.7 via uvx
tests/e2e/run.sh --sdk       # also run the SDK-mode scenario
tests/e2e/run.sh --ps        # `--script ps` project, engine via the pwsh wrapper
SPECKIT_REF=local tests/e2e/run.sh   # use the `specify` on PATH
tests/e2e/run.sh --help      # all options

# Lint
yamllint .
npx markdownlint-cli2 "**/*.md" "#node_modules" "#docs/CHANGELOG.md"
shellcheck scripts/bash/*.sh tests/e2e/run.sh
pwsh -c 'Invoke-ScriptAnalyzer -Path scripts/powershell -Recurse'
```

### VS Code Testing view

The workspace settings in `.vscode/settings.json` enable pytest, and `pytest.ini`
lists `tests/unit`, `tests/integration` and `tests/e2e`, so all three levels
appear as groups in the Testing view, including both `run.sh` scenarios
(`test_run_sh[sh]`, `test_run_sh[ps]`). Create the interpreter once and select it with **Python: Select
Interpreter**:

```bash
uv venv .venv && uv pip install --python .venv -r requirements-dev.txt
```

The e2e cases take about a minute and need the same tools as `run.sh`.

### CI

Every job runs in parallel; a push takes about as long as the slowest e2e job.
All jobs use Python 3.11, the version Spec Kit requires (`PYTHON_VERSION` in
`test.yml`).

`.github/workflows/test.yml`:

| Job | Runs on | What it checks |
| --- | --- | --- |
| `Unit / <os>` | Linux, Windows | `tests/unit` (engine, launchers, manifest) with the fake Squad CLI; the engine runs without third-party packages; on Linux, the bash launcher end to end; on Windows, the PowerShell launcher under pwsh and Windows PowerShell 5.1 (paths with spaces, UTF-8) and the `py -3` fallback |
| `Integration / ubuntu / Squad 2` | Linux | `tests/integration` against the real Squad CLI |
| `E2E / <os> / Spec Kit <min\|latest> / <sh\|ps>` | Linux (min and latest × sh and ps), Windows (ps, Git Bash) | `tests/e2e/run.sh --sdk` against real Spec Kit and Squad CLIs |
| `CI result` | Linux | Passes only when every blocking job above passed |

`.github/workflows/lint.yml` runs yamllint, markdownlint, ShellCheck,
PSScriptAnalyzer and actionlint, summarized by `Lint result`.

For branch protection, require only **CI result** and **Lint result**: they
stay stable when jobs or matrix entries are renamed.

The Squad CLI is installed by the `.github/actions/setup-squad` composite
action, which caches it per OS, Node.js version and resolved Squad version.

A weekly scheduled run catches new Spec Kit releases: when the latest release
is newer than the minimum, the `latest` e2e jobs run it and post a warning.
Raise `requires.speckit_version` in `extension.yml` and `SPECKIT_MIN_REF` in
`test.yml` together; `tests/unit/test_manifest.py` fails if they disagree.

## Commit convention

This repository uses [Conventional Commits](https://www.conventionalcommits.org/).
[semantic-release](https://semantic-release.gitbook.io/) reads the commit
messages to pick the next version:

| Commit | Version bump | Example |
| --- | --- | --- |
| `fix:` | patch | `fix: skip tasks without a path in route` |
| `feat:` | minor | `feat: add --brief to status` |
| `feat!:` or a `BREAKING CHANGE:` footer | major | `feat!: require Squad 2` |
| `docs:`, `chore:`, `test:`, `ci:` | none | `docs: clarify hook disabling` |

## Release process

Releases are fully automated. When changes to shipped files (`commands/`,
`scripts/`, `templates/`, `extension.yml`, `squad-config.template.yml`,
`.extensionignore`, `README.md`, `LICENSE`) reach `main`, the `release.yml`
workflow runs semantic-release, which:

1. Determines the next version from the commits.
2. Writes `docs/CHANGELOG.md`. Do not edit this file by hand.
3. Updates `version:` in `extension.yml` and rewrites the
   `/archive/refs/tags/vX.Y.Z.zip` URL in `README.md` to the new tag. Keep the
   README install URL in that form.
4. Commits those files with `[skip ci]`, tags the commit, and creates the
   GitHub Release.

Required secret: `GH_TOKEN`, a fine-grained PAT with contents read/write
access to this repository.

## Catalog submission

Publishing a release triggers `catalog-submit.yml`, which:

1. Renders `.github/templates/catalog-submission.md.j2` with
   `.github/scripts/build-catalog-submission.py`. All values come from
   `extension.yml`.
2. Closes any stale open submission issues.
3. Opens a new catalog submission issue on
   [github/spec-kit](https://github.com/github/spec-kit/issues).

To resubmit, run the workflow manually with the `tag` input (for example
`v2.0.0`). Required secret: `PUBLIC_REPO_TOKEN`, a classic PAT with the
`public_repo` scope. Fine-grained PATs cannot open issues on third-party
repositories.

## Pull requests

1. Add or update unit tests for engine changes, integration tests for
   behavior that depends on the real `squad` CLI, and e2e checks in
   `tests/e2e/run.sh` for behavior that involves `specify`.
2. Update `README.md` and, for breaking changes, `docs/MIGRATION.md`.
3. Use a conventional commit message, then open a PR against `main`.
