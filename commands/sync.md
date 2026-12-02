---
description: "Re-infer the team from all features' plans and apply confirmed hires/retirements through the squad CLI"
scripts:
  sh: scripts/bash/squad-bridge.sh infer-team --all-features --out .specify/extensions/squad/team-plan.json --json
  ps: scripts/powershell/squad-bridge.ps1 infer-team --all-features --out .specify/extensions/squad/team-plan.json --json
  py: scripts/python/squad_bridge.py infer-team --all-features --out .specify/extensions/squad/team-plan.json --json
---

# Squad Bridge: Sync

Keep the Squad team aligned with the technical domains of **every** feature
(the union over `specs/*`: `plan.md` Technical Context, `research.md`,
`data-model.md`, `contracts/`, `quickstart.md`, task paths, and the
constitution). `spec.md` alone is never used — it is tech-agnostic.
Inference uses affirmative, scoped evidence; rejected alternatives and
negations are not positive evidence. A data model or browser/in-memory state
alone does not imply a database specialist, and ordinary embedding of content
does not imply AI. Evidence includes a file, line, and matched term. These are
conservative heuristics, not a proof of semantic intent; review the proposal.
Also runs from the `after_plan` hook. (`speckit.squad.generate` is an alias.)

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags: `--yes` (apply additions without asking; retirements still
need explicit confirmation), `--dry-run` (show the proposal only).

## Engine

`{SCRIPT}` runs the bridge engine. Run other subcommands from the repo root with
`.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Exit `1` = usage/prerequisite error (show `error` + `hint`, stop). Exit `2` =
`squad health` gate failed. Exit `3` = partial apply: health passed but a squad
command failed (`failed_actions[]`).

## Steps

1. **Infer**: run `{SCRIPT}` from the repo root and parse `proposal`
   (`agents[]`, `add[]`, `keep[]`, `retire_candidates[]`); the plan is saved to
   `.specify/extensions/squad/team-plan.json`. Show any `warnings[]`.
2. **Show the diff** as one table (Agent | Role | Action | Domains | Evidence):
   - ✅ **add** — domain present, no agent yet (will `squad hire`)
   - ➖ **keep** — already on the roster
   - ⚠️ **retire candidate** — on the roster but no feature needs it.
     Never retired automatically; only listed.
   If `add` is empty and there are no retire candidates, report
   "Team already in sync" and stop. With `--dry-run`, stop here.
3. **Confirm additions** with the user (skip if `--yes`). If they decline some,
   remove those entries from `add` in the plan file.
4. **Confirm retirements separately.** Only for names the user explicitly
   approves by name, pass them to `--retire` (`--retire a b` or
   `--retire a --retire b`). Default: retire none.
5. **Apply**: run the engine with
   `apply-team --plan .specify/extensions/squad/team-plan.json --yes [--retire <name>...]`.
   It hires via `squad hire`, refreshes the speckit-squad rows of
   `.squad/routing.md` (registered agents only), reinstalls the
   `speckit-workflow` skill, merges `config.models`, and gates on
   `squad health --json`.
   - Each `retire[]` entry with `status: "manual"` → show its `steps`
     verbatim for the user to run; do not perform them by editing `team.md`
     or `casting/*.json`.
   - **SDK mode** (`sdk_guidance` present): add the `defineAgent(...)` entries to
     `squad.config.ts`, then run `squad build --check` and `squad build`.
   - **Exit 2**: show failing checks, suggest `squad doctor`; do not patch
     `.squad/` by hand.
   - **Exit 3**: report a partial failure — list each `actions[]` entry with
     `status: "failed"` and its `detail` next to what succeeded; do not report
     the team as in sync. Suggest fixing the cause and re-running.
6. **Report**: added / kept / retired (or pending manual retirement) counts,
   health status. If tasks exist,
   suggest `__SPECKIT_COMMAND_SQUAD_ROUTE__` so new agents receive work.
