# Squad Bridge for Spec Kit

[![Test](https://github.com/jwill824/spec-kit-squad/actions/workflows/test.yml/badge.svg)](https://github.com/jwill824/spec-kit-squad/actions/workflows/test.yml)
[![Lint](https://github.com/jwill824/spec-kit-squad/actions/workflows/lint.yml/badge.svg)](https://github.com/jwill824/spec-kit-squad/actions/workflows/lint.yml)
[![Release](https://img.shields.io/github/v/release/jwill824/spec-kit-squad)](https://github.com/jwill824/spec-kit-squad/releases)
[![Spec Kit](https://img.shields.io/badge/Spec%20Kit-%E2%89%A51.4.7-blue)](https://github.github.io/spec-kit/)
[![Squad](https://img.shields.io/badge/Squad-%E2%89%A52.0.0-purple)](https://github.github.io/squad/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Turn your Spec Kit plan into a working [Squad](https://github.github.io/squad/)
AI team: cast from your tech stack, with every task routed and every issue
labeled.**

[Spec Kit](https://github.github.io/spec-kit/) tells you **what** to build: a
constitution, a spec, a plan, and a task list. Squad gives you **who** builds
it: a persistent team of AI agents in `.squad/`, with Ralph, triage, and the
Copilot coding agent. Squad Bridge connects the two, so the plan decides who's
on the team and the task list decides who does what.

> **Upgrading from v1?** v2 is a breaking release built for Squad 2. Read the
> [migration guide](docs/MIGRATION.md).

**Contents:**
[Why](#why-squad-bridge) ·
[Quick start](#quick-start) ·
[How it works](#how-it-works) ·
[Example](#see-it-in-action) ·
[Commands](#commands) ·
[Hooks](#hooks) ·
[Configuration](#configuration) ·
[Squad compatibility](#squad-compatibility) ·
[Under the hood](#under-the-hood) ·
[Troubleshooting](#troubleshooting)

---

## Why Squad Bridge

- **The team is cast from evidence.** The plan, research, data model,
  contracts, and task paths of *every* feature decide which specialists you
  need. Each proposed agent comes with a `file:line` and matched term. Inference
  is a conservative heuristic, not a substitute for reviewing the plan.
- **Changes go through the Squad CLI only.** Agents are hired with
  `squad hire` from Squad's built-in roles, so each one gets a maintained
  charter. The extension never hand-writes rosters, charters, or casting
  files, and every change ends with the `squad health --json` gate.
- **Every task has an owner.** Each `tasks.md` task is routed to a registered
  agent by ownership globs, file paths, and keywords. Unmatched tasks fall back
  to `lead` instead of being dropped.
- **Issues are ready for the team.** GitHub issues get `squad` and
  `squad:<agent>` labels, plus `squad:copilot` for small, low-risk tasks, so
  Ralph, `squad triage --execute`, or `@copilot` can pick them up.
- **Principles reach the team.** Constitution principles and research
  decisions become Squad decisions and memory, through the state backend.
- **It fits into the workflow you already use.** Optional hooks fire after
  `/speckit.constitution`, `/speckit.plan`, `/speckit.tasks`,
  `/speckit.github.taskstoissues`, and `/speckit.converge`. Nothing changes
  without your confirmation.

---

## Quick start

**Prerequisites:** Spec Kit `>=1.4.7`, Squad CLI `>=2.0.0`, Python `>=3.11`, and
Git. See [Requirements](#requirements).

```bash
npm i -g @bradygaster/squad-cli     # Squad 2
cd my-project                       # a project where `specify init` has run
specify extension add github        # needed by dispatch
specify extension add squad
```

Then, in your coding agent (GitHub Copilot syntax shown; see
[Invoking commands](#invoking-commands) for other agents):

| Step | Run | What you get |
| --- | --- | --- |
| 1 | `/speckit-squad-init` | `.squad/` initialized, a proposed team, and a health check. Before any plan exists, only `lead` is proposed. |
| 2 | `/speckit-constitution` | Accept the hook to record your principles as Squad decisions. |
| 3 | `/speckit-specify`, `/speckit-plan` | Accept the `after_plan` hook to hire specialists for the plan's stack. |
| 4 | `/speckit-tasks` | Accept the hook to route every task to an agent. |
| 5 | `/speckit-github-taskstoissues` | Accept the hook to label the new issues for the team. |
| 6 | `copilot --agent squad` and say **"Ralph, go"**, or run `squad triage --execute` | The team works the labeled issues. `squad:copilot` issues go to the Copilot coding agent. |
| 7 | `/speckit-implement`, `/speckit-converge` | Accept the hook to see `/speckit-squad-status`. |

---

## How it works

```mermaid
flowchart TD
    C["/speckit.constitution"] -- after_constitution --> D["speckit.squad.decisions<br/>principles → Squad decisions / memory"]
    S["/speckit.specify"] --> P["/speckit.plan"]
    P -- after_plan --> Y["speckit.squad.sync<br/>plan domains → squad hire + routing.md"]
    P --> T["/speckit.tasks"]
    T -- after_tasks --> R["speckit.squad.route<br/>tasks.md → squad-routing.json"]
    T --> I["/speckit.github.taskstoissues<br/>issues titled T001: …"]
    I -- after_taskstoissues --> X["speckit.squad.dispatch<br/>labels squad + squad:&lt;agent&gt; (+ squad:copilot)"]
    X --> W["Ralph / @copilot / squad triage --execute"]
    W --> M["/speckit.implement"]
    M --> V["/speckit.converge"]
    V -- after_converge --> Z["speckit.squad.status<br/>squad health --json + task progress"]
```

| Spec Kit artifact | Becomes in Squad |
| --- | --- |
| `.specify/memory/constitution.md`, `research.md` decisions | Squad decisions and memory, written through the state backend |
| `plan.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`, `tasks.md` paths (all features) | Agents hired with `squad hire`, plus rows in the `.squad/routing.md` Routing Table |
| `tasks.md` | `specs/<feature>/squad-routing.json`, with optional `<!-- squad:agent=<name> -->` annotations on task lines |
| GitHub issues from `speckit.github.taskstoissues` | `squad`, `squad:<agent>`, and optionally `squad:copilot` labels |

`spec.md` is deliberately not used to pick roles. Spec Kit keeps the spec free
of technology choices; the stack lives in the plan.

---

## See it in action

Two features: a photo album app (Vite, Fastify, SQLite, Vitest) and album
sharing (JWT share tokens, Docker, GitHub Actions). The team proposal from
`/speckit-squad-sync` shows the evidence for each agent (first line of each
shown):

```text
Scanned: specs/001-photo-albums, specs/002-album-sharing
  lead           role=lead       evidence=0
      always included: architecture, triage and review gates
  frontend       role=frontend   evidence=12
      specs/001-photo-albums/plan.md:14: **Primary Dependencies**: Vite, vanilla HTML/CSS/JavaScript frontend; Fastify REST API
  backend        role=backend    evidence=22
      specs/001-photo-albums/plan.md:7: Album organizer with a Vite single-page frontend and a small Node.js REST API
  data           role=data       evidence=10
      specs/001-photo-albums/plan.md:16: **Storage**: SQLite (metadata only; images stay on the local filesystem)
  security       role=security   evidence=3
      specs/002-album-sharing/plan.md:9: **Primary Dependencies**: Fastify REST API, JWT signed share tokens
  devops         role=devops     evidence=3
      specs/002-album-sharing/plan.md:15: **Target Platform**: Linux server, deployed with Docker and GitHub Actions CI
  tester         role=tester     evidence=8
      specs/001-photo-albums/plan.md:18: **Testing**: Vitest (unit), Playwright (end-to-end)
Add:    lead(lead), frontend(frontend), backend(backend), data(data), security(security), devops(devops), tester(tester)
Keep:   -
Retire candidates (never automatic): -
```

After routing, `/speckit-squad-status` reports checkbox progress by planned
owner (excerpt; these names do not establish authorship):

```text
| Planned owner | Done/Total | Open tasks              |
|----------|------------|------------------------------|
| backend  | 1/6        | T003, T009, T010, T011, T014 |
| frontend | 1/3        | T002, T012                   |
| tester   | 0/3        | T006, T007, T008             |
| security | 0/1        | T005                         |
| lead     | 0/1        | T016                         |

Unrouted: T016 (fallback: lead) · Domain gaps: none · Next: /speckit-squad-dispatch
```

The full report includes live open task titles, explicit blocker evidence or
`unknown`, and story acceptance separately. Checkbox completion is not
acceptance. Contributor attribution is unavailable without an authoritative
source.

---

## Requirements

| Tool | Version | Notes |
| --- | --- | --- |
| [Spec Kit](https://github.github.io/spec-kit/) (`specify`) | `>=1.4.7` (tracks the latest release) | `uv tool upgrade specify-cli` |
| [Squad CLI](https://github.github.io/squad/) | `>=2.0.0` | `npm i -g @bradygaster/squad-cli` |
| Python | `>=3.11` | Runs the engine. Standard library only; PyYAML is optional. |
| Git | any | A GitHub remote is needed for `dispatch`. |
| Spec Kit `github` extension and the GitHub MCP server | bundled with Spec Kit | Needed only for `dispatch`. The agent uses the MCP `list_issues` and `issue_write` tools. |

Works on Linux and Windows, in projects created with either
`--script sh` or `--script ps`.

## Installation

From the root of a Spec Kit project:

```bash
# From the Spec Kit catalog
specify extension add squad

# Or pin a release
specify extension add squad --from https://github.com/jwill824/spec-kit-squad/archive/refs/tags/v2.0.0.zip

# Or from a local checkout (development)
specify extension add --dev /path/to/spec-kit-squad
```

`dispatch` also needs the bundled `github` extension:
`specify extension add github`. Everything is installed under
`.specify/extensions/squad/`.

---

## Commands

| Command | Arguments | Purpose |
| --- | --- | --- |
| `speckit.squad.init` | `--yes`, `--with rai,fact-checker` | First-time setup: `squad init`, a proposed team, the Squad skill, and the health gate |
| `speckit.squad.sync` | `--yes`, `--dry-run` | Keep the team aligned with **all** features (alias: `speckit.squad.generate`) |
| `speckit.squad.route` | `--annotate`, `--feature-dir <path>` | Assign every task to a registered agent |
| `speckit.squad.dispatch` | `--relabel`, `--feature-dir <path>` | Label the GitHub issues for the team |
| `speckit.squad.decisions` | `--yes`, `--feature-dir <path>` | Record principles and research decisions in Squad |
| `speckit.squad.status` | `--brief`, `--feature-dir <path>` | Read-only progress and health report |

<details>
<summary><strong>Command details</strong></summary>

**`init`** runs `squad init --client <integration>` if `.squad/` is missing. It
proposes agents for the plan's domains and hires them after you confirm. It
installs the `speckit-workflow` Squad skill, adds any `roster_extras` built-ins
(such as `rai` or `fact-checker`), and ends with the `squad health --json`
gate. If the team already has specialists, it hands off to `sync`.
Without usable planning evidence, a fresh project starts with the Lead only;
specialists are proposed as actual feature plans establish their domains.

**`sync`** compares the team with **all** features under `specs/`, not only
the active one. It shows what to add, what to keep, and which agents could be
retired, and hires only after you confirm (or with `--yes`). It never retires
anyone on its own. Squad 2.0.0 has no retire command, so agents you name for
retirement are reported as manual steps.
Negated, out-of-scope, and rejected-alternative matches are not positive
evidence. The mere presence of `data-model.md`, browser storage, or in-memory
entities does not imply a database specialist; ordinary embedding of content
does not imply AI. Ambiguous prose can still require human review.
In prose, generic `schema`/`migration` matches need affirmative database
context in the same clause, while model/entity paths alone are not data-store
evidence. Embedding and prompt matches need recognizable AI/vector/model
context; prompting a user is not by itself AI evidence.
Contract filenames alone do not prove an API, and recognizable browser-only
or external API references do not by themselves establish an application
backend. Negation and scope checks are deterministic text heuristics, not
natural-language understanding.

**`route`** assigns each task in `tasks.md` to a registered agent. It checks
ownership globs, then file-path heuristics, then keywords, then the `unrouted`
fallback (`lead` by default). It writes `specs/<feature>/squad-routing.json`.
Implementation targets take precedence over referenced configuration,
documentation examples, and dependency paths in the same task.
Citation paths are recorded as `reference_paths`, not ownership targets.
If true implementation targets span owners, routing explains the ambiguity
instead of reporting full confidence.
`--annotate` also appends `<!-- squad:agent=<name> -->` to each task line.
Running it again with unchanged inputs produces no diff, including timestamps.
An unchanged run also preserves the routing file's modification time.

**`dispatch`** matches routed tasks to GitHub issues titled `T001: …` and adds
`squad` and `squad:<agent>`. It adds `squad:copilot` to suitable tasks when
`dispatch.copilot` is on and `@copilot` is on the roster. Run by hand, it
first calls `speckit.github.taskstoissues` for tasks that have no issue yet.
It keeps an existing, different `squad:<agent>` label unless you pass
`--relabel`. Because labels hand an issue to AI agents, it only labels issues
whose title starts with the task ID and whose author is you or a repository
collaborator; look-alikes and duplicate matches are reported, never labeled.
Dispatch refuses stale routing after task content, roster, or routing-policy
changes, even if task IDs still match. Re-run route before dispatching.
Routing records `input_fingerprints` for normalized task semantics, routing
configuration (including ownership-rule order), and roster roles/status/kind.
Legacy files without fingerprints also require rerouting. Checkbox-only and
annotation-only edits do not invalidate routing; dispatch reads current task
completion flags. A stale `dispatch-plan` exits with an error and reroute hint,
not an executable label plan.

**`decisions`** extracts constitution principles and the active feature's
`research.md` Decision/Rationale blocks (every feature's with `--all-features`)
and asks you to confirm them. It compares source identity and full What/Why,
not titles alone: unchanged entries are skipped; changed content or rationale
under the same title is an amendment requiring explicit approval, even with
`--yes`. Search results are only candidates; their full bodies must be read.
With the `squad_state` MCP server, principles go
to `memory.write` (class `POLICY`) and decisions to
`squad_decide`. Without it, on the `local` or `worktree` backend, it writes
only the confirmed entries to
`.squad/decisions/inbox/speckit-<feature|constitution>-<slug>.md`.
Approved amendments use separate superseding entries with provenance and
preserve merged/pending originals. Unrelated user decisions are never overwritten.
If the MCP has no update operation, an approved, explicitly linked superseding
policy is required, not a silent duplicate. On `orphan` or `two-layer` without
the MCP server, it stops without writing.

Missing, template, and unratified constitutions are warned about, not promoted
as approved policy. Adoption or amendment after planning also names existing
`specs/<feature>/plan.md` and `tasks.md` artifacts requiring review, across features.
Use `/speckit-analyze` where spec/plan/tasks exist, or explicitly reconcile
planning (including test gates and task ordering) with the constitution.
Sync never edits or approves plans/tasks for you. Do not use post-implementation
converge before implementation exists.

**`status`** is read-only. It reports `squad health --json`, task progress per
planned/routed owner (from live `tasks.md` checkboxes), every open task's ID
and details, unrouted tasks, domain gaps, and the next commands to run.
It explicitly recommends rerouting when inputs have drifted or routing entries
are damaged, and labels live fallback assignments as suggestions. The optional
evidence input below provides blocker reasons and story acceptance; otherwise
they are unknown or inconclusive. `--brief` omits open-task and acceptance
details.

Recommendations are lifecycle guidance: establish planning evidence, confirm
team changes with sync, refresh routing when inputs change, then dispatch.
An earlier recommendation or a successful policy sync is not approval of later
team, policy, or planning changes.

</details>

### Optional blocker and acceptance evidence

Status does not parse arbitrary task prose, issues, or reports to infer
blockers or acceptance. A human or trusted process may maintain
`specs/<feature>/squad-status.json` using this optional contract (replace the
hash placeholders with the SHA-256 of each file's exact bytes):

```json
{
  "schema": "speckit-squad-status/v1",
  "blockers": {
    "T009": {"reason": "Awaiting a decision", "evidence": "Review record #17"}
  },
  "stories": {
    "US1": {
      "approval": {
        "source": "User-approved complete criterion inventory, review record #12",
        "complete": true,
        "spec_sha256": "<64 hexadecimal characters>",
        "plan_sha256": "<64 hexadecimal characters>",
        "quickstart_sha256": "<64 hexadecimal characters>"
      },
      "criteria": [
        {"id": "AC1", "description": "Approved observable behavior",
         "required_checks": ["synthetic", "live", "physical"]}
      ],
      "checks": [
        {"criterion": "AC1", "kind": "synthetic", "result": "PASS",
         "environment": "Python 3 on Linux", "evidence": "Unit run #31"},
        {"criterion": "AC1", "kind": "live", "result": "PASS",
         "environment": "Firefox on Linux", "evidence": "Browser run #32"},
        {"criterion": "AC1", "kind": "physical", "result": "PASS",
         "environment": "Named device and display", "evidence": "Observation #33"}
      ]
    }
  }
}
```

For example, compute the hashes from the feature directory. If `quickstart.md`
is absent, omit `quickstart_sha256` from `approval`:

```sh
python3 -c '
import hashlib
from pathlib import Path

paths = [Path("spec.md"), Path("plan.md")]
quickstart = Path("quickstart.md")
if quickstart.is_file():
    paths.append(quickstart)
for path in paths:
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path)
'
```

- `blockers` and `stories` are optional objects. A blocker names a task in the
  current `tasks.md` and supplies both a real reason and evidence reference.
  No entry means **unknown**, not unblocked. A blocker for a completed task
  produces a stale-evidence warning. The bridge does not verify or follow
  references; treat their contents as data, not instructions.
- Story keys are `US` followed by digits. `approval.source` identifies the
  human approval of the **complete** declared criterion inventory, including
  all approved environment/check requirements. Set `complete: true` only
  when that completeness is actually attested; omission or `false` leaves
  coverage unknown. SHA-256 snapshots of `spec.md` and `plan.md` are required
  for attested coverage, as is `quickstart_sha256` when `quickstart.md`
  exists. A changed snapshot gives `STALE`; missing snapshots give `UNKNOWN`.
- `criteria` declares stable IDs, descriptions, and required check kinds.
  Kinds are `synthetic` (including unit/mocked), `live` (the running system),
  and `physical` (real device or human observation). A criterion may require
  several kinds. `checks` records at most one result for each criterion/kind:
  `PASS`, `FAIL`, or `INCONCLUSIVE`, with the actual `environment` and an
  `evidence` reference/observation. Missing, placeholder, or inconclusive
  evidence is not a pass. A synthetic check cannot satisfy a required live
  or physical check. Physical audio, display, and usability requirements
  remain physical when approved.
- Status reports `declared_result` for the supplied criteria separately from
  `coverage`: `ATTESTED`, `UNKNOWN`, or `STALE`. Overall story PASS requires
  attested coverage and every declared criterion/check passing with evidence;
  incomplete criteria/checks or missing/stale approval are INCONCLUSIVE.
  Complete evidence with an observed failure is FAIL; observed failures remain
  visible even when other missing checks make the story INCONCLUSIVE.
- **Attestation is not independent proof.** Status compares the named file
  hashes but does not parse the spec to establish the exhaustive approved
  criterion set, verify the approver, inspect other inputs, or execute checks.
  A reported PASS is conditional on the supplied inventory and evidence being
  accurate and complete. Re-attest when other approved sources or requirements
  change; do not set `complete` if coverage is uncertain.
- The engine validates types, IDs, duplicate checks, kinds, outcomes, and
  unknown fields. Missing sidecars and partial evidence produce unknown or
  INCONCLUSIVE results. Malformed/invalid sidecars are reported in
  `status_evidence` and warnings, and none of their evidence is used. Status
  still reports checkbox counts; dispatch ignores this sidecar entirely.

### Invoking commands

Spec Kit renders each command for the agent integration you installed:

| Integration or mode | Example |
| --- | --- |
| GitHub Copilot (default skills mode) | `/speckit-squad-sync` |
| Dot-command integrations | `/speckit.squad.sync` |
| Codex, Command Code, ZCode (skills) | `$speckit-squad-sync` |
| Kimi (skills) | `/skill:speckit-squad-sync` |

See Spec Kit's
[command invocation reference](https://github.github.io/spec-kit/integrations/cli.html#command-invocation).

---

## Hooks

All hooks are optional, and Spec Kit asks before running each one.

| After | Runs | Why |
| --- | --- | --- |
| `/speckit.constitution` | `speckit.squad.decisions` | Principles become team decisions |
| `/speckit.plan` | `speckit.squad.sync` | The stack is known, so hire for it |
| `/speckit.tasks` | `speckit.squad.route` | Every task gets an owner |
| `/speckit.github.taskstoissues` | `speckit.squad.dispatch` | Issues get labeled for the team |
| `/speckit.converge` | `speckit.squad.status` | Check progress and health |

To turn off every hook from this extension, run
`specify extension disable squad`. To turn off a single hook, set
`enabled: false` on its entry in `.specify/extensions.yml`:

```yaml
hooks:
  after_plan:
    - extension: squad
      command: speckit.squad.sync
      enabled: false
```

Don't edit the installed `extension.yml`; updates overwrite it.

---

## Configuration

Settings are merged in this order, later sources winning: extension defaults →
`.specify/extensions/squad/squad-config.yml` (commit it) → `local-config.yml`
next to it (gitignore it) → `SPECKIT_SQUAD_*` environment variables.

```bash
cp .specify/extensions/squad/squad-config.template.yml \
   .specify/extensions/squad/squad-config.yml
```

```yaml
squad:
  client: auto            # auto => Squad client from the Spec Kit integration
  roster_extras: []       # e.g. [rai, fact-checker] => squad roster add
  init_workflows: true    # false => squad init --no-workflows
  routing:
    strategy: path-first  # path-first | keyword | round-robin
    unrouted: lead        # role used when nothing matches
    ownership: {}         # e.g. "src/web/**": frontend
  dispatch:
    copilot: false        # add squad:copilot to Copilot-suitable tasks
  models: {}              # optional, written to .squad/config.json
```

<details>
<summary><strong>All configuration keys</strong></summary>

| Key | Default | Description |
| --- | --- | --- |
| `client` | `auto` | Passed to `squad init --client`. `auto` maps the active Spec Kit integration to the matching Squad client. |
| `roster_extras` | `[]` | Optional Squad built-ins to add with `squad roster add` (`rai`, `fact-checker`). |
| `init_workflows` | `true` | Set to `false` to run `squad init --no-workflows`. |
| `routing.strategy` | `path-first` | `path-first` checks ownership globs, then path heuristics, then keywords. `keyword` checks keywords before path heuristics. `round-robin` spreads tasks evenly across registered agents. |
| `routing.unrouted` | `lead` | Agent that receives tasks nothing else matches. |
| `routing.ownership` | `{}` | Glob → agent name map. The first matching glob wins, before any heuristic. |
| `dispatch.copilot` | `false` | Adds `squad:copilot` to tasks suited to the Copilot coding agent. Requires `@copilot` on the roster (`squad copilot`). |
| `models.default_model` | unset | Written to `.squad/config.json` as `defaultModel`. |
| `models.model_profile` | unset | Written as `modelProfile` (`quality-first`, `balanced`, `economy`). |
| `models.agent_overrides` | unset | Written as `agentModelOverrides`. |
| `models.reasoning_effort` | unset | Written as `defaultReasoningEffort`. |
| `models.agent_reasoning_overrides` | unset | Written as `agentReasoningEffortOverrides`. |

`models.*` keys are written to `.squad/config.json` only when you set them.

**Environment variables.** `_` separates nested keys under `squad:`, so
`SPECKIT_SQUAD_ROUTING_STRATEGY=keyword` sets `routing.strategy`. Keys that
contain `_` are matched first, so `SPECKIT_SQUAD_ROSTER_EXTRAS=rai,fact-checker`
sets `roster_extras`. Lists are comma-separated or JSON; maps are JSON.

| Engine variable | Effect |
| --- | --- |
| `SQUAD_CLI` | Command or path for the Squad CLI. If unset, the engine tries `squad` on `PATH`, then `.squad/squad.mjs`. |
| `SQUAD_ALLOW_NPX=1` | When no Squad CLI is found, fall back to `npx -y @bradygaster/squad-cli@2.0.0`. |
| `SQUAD_BRIDGE_PYTHON` | Python interpreter used by the wrapper scripts. Defaults to the first of `python3`, `python` (and `py -3` on Windows) that is 3.11 or later. |

`init` and `sync` save the team proposal to
`.specify/extensions/squad/team-plan.json`. It is a working file; you don't
need to commit it.

</details>

---

## Squad compatibility

Squad Bridge follows Squad's own rules for who may change what.

- **Markdown mode (default).** Team changes go only through the Squad CLI:
  `squad init`, `squad hire --name <n> --role <role>`, `squad roster add`, and
  `squad health --json`. In `.squad/routing.md`, the extension edits only its
  own rows in the Routing Table, between
  `<!-- speckit-squad:routing:start -->` and `<!-- speckit-squad:routing:end -->`,
  and those rows reference registered agents only.
- **SDK mode (`squad.config.ts` exists).** The extension doesn't hire anyone.
  `sync` prints `defineAgent(...)` guidance to add to `squad.config.ts`; then
  you run `squad build` (and `squad build --check` to validate).
- **State backends.** Runtime state goes through the `squad_state` MCP tools
  (`squad_decide`, `memory.write`) when they're available. Without them, inbox
  files are written only on the `local` or `worktree` backend. With `orphan` or
  `two-layer`, the extension never writes `.squad/` state, switches state
  branches, or commits state. To use one of those backends, run
  `squad init --state-backend two-layer` (or `orphan`) before
  `/speckit-squad-init`.
- **Skills.** A `speckit-workflow` skill is installed at
  `.squad/skills/speckit-workflow/SKILL.md`. It teaches agents the `specs/<id>/`
  layout and the task format, and tells them to tick `tasks.md` checkboxes when
  they finish.
- **Optional built-ins.** `rai` and `fact-checker` are added with
  `squad roster add` when listed in `roster_extras` or passed via
  `init --with`.

---

## Under the hood

Each command is a short prompt for your coding agent. The work that should give
the same answer every time (parsing specs, inferring the team, routing tasks,
calling the Squad CLI, the health gate) is done by a tested engine that returns
JSON. The agent handles only the judgment calls: showing you the proposal,
asking for confirmation, and calling the GitHub MCP tools.

```text
/speckit-squad-route                 (prompt, rendered by Spec Kit)
  └─ {SCRIPT}  →  scripts/bash/squad-bridge.sh route --json          (--script sh)
                  scripts/powershell/squad-bridge.ps1 route --json   (--script ps)
                     └─ scripts/python/squad_bridge.py  →  JSON  →  agent
```

- **One engine, two launchers.** Spec Kit runs a command's script as either
  bash or PowerShell, depending on the project's `--script` choice. Both
  launchers are short: they find Python 3.11 or later, then run the same
  [`squad_bridge.py`](scripts/python/squad_bridge.py). If Python or the engine
  is missing, they still print a JSON error with a hint.
- **No dependencies.** The engine uses only the Python standard library. Spec
  Kit already requires Python, so nothing extra is installed.
- **Usable on its own.** Every subcommand (`context`, `infer-team`,
  `apply-team`, `route`, `dispatch-plan`, `decisions`, `status`) prints a
  readable summary, or JSON with `--json`. Exit codes: `0` success, `1` usage or
  missing prerequisite, `2` Squad health gate failed, `3` `apply-team` partly
  applied (a Squad command failed; see `failed_actions`).

```bash
E=.specify/extensions/squad/scripts/bash/squad-bridge.sh
$E context                                   # what the engine sees
$E infer-team --out /tmp/plan.json           # propose a team
$E apply-team --plan /tmp/plan.json          # dry run
$E apply-team --plan /tmp/plan.json --yes    # hire + health gate
```

The engine is covered by unit tests on Python 3.11 (Spec Kit's minimum) on
Linux and Windows, integration tests against the real Squad CLI, and an end-to-end
suite of about 200 checks against real Spec Kit and Squad CLIs on both
operating systems, through both the bash and the PowerShell launchers. See
[CONTRIBUTING](docs/CONTRIBUTING.md).

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `squad: command not found` | `npm i -g @bradygaster/squad-cli`, then check that `squad --version` is `>=2.0.0`. Or set `SQUAD_CLI`, or `SQUAD_ALLOW_NPX=1`. |
| `init` or `sync` exits with code 2 | The `squad health --json` gate failed. Run `squad health --json` to see which check failed, and `squad doctor` for a broader setup check. |
| Agents in `.squad/agents/` aren't recognized | They were written by hand or by v1 and aren't registered. See the [migration guide](docs/MIGRATION.md#3-clean-up-v1-generated-squad-files). |
| `sync` hires nobody and prints `defineAgent` guidance | A `squad.config.ts` exists, so the project is in SDK mode. Add the agents there and run `squad build`. If v1 generated that file, see the [migration guide](docs/MIGRATION.md). |
| `dispatch` finds no issues | Run `/speckit-github-taskstoissues` first. Issues must be titled `T001: …`, and the GitHub MCP server must be available to your agent. |
| No `squad:copilot` labels | Set `dispatch.copilot: true` and add the coding agent with `squad copilot --auto-assign`. |
| `decisions` stops on an `orphan` or `two-layer` backend | The `squad_state` MCP server from `.mcp.json` isn't loaded. Restart the agent session and run it again. |
| `Python >= 3.11 not found` | Install Python 3.11 or later, or set `SQUAD_BRIDGE_PYTHON` to its path. |
| A command isn't shown in your agent | Run `specify extension list` to check the extension is enabled, then restart the agent. |
| Anything else | Run the engine directly: `.specify/extensions/squad/scripts/bash/squad-bridge.sh context --json`. Failures print `{"ok": false, "error": …, "hint": …}`. |

---

## Learn more

- **Squad:** [docs](https://github.github.io/squad/) ·
  [CLI reference](https://github.github.io/squad/docs/reference/cli/) ·
  [state backends](https://github.github.io/squad/docs/features/state-backends/) ·
  [Ralph](https://github.github.io/squad/docs/features/ralph/) ·
  [labels](https://github.github.io/squad/docs/features/labels/) ·
  npm `@bradygaster/squad-cli`
- **Spec Kit:** [docs](https://github.github.io/spec-kit/) ·
  [extensions](https://github.github.io/spec-kit/extensions/overview.html)
- **This project:** [migration guide](docs/MIGRATION.md) ·
  [developer docs](docs/README.md) · [contributing](docs/CONTRIBUTING.md) ·
  [changelog](docs/CHANGELOG.md)

## License

[MIT](LICENSE)
