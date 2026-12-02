# Migrating from v1 to v2

spec-kit-squad 2.0.0 is a breaking release. v1 asked the agent to hand-write
Squad files. Squad 2 rejects those files: they fail `squad health`. v2 changes
the team only through the Squad CLI and moves the deterministic logic into a
tested Python engine.

## Breaking changes

| Area | v1 | v2 |
| --- | --- | --- |
| Squad | `@bradygaster/squad-cli >=0.9.4` | `>=2.0.0` only. Squad < 2 is not supported. |
| Spec Kit | `>=0.8.11` | `>=1.4.7`. v2 tracks the latest Spec Kit release. |
| Python | not needed | `>=3.11` (stdlib only; PyYAML optional) |
| Team creation | The agent hand-wrote `.squad/agents/*/charter.md` and regex rows in `routing.md` | `squad hire --name <n> --role <built-in role>`, then the `squad health --json` gate. Rows are written only inside the extension's marker block of the Routing Table. |
| `squad.config.ts` | Always written alongside the markdown, creating two sources of truth | Never written. If the file exists, the project is in SDK mode: the extension prints `defineAgent` guidance and you run `squad build`. |
| Team inference | Active `spec.md` only | `plan.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`, and `tasks.md` paths, across **all** features |
| Retiring agents | Agents missing from the active spec were marked `inactive` automatically | Never automatic. Retirement happens only when you name the agent explicitly. |
| `speckit.squad.generate` | Main sync command | Renamed to `speckit.squad.sync`. `speckit.squad.generate` remains as an alias. |
| Hook `after_specify → generate` | Fired after the spec | Replaced by `after_plan → sync`, because the tech stack lives in the plan, not the spec |
| New hooks | none | `after_constitution → decisions`, `after_taskstoissues → dispatch`, `after_converge → status` |
| New commands | none | `speckit.squad.dispatch`, `speckit.squad.decisions` |
| `route --update-tasks` | Annotated tasks with `<!-- squad:agent=<n> tier=<tier> -->` | Writes `specs/<feature>/squad-routing.json`. Annotation is optional and uses `<!-- squad:agent=<n> -->`. |
| `status` | Parsed `squad doctor` output | Uses the machine-readable `squad health --json` |
| Local overrides | `squad-config.local.yml` (Spec Kit never read it) | `local-config.yml`, plus `SPECKIT_SQUAD_*` environment variables |
| Disabling hooks | Edit `extension.yml` | `specify extension disable squad`, or `enabled: false` in `.specify/extensions.yml` |
| Invocation in Copilot | `/speckit.squad.init` | `/speckit-squad-init` (skills mode is the default) |

## Configuration key mapping

v1 `squad-config.yml` → v2 `squad-config.yml`. All keys remain under `squad:`.
v2 ignores v1 keys and reports each one as a warning (in the `warnings[]` of
the engine output), so a stale config won't break anything, but it won't take
effect either.

| v1 key | v2 key | Notes |
| --- | --- | --- |
| `agent_model` | `models.default_model` | Written to `.squad/config.json` as `defaultModel` |
| `routing_strategy: capability-match` | `routing.strategy: path-first` | Routes by task file paths first, then keywords. Use `keyword` for keyword-only routing. |
| `routing_strategy: round-robin` | `routing.strategy: round-robin` | Unchanged |
| `squad_root` | removed | Squad owns `.squad/` at the repository root. |
| `auto_generate` | removed | Use the `after_plan` hook. To run it without a prompt, set `optional: false` on its `.specify/extensions.yml` entry. |
| `model_tiers.full` / `.standard` / `.lightweight` | removed | These mixed up Squad *response modes* with model choice. Use `models.model_profile` and `models.agent_overrides` (→ `modelProfile`, `agentModelOverrides`). |
| `default_capability_level` | removed | Squad charters have no capability levels. Hired roles carry their own expertise. |
| — | `client` | New. Default `auto`: the Squad client follows the Spec Kit integration. |
| — | `roster_extras` | New. Optional built-ins, e.g. `[rai, fact-checker]`. |
| — | `init_workflows` | New. Set to `false` for `squad init --no-workflows`. |
| — | `routing.unrouted` | New. Fallback agent (default `lead`). |
| — | `routing.ownership` | New. Glob → agent map. |
| — | `dispatch.copilot` | New. Adds the `squad:copilot` label to Copilot-suitable tasks. |
| — | `models.reasoning_effort`, `models.agent_reasoning_overrides` | New. Written as `defaultReasoningEffort` and `agentReasoningEffortOverrides`. |

## Upgrade steps

### 1. Upgrade the tools

```bash
uv tool upgrade specify-cli                 # Spec Kit >= 1.4.7
npm i -g @bradygaster/squad-cli             # Squad >= 2.0.0
specify version && squad --version
```

If `.squad/` came from Squad 0.x, upgrade it first:

```bash
squad upgrade
```

`squad upgrade` overwrites the files Squad owns. It leaves `team.md`,
`routing.md`, decisions, histories, and the casting registry alone.

### 2. Reinstall the extension

```bash
specify extension add github                # needed for dispatch
specify extension update squad              # or: specify extension remove squad --keep-config
                                            #     specify extension add squad
```

### 3. Clean up v1-generated Squad files

Start with a health check:

```bash
squad health --json
```

Then fix what v1 left behind:

- **`squad.config.ts` at the project root.** v1 wrote this file. In v2, its
  presence switches the extension to SDK mode. If you never ran `squad build`
  on purpose, delete it. If you want SDK mode, keep it and check that it
  compiles with `squad build --check`.
- **Hand-written charters** (`.squad/agents/<name>/charter.md` missing from
  the roster or casting registry). Move any custom content you want to keep
  out of the agent folder, then remove those folders. Step 5 hires the
  replacements, and you can paste the content back into the new charters.
  Do not add agents to `team.md` or `casting/*.json` by hand.
- **Regex rows in `.squad/routing.md`** written by v1. Delete them. v2 manages
  its own rows between `<!-- speckit-squad:routing:start -->` and
  `<!-- speckit-squad:routing:end -->`.
- **v1 `capabilities` / `status: inactive` fields** in charters. Remove them;
  Squad 2 does not read them.

### 4. Migrate the configuration

Rename `squad-config.local.yml` to `local-config.yml` if you have one. Then
rewrite `.specify/extensions/squad/squad-config.yml` using the key mapping
above, starting from the new template:

```bash
cp .specify/extensions/squad/squad-config.template.yml \
   .specify/extensions/squad/squad-config.yml
```

Example:

```yaml
# v1
squad:
  agent_model: "claude-sonnet-4"
  routing_strategy: "capability-match"
  model_tiers: { full: "claude-opus-4", standard: "claude-sonnet-4", lightweight: "claude-haiku-4.5" }

# v2
squad:
  routing:
    strategy: path-first
  models:
    default_model: <a model your Squad host supports>
```

### 5. Re-cast and re-route

In your coding agent:

1. `/speckit-squad-sync`. Review the proposal and confirm the hires.
2. `/speckit-squad-route` for each feature that has a `tasks.md`.
3. Optional: `/speckit-squad-decisions` to bring constitution and research
   decisions into Squad.

v2 agent names are role ids (`backend`, `frontend`, …), while v1 used names
such as `backend-engineer`. v1 annotations of the form
`<!-- squad:agent=… tier=… -->` are ignored when parsing `tasks.md`, and
`/speckit-squad-route --annotate` replaces them.

### 6. Verify

```bash
squad health --json      # must pass
```

Then run `/speckit-squad-status`.

### 7. Update hook settings

If you edited `extension.yml` to turn hooks off in v1, undo that. Use
`specify extension disable squad`, or set `enabled: false` on a single hook in
`.specify/extensions.yml`.
