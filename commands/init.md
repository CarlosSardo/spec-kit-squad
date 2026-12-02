---
description: "Check prerequisites, initialize Squad for this host, hire the inferred team, install the speckit-workflow skill, gate on health"
scripts:
  sh: scripts/bash/squad-bridge.sh context --json
  ps: scripts/powershell/squad-bridge.ps1 context --json
  py: scripts/python/squad_bridge.py context --json
---

# Squad Bridge: Init

Bootstrap a Squad v2 team from this project's Spec Kit artifacts. Every team
change goes through the `squad` CLI (via the bridge engine). Never hand-edit
the `.squad/team.md` roster or `.squad/casting/*.json`.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags: `--yes` (skip confirmation), `--with rai,fact-checker`.

## Engine

`{SCRIPT}` runs the bridge engine. Run other subcommands from the repo root with
`.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Output is JSON. Exit `1` = usage/prerequisite error (`{"ok":false,"error","hint"}`:
show both and stop). Exit `2` = `squad health` gate failed. Exit `3` = partial
apply: health passed but a squad command failed (`failed_actions[]`).

## Steps

1. **Context**: run `{SCRIPT}` from the repo root and parse the JSON.
2. **Prerequisites** (stop on the first failure and show the fix):
   - `squad.cli` missing or `squad.cli_version` < 2.0.0 →
     `npm install -g @bradygaster/squad-cli@latest`.
   - `speckit.version` < 1.4.6 → upgrade Spec Kit
     (`uv tool install specify-cli --force --from git+https://github.com/github/spec-kit.git`).
     If the version is unknown, warn and continue.
   - `.specify/extensions/github/extension.yml` absent → warn only:
     `__SPECKIT_COMMAND_SQUAD_DISPATCH__` needs it (`specify extension add github`).
   - Show every entry in `warnings[]`.
3. **Already initialized?** If `squad.initialized` is true and `squad.members`
   already has specialists, say so and hand off to `__SPECKIT_COMMAND_SQUAD_SYNC__`
   (it reconciles existing teams). Stop.
4. **Infer**: run the engine with
   `infer-team --all-features --out .specify/extensions/squad/team-plan.json`.
   With no `plan.md` yet, only `lead` is proposed; that is fine —
   `__SPECKIT_COMMAND_SQUAD_SYNC__` grows the team after `__SPECKIT_COMMAND_PLAN__`.
5. **Confirm**: show `proposal.agents` as a table
   (Agent | Role | Domains | Evidence (first 2)), the client `squad init --client`
   will use (`config.client`; `auto` = `speckit.integration`), and
   `config.roster_extras`. Suggest `rai` when the spec/plan involves AI/ML or
   personal data, and `fact-checker` when `research.md` makes external claims.
   Ask the user to confirm unless `--yes` was given. If they drop agents, remove
   them from `add` in the plan file before applying.
6. **Apply**: run the engine with
   `apply-team --plan .specify/extensions/squad/team-plan.json --yes`.
   It runs `squad init` (mapped `--client`) when `.squad/` is missing,
   `squad hire` for each new agent, upserts the speckit-squad rows of
   `.squad/routing.md`, installs `.squad/skills/speckit-workflow/SKILL.md`,
   runs `squad roster add` for configured extras, merges `config.models` into
   `.squad/config.json`, and finishes with `squad health --json`.
   - Extras chosen in step 5 but not in config: `squad roster add <name>`.
   - **SDK mode** (`squad.sdk_mode` true or output has `sdk_guidance`): nothing
     was hired. Add the suggested `defineAgent(...)` entries to `squad.config.ts`,
     then run `squad build --check` and `squad build`.
   - **Exit 2**: list the failing health checks and suggest `squad doctor`.
     Do not edit `.squad/` files to make checks pass.
   - **Exit 3**: report a partial failure — list each `actions[]` entry with
     `status: "failed"` and its `detail`, say what did succeed, and suggest
     fixing the cause and re-running this command. Do not report success.
7. **Report**: initialized (yes/no) and client, agents hired (name → role),
   extras, skill installed, health status. Next steps:
   `__SPECKIT_COMMAND_PLAN__` → `__SPECKIT_COMMAND_SQUAD_SYNC__`,
   `__SPECKIT_COMMAND_TASKS__` → `__SPECKIT_COMMAND_SQUAD_ROUTE__` →
   `__SPECKIT_COMMAND_SQUAD_DISPATCH__`, `__SPECKIT_COMMAND_SQUAD_DECISIONS__` for the
   constitution, then start the team with `copilot --agent squad`.
