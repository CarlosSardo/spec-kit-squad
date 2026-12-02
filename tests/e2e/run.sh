#!/usr/bin/env bash
# End-to-end test for the spec-kit-squad extension.
#
# Builds a throwaway Spec Kit project, installs the bundled `github` extension
# and this repo (`specify extension add --dev`), copies a fixture with two
# features, and drives the INSTALLED bridge engine through
# context -> infer-team -> apply-team -> route -> dispatch-plan -> status,
# asserting the results with jq and `squad health --json`.
#
# Usage: tests/e2e/run.sh [--keep] [--sdk] [--ps] [--help]
#
# Environment:
#   SPECKIT_REF   Spec Kit git ref for uvx (default v1.4.6). "local" uses `specify` on PATH.
#   SPECIFY       Full command used to run Spec Kit (overrides SPECKIT_REF).
#   SQUAD_CLI     Squad CLI command (default `squad` on PATH). Also honoured by the engine.
#   FIXTURE_DIR   Fixture root containing specs/ (default: tests/fixtures/project).
#   RUN_SDK=1     Same as --sdk: also run the SDK-mode (squad.config.ts) scenario.
#   KEEP=1        Same as --keep: preserve the work directory.
#   SCRIPT_TYPE   sh (default) or ps. --ps: `specify init --script ps`, engine via pwsh wrapper.
# jq filters and inner scripts are intentionally single-quoted; cleanup runs via trap.
# shellcheck disable=SC2016,SC2329
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
EXT_REL=".specify/extensions/squad"
BUILTIN_ROLES="lead frontend backend fullstack reviewer tester security data ai fact-checker devops docs designer marketing-strategist sales-strategist product-manager project-manager support-specialist game-developer media-buyer compliance-legal"
EXPECTED_COMMANDS="init sync route dispatch decisions status"

KEEP=${KEEP:-0}
RUN_SDK=${RUN_SDK:-0}
SCRIPT_TYPE=${SCRIPT_TYPE:-sh}

usage() { sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep) KEEP=1 ;;
    --sdk) RUN_SDK=1 ;;
    --ps) SCRIPT_TYPE="ps" ;;
    -h | --help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
  shift
done

case "$SCRIPT_TYPE" in
  sh) ENGINE_REL="$EXT_REL/scripts/bash/squad-bridge.sh"; ENGINE_RUN=() ;;
  ps) ENGINE_REL="$EXT_REL/scripts/powershell/squad-bridge.ps1"; ENGINE_RUN=(pwsh -NoProfile -NonInteractive -File) ;;
  *) echo "SCRIPT_TYPE must be sh or ps (got: $SCRIPT_TYPE)" >&2; exit 1 ;;
esac

SPECKIT_REF=${SPECKIT_REF:-v1.4.6}
if [[ -n ${SPECIFY:-} ]]; then
  read -r -a SPECIFY_CMD <<<"$SPECIFY"
elif [[ $SPECKIT_REF == local ]]; then
  SPECIFY_CMD=(specify)
else
  SPECIFY_CMD=(uvx --quiet --from "git+https://github.com/github/spec-kit.git@${SPECKIT_REF}" specify)
fi
read -r -a SQUAD_CMD <<<"${SQUAD_CLI:-squad}"
PYTHON=${PYTHON:-$(command -v python3 || command -v python || echo python3)}

# Windows (Git Bash): the engine prints native paths (D:\...); compare them in mixed form (D:/...).
IS_WINDOWS=false
case "$(uname -s)" in MINGW* | MSYS* | CYGWIN*) IS_WINDOWS=true ;; esac
# Native jq.exe writes CRLF; --binary keeps LF so `read` and $(...) get clean values.
if [[ $IS_WINDOWS == true ]]; then jq() { command jq --binary "$@"; }; fi
native_path() { if [[ $IS_WINDOWS == true ]]; then cygpath -m "$1"; else (cd "$1" && pwd -P); fi; }
# jq prelude: normalize a native path for comparison (separators; case on Windows).
JQ_NORM='def norm: gsub("\\\\"; "/") | if $win then ascii_downcase else . end;'

# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------
PASSED=0
FAILED=0
FAILURES=()

step() { printf '\n==> %s\n' "$*"; }
pass() { PASSED=$((PASSED + 1)); printf '  PASS  %s\n' "$*"; }
fail() { FAILED=$((FAILED + 1)); FAILURES+=("$*"); printf '  FAIL  %s\n' "$*"; }

# check DESC CMD...: non-fatal assertion on a command's exit status.
check() {
  local desc=$1
  shift
  if "$@" >/dev/null 2>&1; then pass "$desc"; else fail "$desc"; fi
}

# check_jq DESC FILE FILTER [jq args...]: non-fatal jq -e assertion.
check_jq() {
  local desc=$1 file=$2 filter=$3
  shift 3
  if jq -e "$@" "$filter" "$file" >/dev/null 2>&1; then
    pass "$desc"
  else
    fail "$desc"
    printf '        jq filter: %s\n' "$filter"
  fi
}

show_log() {
  local f
  for f in "$@"; do
    [[ -s $f ]] || continue
    printf '        --- %s (last 40 lines) ---\n' "${f#"$WORK"/}"
    tail -n 40 "$f" | sed 's/^/        | /'
  done
}

# run NAME CMD...: fatal step; stdout -> $ART/NAME.out, stderr -> $ART/NAME.err.
run() {
  local name=$1
  shift
  if "$@" >"$ART/$name.out" 2>"$ART/$name.err"; then
    pass "$name"
  else
    local rc=$?
    fail "$name (exit $rc): $*"
    show_log "$ART/$name.out" "$ART/$name.err"
    finish
  fi
}

# engine NAME [EXPECTED_RC] -- ARGS...: run the installed engine, store JSON in $ART/NAME.json.
engine() {
  local name=$1 expect=0
  shift
  if [[ $1 != -- ]]; then expect=$1; shift; fi
  shift
  local rc=0
  in_project ${ENGINE_RUN[@]+"${ENGINE_RUN[@]}"} "./$ENGINE_REL" "$@" >"$ART/$name.json" 2>"$ART/$name.err" || rc=$?
  if [[ $rc -ne $expect ]]; then
    fail "engine $name: expected exit $expect, got $rc (args: $*)"
    show_log "$ART/$name.json" "$ART/$name.err"
    [[ $expect -eq 0 ]] && finish
    return 0
  fi
  if ! jq -e . "$ART/$name.json" >/dev/null 2>&1; then
    fail "engine $name: stdout is not valid JSON"
    show_log "$ART/$name.json" "$ART/$name.err"
    [[ $expect -eq 0 ]] && finish
    return 0
  fi
  pass "engine $name (exit $rc, valid JSON)"
}

yaml2json() {
  if command -v yq >/dev/null 2>&1 && yq --version 2>&1 | grep -q mikefarah; then
    yq -o=json '.' "$1"
  elif "$PYTHON" -c 'import yaml' >/dev/null 2>&1; then
    "$PYTHON" -c 'import json,sys,yaml; json.dump(yaml.safe_load(open(sys.argv[1])), sys.stdout)' "$1"
  else
    uv run --quiet --no-project --with pyyaml python -c 'import json,sys,yaml; json.dump(yaml.safe_load(open(sys.argv[1])), sys.stdout)' "$1"
  fi
}

finish() {
  printf '\n==> Summary: %d passed, %d failed\n' "$PASSED" "$FAILED"
  if [[ $FAILED -gt 0 ]]; then
    local f
    for f in "${FAILURES[@]}"; do printf '  - %s\n' "$f"; done
    exit 1
  fi
  exit 0
}

cleanup() {
  [[ -n ${WORK:-} && -d $WORK ]] || return 0
  if [[ $KEEP == 1 ]]; then
    printf '\nWork directory kept: %s\n' "$WORK"
  else
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT

in_project() { (cd "$PROJECT" && "$@"); }

git_q() { git -C "$PROJECT" -c user.name=speckit-squad-it -c user.email=it@example.invalid "$@"; }

# setup_project DIR: git repo + specify init + extensions. Fatal on failure.
setup_project() {
  PROJECT=$1
  mkdir -p "$PROJECT"
  git_q init -q -b main
  git_q remote add origin https://github.com/speckit-squad-it/fixture-app.git
  run "specify-init$2" in_project "${SPECIFY_CMD[@]}" init --here --force --non-interactive \
    --ignore-agent-tools --integration copilot --script "$SCRIPT_TYPE"
  run "extension-add-github$2" in_project "${SPECIFY_CMD[@]}" extension add github
  run "extension-add-squad$2" in_project "${SPECIFY_CMD[@]}" extension add --dev "$REPO_ROOT"
}

# copy_fixture: specs/ + constitution into $PROJECT, set the active feature, commit a baseline.
copy_fixture() {
  cp -R "$FIXTURE_ROOT/specs" "$PROJECT/"
  local c
  for c in "$FIXTURE_ROOT/.specify/memory/constitution.md" "$FIXTURE_ROOT/memory/constitution.md" "$FIXTURE_ROOT/constitution.md"; do
    if [[ -f $c ]]; then cp "$c" "$PROJECT/.specify/memory/constitution.md"; break; fi
  done
  if [[ -f $FIXTURE_ROOT/$EXT_REL/squad-config.yml ]]; then
    cp "$FIXTURE_ROOT/$EXT_REL/squad-config.yml" "$PROJECT/$EXT_REL/squad-config.yml"
  fi
  printf '{"feature_directory":"specs/%s"}\n' "$ACTIVE_FEATURE" >"$PROJECT/.specify/feature.json"
  git_q add -A
  git_q commit -q -m "fixture baseline"
}

roster_names() {
  jq -r '.agents | to_entries[] | select((.value.status // "active") == "active") | .key' \
    "$PROJECT/.squad/casting/registry.json"
}

# task_lines FILE: Spec Kit task lines, ignoring anything inside <!-- ... --> comments.
task_lines() {
  awk '
    { line = $0 }
    incomment { e = index(line, "-->"); if (!e) next; incomment = 0; line = substr(line, e + 3) }
    {
      while ((s = index(line, "<!--")) > 0) {
        rest = substr(line, s + 4); e = index(rest, "-->")
        if (e) { line = substr(line, 1, s - 1) substr(rest, e + 3) } else { line = substr(line, 1, s - 1); incomment = 1; break }
      }
    }
    line ~ /^[[:space:]]*- \[[ xX]\] T[0-9]+/ { print line }
  ' "$1"
}
task_count() { task_lines "$1" | wc -l | tr -d ' '; }
done_count() { task_lines "$1" | grep -cE '^[[:space:]]*- \[[xX]\]' || true; }

# ---------------------------------------------------------------------------
# Step 1: work directory + git repo
# ---------------------------------------------------------------------------
step "1. Work directory and prerequisites"
for tool in git jq "$PYTHON" "${SPECIFY_CMD[0]}" "${SQUAD_CMD[0]}" ${ENGINE_RUN[@]+"${ENGINE_RUN[0]}"}; do
  if command -v "$tool" >/dev/null 2>&1; then pass "found $tool"; else fail "missing tool: $tool"; fi
done
[[ $FAILED -eq 0 ]] || finish
TMP_BASE=${E2E_TMPDIR:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}}
[[ $IS_WINDOWS == true ]] && TMP_BASE=$(cygpath -u "$TMP_BASE")
WORK=$(mktemp -d "${TMP_BASE%/}/speckit-squad-e2e.XXXXXX")
ART="$WORK/artifacts"
mkdir -p "$ART"
printf '  work dir: %s\n  specify:  %s\n  squad:    %s\n' "$WORK" "${SPECIFY_CMD[*]}" "${SQUAD_CMD[*]}"
run specify-version "${SPECIFY_CMD[@]}" --version
run squad-version "${SQUAD_CMD[@]}" --version
printf '  %s / squad %s\n' "$(tail -n1 "$ART/specify-version.out")" "$(tail -n1 "$ART/squad-version.out")"
check "squad CLI is v2.x" grep -qE '(^|[^0-9])2\.[0-9]+\.[0-9]+' "$ART/squad-version.out"

FIXTURE_ROOT=${FIXTURE_DIR:-$REPO_ROOT/tests/fixtures/project}
check "fixture has specs/ ($FIXTURE_ROOT)" test -d "$FIXTURE_ROOT/specs"
[[ -d $FIXTURE_ROOT/specs ]] || finish
list_features() { local d; for d in "$FIXTURE_ROOT"/specs/[0-9]*/; do [[ -d $d ]] && basename "$d"; done | sort; }
# Bash 3.2 (macOS /bin/bash) has no mapfile: arrays are filled with read loops.
FEATURES=()
while IFS= read -r line; do FEATURES+=("$line"); done < <(list_features)
ACTIVE_FEATURE=${FEATURES[0]}
printf '  fixture:  %s (features: %s)\n' "$FIXTURE_ROOT" "${FEATURES[*]}"
check "fixture has at least two features" test "${#FEATURES[@]}" -ge 2

# ---------------------------------------------------------------------------
# Steps 2-3: specify init + extensions
# ---------------------------------------------------------------------------
step "2. specify init (copilot integration) + 3. specify extension add github / --dev"
setup_project "$WORK/project" ""

run extension-list in_project "${SPECIFY_CMD[@]}" extension list
check "extension list shows github" grep -qE '^[[:space:]]+github$' "$ART/extension-list.out"
check "extension list shows squad" grep -qE '^[[:space:]]+squad$' "$ART/extension-list.out"
repo_version=$(yaml2json "$REPO_ROOT/extension.yml" | jq -r '.extension.version')
check "installed squad version is v$repo_version" grep -qF "Squad Bridge (v$repo_version)" "$ART/extension-list.out"

yaml2json "$PROJECT/.specify/extensions.yml" >"$ART/extensions.json"
check_jq ".specify/extensions.yml lists github and squad as installed" "$ART/extensions.json" \
  '(.installed | index("github")) and (.installed | index("squad"))'
for pair in after_constitution:decisions after_plan:sync after_tasks:route after_taskstoissues:dispatch after_converge:status; do
  event=${pair%%:*}
  cmd="speckit.squad.${pair#*:}"
  check_jq "hook $event -> $cmd" "$ART/extensions.json" \
    '[.hooks[$e][]? | select(.extension == "squad") | .command] | index($c)' --arg e "$event" --arg c "$cmd"
done
check_jq "no squad hook on after_specify (spec.md is tech-agnostic)" "$ART/extensions.json" \
  '[.hooks.after_specify[]? | select(.extension == "squad")] | length == 0'

for c in $EXPECTED_COMMANDS; do
  check "skill .github/skills/speckit-squad-$c/SKILL.md" test -f "$PROJECT/.github/skills/speckit-squad-$c/SKILL.md"
done
check "skill speckit-github-taskstoissues rendered" test -f "$PROJECT/.github/skills/speckit-github-taskstoissues/SKILL.md"
route_skill="$PROJECT/.github/skills/speckit-squad-route/SKILL.md"
check "route skill {SCRIPT} rendered to the installed engine" grep -qF "$ENGINE_REL route --json" "$route_skill"
check "route skill has no unresolved {SCRIPT} placeholder" bash -c '! grep -qF "{SCRIPT}" "$1"' _ "$route_skill"

EXT="$PROJECT/$EXT_REL"
for p in .squad tests .github .git .mcp.json .copilot .vscode .releaserc.json .gitattributes; do
  check "installed copy excludes $p" test ! -e "$EXT/$p"
done
for p in extension.yml squad-config.yml scripts/bash/squad-bridge.sh scripts/python/squad_bridge.py \
  scripts/powershell/squad-bridge.ps1 templates/skills/speckit-workflow/SKILL.md; do
  check "installed copy includes $p" test -f "$EXT/$p"
done
check "installed engine wrapper exists" test -f "$PROJECT/$ENGINE_REL"
check "installed bash wrapper is executable" test -x "$PROJECT/$EXT_REL/scripts/bash/squad-bridge.sh"
[[ -f $PROJECT/$ENGINE_REL ]] || finish
if [[ $SCRIPT_TYPE == sh ]]; then [[ -x $PROJECT/$ENGINE_REL ]] || finish; fi

# ---------------------------------------------------------------------------
# Step 4: fixture
# ---------------------------------------------------------------------------
step "4. Copy fixture specs and set the active feature ($ACTIVE_FEATURE)"
copy_fixture
check "specs copied" test -f "$PROJECT/specs/$ACTIVE_FEATURE/tasks.md"
check_jq ".specify/feature.json points at $ACTIVE_FEATURE" "$PROJECT/.specify/feature.json" \
  '.feature_directory == $f' --arg f "specs/$ACTIVE_FEATURE"

# ---------------------------------------------------------------------------
# Step 5: drive the installed engine
# ---------------------------------------------------------------------------
step "5a. context --json"
engine context -- context --json
J="$ART/context.json"
check_jq "context.repo_root is the project" "$J" "$JQ_NORM"' (.repo_root | norm) == ($p | norm)' \
  --arg p "$(native_path "$PROJECT")" --argjson win "$IS_WINDOWS"
check_jq "context.extension_dir is the installed copy" "$J" "$JQ_NORM"' .extension_dir | norm | endswith(".specify/extensions/squad")' \
  --argjson win "$IS_WINDOWS"
check_jq "context.feature_dir is the active feature" "$J" '.feature_dir | endswith($f)' --arg f "specs/$ACTIVE_FEATURE"
check_jq "context.features lists every feature" "$J" '[.features[] | if type == "object" then (.name // .id // .dir // .path) else . end | tostring] as $have | $want | all(. as $w | $have | any(endswith($w)))' \
  --argjson want "$(printf '%s\n' "${FEATURES[@]}" | jq -R . | jq -s .)"
check_jq "context.speckit.integration == copilot" "$J" '.speckit.integration == "copilot"'
check_jq "context.speckit.script_type == $SCRIPT_TYPE" "$J" '.speckit.script_type == $s' --arg s "$SCRIPT_TYPE"
check_jq "context.squad.initialized == false before apply-team" "$J" '.squad.initialized == false'
check_jq "context.squad.cli_version is 2.x" "$J" '.squad.cli_version | tostring | test("^v?2\\.")'
check_jq "context.config is an object" "$J" '.config | type == "object"'
check_jq "context.warnings is an array" "$J" '.warnings | type == "array"'

rc=0
(cd "$PROJECT" && SPECKIT_SQUAD_ROUTING_STRATEGY=keyword ${ENGINE_RUN[@]+"${ENGINE_RUN[@]}"} "./$ENGINE_REL" context --json) >"$ART/context-env.json" 2>"$ART/context-env.err" || rc=$?
check "context with SPECKIT_SQUAD_ROUTING_STRATEGY exits 0" test "$rc" -eq 0
check_jq "SPECKIT_SQUAD_ROUTING_STRATEGY=keyword overrides routing.strategy" "$ART/context-env.json" \
  '(.config.squad // .config).routing.strategy == "keyword"'

step "5b. infer-team --json --out plan.json"
PLAN="$WORK/plan.json"
engine infer-team -- infer-team --json --out "$PLAN"
check "plan.json written" test -s "$PLAN"
check_jq "plan.json is valid JSON" "$PLAN" '.'
P='(.proposal // .)'
check_jq "proposal includes a lead" "$PLAN" "[$P.agents[].role] | index(\"lead\")"
check_jq "proposal roles are Squad built-in roles" "$PLAN" "[$P.agents[].role] - (\$r | split(\" \")) | length == 0" --arg r "$BUILTIN_ROLES"
check_jq "proposal agent names are unique lowercase ids" "$PLAN" "[$P.agents[].name] | (length == (unique | length)) and all(test(\"^[a-z0-9][a-z0-9-]*$\"))"
check_jq "non-lead agents carry evidence" "$PLAN" "[$P.agents[] | select(.role != \"lead\") | (.evidence // []) | length > 0] | all"
check_jq "evidence is not derived from spec.md alone" "$PLAN" "[$P.agents[] | select(.role != \"lead\") | [(.evidence // [])[] | tostring | test(\"spec\\\\.md\") | not] | any] | all"
check_jq "fresh project: every agent is in add[]" "$PLAN" \
  "([$P.agents[].name] | sort) == ([$P.add[]? | if type == \"object\" then .name else . end] | sort)"
check_jq "fresh project: no retire candidates" "$PLAN" "($P.retire_candidates // []) | length == 0"
if [[ -f $FIXTURE_ROOT/expected-roles.txt ]]; then
  while read -r role; do
    role=${role%$'\r'} # fixtures are CRLF in Windows checkouts
    [[ -n $role ]] || continue
    check_jq "proposal includes expected role '$role'" "$PLAN" "[$P.agents[].role] | index(\$r)" --arg r "$role"
  done <"$FIXTURE_ROOT/expected-roles.txt"
fi
PLAN_AGENTS=()
while IFS= read -r line; do PLAN_AGENTS+=("$line"); done < <(jq -r "$P.agents[].name" "$PLAN")
printf '  proposed agents: %s\n' "${PLAN_AGENTS[*]}"

step "5c. apply-team --plan plan.json --yes --json"
engine apply-team -- apply-team --plan "$PLAN" --yes --json
check "apply-team created .squad/team.md" test -f "$PROJECT/.squad/team.md"
check "apply-team created casting/registry.json" test -f "$PROJECT/.squad/casting/registry.json"
[[ -f $PROJECT/.squad/casting/registry.json ]] || finish
run squad-health in_project "${SQUAD_CMD[@]}" health --json
check_jq "squad health --json schema squad-health/v1" "$ART/squad-health.out" '.schema == "squad-health/v1"'
check_jq "squad health --json status pass" "$ART/squad-health.out" '.status == "pass" or .status == "ok"'
members=$(sed -n '/^## Members/,/^## /p' "$PROJECT/.squad/team.md")
for a in "${PLAN_AGENTS[@]}"; do
  check "team.md Members has '$a'" grep -qE "^\| *$a *\|" <<<"$members"
  check_jq "registry has '$a' active" "$PROJECT/.squad/casting/registry.json" '.agents[$a].status == "active"' --arg a "$a"
  check "charter for '$a'" test -f "$PROJECT/.squad/agents/$a/charter.md"
done
check "speckit-workflow skill installed" test -f "$PROJECT/.squad/skills/speckit-workflow/SKILL.md"
check "routing.md has speckit-squad routing markers" bash -c \
  'grep -q "<!-- speckit-squad:routing:start -->" "$1" && grep -q "<!-- speckit-squad:routing:end -->" "$1"' _ "$PROJECT/.squad/routing.md"
ROSTER=()
while IFS= read -r line; do ROSTER+=("$line"); done < <(roster_names)
routed_names=$(sed -n '/speckit-squad:routing:start/,/speckit-squad:routing:end/p' "$PROJECT/.squad/routing.md" |
  awk -F'|' '/^\|/ && NF > 3 { gsub(/^[ *`@]+|[ *`]+$/, "", $3); print tolower($3) }' | grep -v -e '^-*$' -e '^route to$' | sort -u || true)
check "routing.md bridge rows exist" test -n "$routed_names"
bad_routes=$(comm -23 <(printf '%s\n' "$routed_names") <(printf '%s\n' "${ROSTER[@]}" | tr '[:upper:]' '[:lower:]' | sort -u) | tr '\n' ' ')
check "routing.md bridge rows only reference registered agents${bad_routes:+ (unknown: $bad_routes)}" test -z "$bad_routes"
check "routing.md bridge rows are inside '## Routing Table'" bash -c \
  'awk "/^## /{s=\$0} /speckit-squad:routing:start/{print s; exit}" "$1" | grep -q "^## Routing Table"' _ "$PROJECT/.squad/routing.md"

step "5d. route --annotate --json (every feature)"
roster_json=$(printf '%s\n' "${ROSTER[@]}" | jq -R . | jq -s .)
OWNERSHIP_JSON=$(yaml2json "$PROJECT/$EXT_REL/squad-config.yml" | jq -c '(.squad // .).routing.ownership // {}')
printf '  ownership: %s\n' "$OWNERSHIP_JSON"
for f in "${FEATURES[@]}"; do
  if [[ $f == "$ACTIVE_FEATURE" ]]; then
    engine "route-$f" -- route --annotate --json
  else
    engine "route-$f" -- route --annotate --json --feature-dir "specs/$f"
  fi
  R="$PROJECT/specs/$f/squad-routing.json"
  T="$PROJECT/specs/$f/tasks.md"
  check "$f: squad-routing.json written" test -f "$R"
  [[ -f $R ]] || continue
  total=$(task_count "$T")
  done_n=$(done_count "$T")
  par_count=$(task_lines "$T" | grep -cE 'T[0-9]+ \[P\]' || true)
  check_jq "$f: schema speckit-squad-routing/v1" "$R" '.schema == "speckit-squad-routing/v1"'
  check_jq "$f: feature field" "$R" '.feature == $f or (.feature | tostring | endswith($f))' --arg f "$f"
  check_jq "$f: generated_at + summary present" "$R" '(.generated_at | type == "string") and (.summary != null)'
  check_jq "$f: one entry per task line ($total)" "$R" '.tasks | length == $n' --argjson n "$total"
  check_jq "$f: task ids unique and well-formed" "$R" '[.tasks[].id] | (length == (unique | length)) and all(test("^T[0-9]+$"))'
  check_jq "$f: task entries have the contract fields" "$R" \
    '.tasks | all(has("id", "title", "done", "parallel", "story", "phase", "paths", "agent", "reason", "confidence", "copilot_fit"))'
  check_jq "$f: done flags match checkboxes ($done_n)" "$R" '[.tasks[] | select(.done == true)] | length == $n' --argjson n "$done_n"
  check_jq "$f: [P] flags match ($par_count)" "$R" '[.tasks[] | select(.parallel == true)] | length == $n' --argjson n "$par_count"
  check_jq "$f: every task routed to an agent on the roster" "$R" '.tasks | all(.agent as $a | $roster | index($a))' --argjson roster "$roster_json"
  check_jq "$f: paths extracted for tasks that name files" "$R" '[.tasks[] | select((.paths | length) > 0)] | length > 0'
  # Annotation: each task line ends with <!-- squad:agent=X --> matching the JSON.
  ann_ok=1
  while IFS=$'\t' read -r id agent; do
    line=$(grep -E "^[[:space:]]*- \[[ xX]\] $id( |$)" "$T" || true)
    want="<!-- squad:agent=$agent -->"
    if [[ $(grep -o 'squad:agent=' <<<"$line" | wc -l) -ne 1 || ${line%"${line##*[![:space:]]}"} != *"$want" ]]; then
      ann_ok=0
      printf '        %s: %s\n' "$id" "$line"
    fi
  done < <(jq -r '.tasks[] | [.id, .agent] | @tsv' "$R")
  check "$f: tasks.md annotated once per task, matching squad-routing.json" test "$ann_ok" -eq 1
  # Config ownership globs win over heuristics for agents on the roster.
  check_jq "$f: routing.ownership globs honoured" "$R" '
    def glob_re: "^" + (gsub("\\."; "\\.") | gsub("\\*\\*/?"; "\u0000") | gsub("\\*"; "[^/]*") | gsub("\u0000"; ".*")) + "$";
    [$own | to_entries[] | select(.value as $a | $roster | index($a)) | {re: (.key | glob_re), agent: .value}] as $rules
    | [.tasks[] | . as $t | ($rules | map(select(.re as $re | any($t.paths[]; test($re)))) | first) as $hit
       | select($hit != null and $t.agent != $hit.agent)] | length == 0' \
    --argjson own "$OWNERSHIP_JSON" --argjson roster "$roster_json"
  if [[ -f $FIXTURE_ROOT/expected-routes.tsv ]]; then
    while IFS=$'\t' read -r ef eid eagent; do
      eagent=${eagent%$'\r'}
      [[ $ef == "$f" ]] || continue
      check_jq "$f: $eid routed to $eagent" "$R" '.tasks[] | select(.id == $i) | .agent == $a' --arg i "$eid" --arg a "$eagent"
    done < <(grep -v '^#' "$FIXTURE_ROOT/expected-routes.tsv")
  fi
done

step "5e. dispatch-plan --json"
engine dispatch-plan -- dispatch-plan --json
D="$ART/dispatch-plan.json"
R="$PROJECT/specs/$ACTIVE_FEATURE/squad-routing.json"
open_ids=$(jq -c '[.tasks[] | select(.done != true) | .id]' "$R")
check_jq "dispatch-plan has labels[]" "$D" '.labels | type == "array" and length > 0'
check_jq "every open task has a label entry" "$D" '[.labels[].task_id] as $have | $open | all(. as $i | $have | index($i))' --argjson open "$open_ids"
check_jq "title_prefix is '<task_id>:'" "$D" '.labels | all(.title_prefix == (.task_id + ":"))'
check_jq "labels include squad + squad:<routed agent>" "$D" \
  '($r.tasks | map({(.id): .agent}) | add) as $m | .labels | all(.task_id as $t | .labels | any(. == "squad") and any(. == "squad:" + $m[$t]))' \
  --argjson r "$(cat "$R")"
check_jq "no squad:copilot labels when dispatch.copilot is false" "$D" '[.labels[].labels[] | select(. == "squad:copilot")] | length == 0'

step "5f. status --json and decisions --json"
engine status -- status --json
T="$PROJECT/specs/$ACTIVE_FEATURE/tasks.md"
check_jq "status reports health pass" "$ART/status.json" '.health.status == "pass" or .health.status == "ok"'
check_jq "status progress matches tasks.md checkboxes" "$ART/status.json" '.progress.total == $t and .progress.done == $d' \
  --argjson t "$(task_count "$T")" --argjson d "$(done_count "$T")"
check_jq "status per-agent totals add up" "$ART/status.json" '([.agents[].total] | add) == .progress.total'
engine decisions -- decisions --json
check_jq "decisions.entries is an array" "$ART/decisions.json" '.entries | type == "array"'
if [[ -f $PROJECT/.specify/memory/constitution.md ]] && grep -q '^### ' "$PROJECT/.specify/memory/constitution.md"; then
  check_jq "decisions extracts constitution/research entries" "$ART/decisions.json" \
    '.entries | length > 0 and all(has("title", "what", "why", "source"))'
fi

step "5g. Error contract"
engine route-missing 1 -- route --json --feature-dir specs/999-does-not-exist
check_jq "missing feature -> ok:false with error" "$ART/route-missing.json" '.ok == false and (.error | type == "string" and length > 0)'

step "5h. Idempotency (re-run apply-team and route --annotate)"
for f in "${FEATURES[@]}"; do
  jq 'del(.generated_at)' "$PROJECT/specs/$f/squad-routing.json" >"$ART/routing-before-$f.json"
done
registry_before=$(jq '.agents | length' "$PROJECT/.squad/casting/registry.json")
git_q add -A
git_q commit -q -m "after first apply/route"
engine infer-team-2 -- infer-team --json --out "$WORK/plan-2.json"
check_jq "re-inferred plan: nothing left to add" "$WORK/plan-2.json" "($P.add // []) | length == 0"
check_jq "re-inferred plan: all agents kept" "$WORK/plan-2.json" \
  "([$P.keep[]? | if type == \"object\" then .name else . end] | sort) == (\$a | sort)" \
  --argjson a "$(printf '%s\n' "${PLAN_AGENTS[@]}" | jq -R . | jq -s .)"
engine apply-team-2 -- apply-team --plan "$PLAN" --yes --json
for f in "${FEATURES[@]}"; do
  engine "route-2-$f" -- route --annotate --json --feature-dir "specs/$f"
  jq 'del(.generated_at)' "$PROJECT/specs/$f/squad-routing.json" >"$ART/routing-after-$f.json"
  check "$f: squad-routing.json stable (ignoring generated_at)" diff -u "$ART/routing-before-$f.json" "$ART/routing-after-$f.json"
done
check_jq "registry agent count unchanged ($registry_before)" "$PROJECT/.squad/casting/registry.json" '.agents | length == $n' --argjson n "$registry_before"
for p in .squad/team.md .squad/routing.md .squad/casting .squad/config.json specs; do
  [[ -e $PROJECT/$p ]] || continue
  if [[ $p == specs ]]; then
    check "no diff in specs/*/tasks.md" git_q diff --quiet -- 'specs/*/tasks.md'
  else
    check "no diff in $p" git_q diff --quiet -- "$p"
  fi
done
check "no new agent directories" test -z "$(git_q status --porcelain -- .squad/agents)"
run squad-health-2 in_project "${SQUAD_CMD[@]}" health --json
check_jq "squad health still pass" "$ART/squad-health-2.out" '.status == "pass" or .status == "ok"'
git_q diff --stat >"$ART/idempotency.diffstat" || true

# ---------------------------------------------------------------------------
# Step 6: optional SDK-mode scenario
# ---------------------------------------------------------------------------
if [[ $RUN_SDK == 1 ]]; then
  step "6. SDK mode (squad init --sdk): no hires, defineAgent guidance"
  MAIN_PROJECT=$PROJECT
  setup_project "$WORK/project-sdk" "-sdk"
  copy_fixture
  run squad-init-sdk in_project "${SQUAD_CMD[@]}" init --sdk --no-workflows
  check "squad.config.ts created" test -f "$PROJECT/squad.config.ts"
  registry_sdk_before=$(jq '.agents | length' "$PROJECT/.squad/casting/registry.json" 2>/dev/null || echo 0)
  engine context-sdk -- context --json
  check_jq "context.squad.sdk_mode == true" "$ART/context-sdk.json" '.squad.sdk_mode == true'
  engine infer-team-sdk -- infer-team --json --out "$WORK/plan-sdk.json"
  rc=0
  (cd "$PROJECT" && ${ENGINE_RUN[@]+"${ENGINE_RUN[@]}"} "./$ENGINE_REL" apply-team --plan "$WORK/plan-sdk.json" --yes --json) >"$ART/apply-team-sdk.json" 2>"$ART/apply-team-sdk.err" || rc=$?
  check "apply-team (SDK) exits 0 or 2 (health gate), got $rc" test "$rc" -eq 0 -o "$rc" -eq 2
  check_jq "apply-team (SDK) emits sdk_guidance" "$ART/apply-team-sdk.json" '.sdk_guidance != null'
  check_jq "apply-team (SDK) guidance mentions defineAgent" "$ART/apply-team-sdk.json" '.sdk_guidance | tostring | test("defineAgent")'
  registry_sdk_after=$(jq '.agents | length' "$PROJECT/.squad/casting/registry.json" 2>/dev/null || echo 0)
  check "apply-team (SDK) hired nobody" test "$registry_sdk_before" -eq "$registry_sdk_after"
  PROJECT=$MAIN_PROJECT
fi

finish
