---
description: "Sync constitution principles and research decisions into Squad governed memory"
scripts:
  sh: scripts/bash/squad-bridge.sh decisions --json
  ps: scripts/powershell/squad-bridge.ps1 decisions --json
  py: scripts/python/squad_bridge.py decisions --json
---

# Squad Bridge: Decisions

Make the project's governing choices visible to every Squad agent: principles
from `.specify/memory/constitution.md` and Decision/Rationale blocks from the
active feature's `research.md` (every feature's with `--all-features`).
Persistence always respects Squad's state backend.
Also runs from the `after_constitution` hook.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags: `--yes` (skip confirmation), `--feature-dir <path>`,
`--all-features` (include every feature's `research.md`).

## Engine

`{SCRIPT}` runs the bridge engine. Other subcommands:
`.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Exit `1` = usage/prerequisite error (show `error` + `hint`, stop).

## Steps

1. **Extract**: run `{SCRIPT}` from the repo root and parse
   `entries[]` (`title`, `what`, `why`, `source`). None → report and stop.
2. **Backend**: run the engine with `context` and read `squad.state_backend`
   (missing = `local`; `worktree` = `local`). No `.squad/` → suggest
   `__SPECKIT_COMMAND_SQUAD_INIT__` and stop.
3. **De-duplicate**: drop entries whose title is already recorded (the engine
   may already list some under `skipped_existing`). Check
   `.squad/decisions.md` and `.squad/decisions/inbox/`; when the `squad_state`
   MCP is available, also `memory.search` for the title and read
   `decisions.md` via `squad_state_read` (non-local backends keep it there).
4. **Confirm** the remaining entries with the user (table Title | Source),
   unless `--yes`. Only confirmed titles are persisted.
5. **Persist** — use the first option that applies:
   - **`squad_state` MCP available** (any backend; probe with
     `squad_state_health`), for each confirmed entry:
     - constitution principles → `memory.write` with
       `class: "POLICY"`, `title`, `author: "speckit-squad"`,
       `content: "**What:** <what>\n**Why:** <why>\n**Source:** <source>"`,
       `approved: true` (the user confirmed in step 4);
     - research/plan decisions → `squad_decide` with `author: "speckit-squad"`,
       `summary: <title>`, `body: <what + why>`, `references: [<source>]`.
   - **No MCP, backend `local`**: run the engine with
     `decisions --write-inbox --only "<title>" [--only "<title>"...]`, one
     `--only` per confirmed title (never omit `--only`, or unconfirmed entries
     are written too). It writes `.squad/decisions/inbox/speckit-<slug>.md`
     (Scribe merges them) and reports already-recorded ones as
     `skipped_existing`.
   - **No MCP, backend `orphan`/`two-layer`**: **stop without writing**. Tell the
     user the `squad_state` MCP server from `.mcp.json` is not loaded — restart
     the agent session (or set `stateBackend` to `local`) and re-run. Never
     write `.squad/decisions*` files, switch state branches, or commit state.
6. **Report**: persisted / skipped (duplicate or `skipped_existing`) /
   rejected counts, the mechanism
   used, and any `memory.write` rejection reasons verbatim.
