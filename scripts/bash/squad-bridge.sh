#!/usr/bin/env bash
# spec-kit-squad bridge wrapper: locates Python >= 3.11 and runs the engine.
# Usage: squad-bridge.sh <subcommand> [--json] [options]
# Override the interpreter with SQUAD_BRIDGE_PYTHON=/path/to/python.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENGINE="$SCRIPT_DIR/../python/squad_bridge.py"

py_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

PY=""
for cand in "${SQUAD_BRIDGE_PYTHON:-}" python3 python; do
    [ -n "$cand" ] || continue
    if command -v "$cand" >/dev/null 2>&1 && py_ok "$cand"; then
        PY="$cand"
        break
    fi
done

if [ -z "$PY" ]; then
    printf '%s\n' '{"ok":false,"error":"Python >= 3.11 not found","hint":"Install Python 3.11+ or set SQUAD_BRIDGE_PYTHON to its path."}'
    exit 1
fi

if [ ! -f "$ENGINE" ]; then
    printf '{"ok":false,"error":"engine not found: %s","hint":"Reinstall the squad extension: specify extension add squad"}\n' "$ENGINE"
    exit 1
fi

exec "$PY" "$ENGINE" "$@"
