---
description: "Route tasks.md tasks to Squad agents by path, keyword, and role; write squad-routing.json"
scripts:
  sh: scripts/bash/squad-bridge.sh route --json
  ps: scripts/powershell/squad-bridge.ps1 route --json
  py: scripts/python/squad_bridge.py route --json
---

# Squad Bridge: Route

Plan a registered Squad agent owner for every task in the active feature's
`tasks.md` and write `<feature_dir>/squad-routing.json` (schema
`speckit-squad-routing/v1`). Routing order: `routing.ownership` globs from the
config → built-in path heuristics → keywords → `routing.unrouted` (default
`lead`). A routed owner is not evidence of who implemented or verified a task.
Also runs from the `after_tasks` hook.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags (append to the engine call): `--annotate` (add/update
`<!-- squad:agent=<name> -->` at the end of each task line in `tasks.md`;
idempotent), `--feature-dir <path>` (route a feature other than the active one).

## Engine

`{SCRIPT}` runs the bridge engine; append recognized flags from the user input.
Other subcommands: `.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Exit `1` = usage/prerequisite error (show `error` + `hint`, stop).

## Steps

1. **Route**: run `{SCRIPT}` (plus flags) from the repo root and parse the JSON.
   - No `tasks.md` → tell the user to run `__SPECKIT_COMMAND_TASKS__` first; stop.
   - No `.squad/` → tell the user to run `__SPECKIT_COMMAND_SQUAD_INIT__` first; stop.
2. **Summarize** `tasks[]` grouped by planned `agent` (Planned owner | Open | Done | Parallel `[P]` |
   Copilot-fit), then list low-`confidence` and fallback-routed tasks with their
   `reason` so the user can correct them.
3. **Gaps**: if many tasks fell back to `routing.unrouted`, or a path area has no
   specialist, suggest `__SPECKIT_COMMAND_SQUAD_SYNC__` (hire) or a
   `routing.ownership` glob in `.specify/extensions/squad/squad-config.yml`, then
   re-run this command. Do not invent agents that are not on the roster.
4. **Report** the routing file path, `summary` counts, and whether `tasks.md` was
   annotated. Next: `__SPECKIT_COMMAND_SQUAD_DISPATCH__` to create/label GitHub
   issues for Squad, or `copilot --agent squad` and ask the team to work the
   routed tasks (agents read `squad-routing.json` via the `speckit-workflow` skill).
