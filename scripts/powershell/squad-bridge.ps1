#!/usr/bin/env pwsh
# spec-kit-squad bridge wrapper: locates Python >= 3.11 and runs the engine.
# Usage: squad-bridge.ps1 <subcommand> [--json] [options]
# Override the interpreter with $env:SQUAD_BRIDGE_PYTHON.
$ErrorActionPreference = 'Stop'

$engine = Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'python') 'squad_bridge.py'

function Test-Python([string[]]$Cmd) {
    $exe = $Cmd[0]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
    $extra = @()
    if ($Cmd.Count -gt 1) { $extra = $Cmd[1..($Cmd.Count - 1)] }
    try {
        & $exe @extra -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

$candidates = @()
if ($env:SQUAD_BRIDGE_PYTHON) { $candidates += , @($env:SQUAD_BRIDGE_PYTHON) }
$candidates += , @('python3')
$candidates += , @('python')
$candidates += , @('py', '-3')

$py = $null
foreach ($c in $candidates) {
    if (Test-Python $c) { $py = $c; break }
}

if (-not $py) {
    Write-Output '{"ok":false,"error":"Python >= 3.11 not found","hint":"Install Python 3.11+ or set SQUAD_BRIDGE_PYTHON to its path."}'
    exit 1
}
if (-not (Test-Path -LiteralPath $engine)) {
    Write-Output ('{"ok":false,"error":"engine not found","hint":"Reinstall the squad extension: specify extension add squad"}')
    exit 1
}

# Keep the engine's UTF-8 output intact (Windows consoles default to a legacy code page).
$env:PYTHONIOENCODING = 'utf-8'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { Write-Verbose 'Console output encoding left unchanged.' }

$exe = $py[0]
$pre = @()
if ($py.Count -gt 1) { $pre = $py[1..($py.Count - 1)] }
& $exe @pre $engine @args
exit $LASTEXITCODE
