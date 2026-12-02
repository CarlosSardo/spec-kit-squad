---
description: "Show Squad health, per-agent task progress, unrouted tasks, domain gaps, and next steps"
scripts:
  sh: scripts/bash/squad-bridge.sh status --json
  ps: scripts/powershell/squad-bridge.ps1 status --json
  py: scripts/python/squad_bridge.py status --json
---

# Squad Bridge: Status

Read-only report on how well the Squad team covers the Spec Kit work:
`squad health --json`, per-agent task progress from `tasks.md` checkboxes,
unrouted tasks, and domain gaps. Also runs from the `after_converge` hook.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags (append to the engine call): `--brief` (counts and next steps
only), `--feature-dir <path>`.

## Steps

1. **Collect**: run `{SCRIPT}` (plus flags) from the repo root and parse the
   JSON. Exit `1` → show `error` + `hint` and stop. When the project has no
   Squad team yet, the engine still exits `0` and its `next` steps start with
   `init` → suggest `__SPECKIT_COMMAND_SQUAD_INIT__`.
2. **Health**: one line with the overall `squad health` status; list each
   failing/warning check with its message. Suggest `squad doctor` on failure.
   Never "fix" checks by hand-editing `.squad/`.
3. **Progress** (skip with `--brief`): table Agent | Role | Done/Total | Open
   tasks (IDs, max 5) — from the per-agent progress. Then unrouted tasks and
   domain gaps (domain → missing role).
4. **Next steps**: print the engine's recommended next commands in order,
   rendering Spec Kit commands as slash commands (e.g. `__SPECKIT_COMMAND_SQUAD_SYNC__`
   for gaps, `__SPECKIT_COMMAND_SQUAD_ROUTE__` for unrouted tasks,
   `__SPECKIT_COMMAND_SQUAD_DISPATCH__` for unlabeled work) and Squad commands as-is
   (`copilot --agent squad`, `squad triage --execute`). Do not run them.
