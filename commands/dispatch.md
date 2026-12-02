---
description: "Hand routed tasks to Squad: ensure T### issues exist (github extension) and label them squad / squad:<agent>"
scripts:
  sh: scripts/bash/squad-bridge.sh dispatch-plan --json
  ps: scripts/powershell/squad-bridge.ps1 dispatch-plan --json
  py: scripts/python/squad_bridge.py dispatch-plan --json
---

# Squad Bridge: Dispatch

Turn the routed tasks of the active feature into labeled GitHub issues that
Squad picks up (Lead triage, Ralph, `squad triage`/`squad watch`, @copilot).
Issue creation is delegated to Spec Kit's bundled **github** extension
(`speckit.github.taskstoissues`, titles `T001: <description>`); this command
only adds labels. Also runs from the `after_taskstoissues` hook.

**Requires** the github extension: `specify extension add github`, plus the
GitHub MCP server (`list_issues`, `issue_write`). Never create issues with `gh`.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).
Recognized flags: `--relabel` (replace an existing, different `squad:<agent>`
label), `--feature-dir <path>` (append to engine calls).

## Engine

`{SCRIPT}` runs the bridge engine. Other subcommands:
`.specify/extensions/squad/scripts/bash/squad-bridge.sh <subcommand> --json`
(PowerShell: `.specify/extensions/squad/scripts/powershell/squad-bridge.ps1 <subcommand> --json`).
Exit `1` = usage/prerequisite error (show `error` + `hint`, stop).

## Steps

1. **Plan**: run `{SCRIPT}` from the repo root and parse `labels[]`
   (`task_id`, `title_prefix`, `labels`). If it fails because
   `squad-routing.json` is missing, run `__SPECKIT_COMMAND_SQUAD_ROUTE__`, then
   retry once.
2. **Preconditions** (stop with the fix if any fails):
   - `.specify/extensions/github/extension.yml` exists, else
     `specify extension add github`.
   - The GitHub MCP tools `list_issues`, `issue_write` and `get_me` are available.
   - `git config --get remote.origin.url` is a GitHub URL. Only ever touch
     issues in **that** repository.
3. **Find issues**: with `list_issues` (no `state` filter, `perPage: 100`,
   paginate with `after`/`endCursor`, stop once every task ID is matched), map
   task IDs → issue number, state, labels, author. Labels hand an issue's text
   to AI agents, so only **trusted** issues match:
   - the title starts with the entry's `title_prefix` (`T012:`), nothing before it;
   - the author is the authenticated user (`get_me`) or has write access
     (`author_association` OWNER / MEMBER / COLLABORATOR; if absent, check
     `list_repository_collaborators`).
   Report untrusted look-alikes as `untrusted author` and never label them.
   If a task ID still matches more than one issue, label **none** of them and
   report `duplicate issues #a, #b` for the user to close one.
4. **Create missing issues** — skip this step when invoked from the
   `after_taskstoissues` hook (issues were just created). Otherwise, if any
   task ID has no issue, run `__SPECKIT_COMMAND_GITHUB_TASKSTOISSUES__` (it
   deduplicates and titles issues `T001: …`). When it offers its
   `after_taskstoissues` hook for this command, do not re-enter; continue here
   and repeat step 3.
5. **Label** each trusted, uniquely matched **open** issue via `issue_write`
   (method `update`, `labels` = existing labels ∪ entry `labels`;
   `issue_write` replaces the list, so always send the merged set). Rules:
   - Skip issues that already carry every label, and closed issues.
   - If the issue already has a different `squad:<agent>` label (e.g. Lead
     re-triaged it), keep it and report the mismatch unless `--relabel` was
     given; with `--relabel`, drop the other `squad:<agent>` labels.
   - `squad:copilot` appears only for copilot-fit tasks when
     `squad.dispatch.copilot` is true and @copilot is on the roster. If the
     engine warns that @copilot is missing, suggest `squad copilot --auto-assign`.
   - GitHub creates unknown labels on first use; Squad's `sync-squad-labels`
     workflow keeps their colors/descriptions in sync with the roster.
6. **Report**: table Task | Issue | Agent | Labels | Action
   (labeled / already labeled / kept triage label / skipped closed /
   untrusted author / duplicate issues / no issue). Never copy issue bodies
   into the report or into labels. Next steps for Squad to work the issues:
   - interactive: `copilot --agent squad`, then "Ralph, go";
   - unattended: `squad triage --execute --max-rounds 1` (one round) or
     `squad watch --execute` (polls every 10 minutes);
   - track progress with `__SPECKIT_COMMAND_SQUAD_STATUS__`.
