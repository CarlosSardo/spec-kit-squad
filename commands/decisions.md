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
Recognized flags: `--yes` (skip confirmation for **new** entries only), `--feature-dir <path>`,
`--all-features` (include every feature's `research.md`).

## Engine

`{SCRIPT}` runs the bridge engine. Other subcommands:
`.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Exit `1` = usage/prerequisite error (show `error` + `hint`, stop).

## Steps

1. **Extract**: run `{SCRIPT}` from the repo root and parse
   `entries[]` (`title`, `what`, `why`, `source`) and `constitution`.
   Surface **all warnings**, even when there are no entries. A missing,
   template, or unratified constitution is not approved project policy:
   suggest `/speckit-constitution`; do not promote its principles.
   Show `constitution.affected_artifacts` and `follow_up` whenever
   `review_required` is true. None → report and stop.
2. **Backend**: run the engine with `context` and read `squad.state_backend`
   (missing = `local`; `worktree` = `local`). No `.squad/` → suggest
   `__SPECKIT_COMMAND_SQUAD_INIT__` and stop.
3. **Compare**, not title-only de-duplicate: match stable source identity
   (source artifact path without line number + principle/decision title),
   then compare canonical **What and Why** with the current recorded body.
   Ignore Markdown decoration, whitespace, and source line shifts, not
   meaningful wording or rationale changes. Use version/provenance when
   available; respect explicit supersession rather than matching obsolete
   history. Same title + changed body/rationale is an **amendment**.
   Check `.squad/decisions.md` and `.squad/decisions/inbox/` only for local
   backends. When the `squad_state` MCP is available, `memory.search` returns
   **candidates**, not proof of duplication: read each candidate's full body
   using the available governed read interface, and read `decisions.md` via
   `squad_state_read`. If full content cannot be read, stop and report that
   comparison is blocked. Never infer equality from a search title/snippet.
   Same-title entries without matching provenance require manual review;
   never overwrite unrelated user decisions.
4. **Confirm** new entries (table Title | Source), unless `--yes`.
   Present amendments separately with previous/proposed What and Why and
   provenance. Obtain **explicit approval for each replacement/supersession**,
   even with `--yes`; do not claim approval because the constitution hook ran.
   Only confirmed titles are persisted. For same-title research in different
   features, use `--feature-dir` to scope approval unambiguously.
5. **Persist** — use the first option that applies:
   - **`squad_state` MCP available** (any backend; probe with
     `squad_state_health`), for each confirmed entry:
     - constitution principles → `memory.write` with
       `class: "POLICY"`, `title`, `author: "speckit-squad"`,
       `content: "**What:** <what>\n**Why:** <why>\n**Source:** <source>"`,
       `approved: true` (the user confirmed in step 4);
     - research/plan decisions → `squad_decide` with `author: "speckit-squad"`,
       `summary: <title>`, `body: <what + why>`, `references: [<source>]`.
     - For an approved amendment, use an update operation **only if actually
       supported** by the available tools. Otherwise create a clearly marked
       **superseding** policy/decision using the supported write tool, including
       the prior record's ID/reference, prior and new source/version provenance,
       changed rationale, and explicit approval. Preserve history and identify
       the new entry as current; do not silently create an indistinguishable
       duplicate or invent an update tool. If the backend cannot represent
       supersession safely, stop and request a supported manual migration.
   - **No MCP, backend `local`**: run the engine with
     `decisions --write-inbox --only "<title>" [--only "<title>"...]`, one
     `--only` per confirmed title (never omit `--only`, or unconfirmed entries
     are written too). It writes `.squad/decisions/inbox/speckit-<slug>.md`
     (Scribe merges them). Unchanged merged entries are `skipped_existing`;
     unchanged pending files are preserved. `--only` is the engine's explicit
     amendment approval boundary: pass it for an amendment only after step 4.
     Approved amendments produce a separate revision-suffixed file with
     `Supersedes` provenance; merged decisions and pending originals remain
     untouched. Retain `Source` and `Supersedes` when merging. Without explicit
     selection the engine reports amendments but does not write them.
   - **No MCP, backend `orphan`/`two-layer`**: **stop without writing**. Tell the
     user the `squad_state` MCP server from `.mcp.json` is not loaded — restart
     the agent session (or set `stateBackend` to `local`) and re-run. Never
     write `.squad/decisions*` files, switch state branches, or commit state.
6. **Report**: persisted / skipped (duplicate or `skipped_existing`) /
   amended / unresolved conflict / rejected counts, the mechanism used,
   and any `memory.write` rejection reasons verbatim.
7. **Reconcile downstream planning** after constitution adoption or amendment:
   name the concrete existing `plan.md` and `tasks.md` paths from the diagnostic,
   including other features affected by project-wide policy. Recommend
   `/speckit-analyze` when spec/plan/tasks exist, otherwise explicit planning
   reconciliation. Review the constitution check, test gates, task ordering,
   and acceptance criteria; seek approval before changing artifacts.
   Syncing policy does **not** reconcile or approve those artifacts automatically.
   Do not run post-implementation converge when no implementation exists.
