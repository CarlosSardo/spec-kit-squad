#!/usr/bin/env python3
"""spec-kit-squad bridge engine (v2).

Deterministic bridge between Spec Kit artifacts (``specs/<feature>/``) and a
Squad v2 team (``.squad/``). Stdlib only (Python >= 3.11); PyYAML is used when
available, otherwise a built-in YAML-subset loader reads the config files.

Usage:
    python3 squad_bridge.py <subcommand> [--json] [--repo-root PATH] [--feature-dir PATH]

Subcommands: context, infer-team, apply-team, route, dispatch-plan, decisions, status.

Exit codes: 0 ok, 1 usage/prerequisite error, 2 health gate failed,
3 apply-team partially failed (a squad command failed; health passed).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ENGINE_VERSION = "2.0.0"
MIN_SQUAD_VERSION = "2.0.0"
ROUTING_SCHEMA = "speckit-squad-routing/v1"
PROPOSAL_SCHEMA = "speckit-squad-team-proposal/v1"
STATUS_EVIDENCE_SCHEMA = "speckit-squad-status/v1"
ROUTING_FILE = "squad-routing.json"
STATUS_EVIDENCE_FILE = "squad-status.json"
ROUTING_START = "<!-- speckit-squad:routing:start -->"
ROUTING_END = "<!-- speckit-squad:routing:end -->"
ANNOTATION_RE = re.compile(r"\s*<!--\s*squad:agent=[^>]*?-->\s*$")
LOCAL_BACKENDS = ("local", "worktree")
# Subcommands that write files: a config parse error is fatal for them instead of a warning.
WRITE_COMMANDS = ("apply-team", "route", "decisions")

# --------------------------------------------------------------------------
# Errors / small helpers
# --------------------------------------------------------------------------


class BridgeError(Exception):
    def __init__(self, message: str, hint: str = "", code: int = 1):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


def _rel(path: Optional[Path], root: Path) -> Optional[str]:
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# Optional inputs that were skipped because they are not valid UTF-8 (reported as warnings by main()).
_UNDECODABLE: List[str] = []


def _not_utf8_error(path: Path, exc: UnicodeDecodeError) -> BridgeError:
    return BridgeError(f"{path} is not valid UTF-8 (byte 0x{exc.object[exc.start]:02x} at offset {exc.start})",
                       "Re-save the file as UTF-8 and re-run.")


def _read_text(path: Path, required: bool = False, newline: Optional[str] = None) -> str:
    """File text ("" if missing). Invalid UTF-8 raises BridgeError when ``required``, else is skipped with a warning."""
    try:
        with open(path, "r", encoding="utf-8", newline=newline) as fh:
            return fh.read()
    except OSError:
        return ""
    except UnicodeDecodeError as exc:
        if required:
            raise _not_utf8_error(path, exc)
        _UNDECODABLE.append(str(path))
        return ""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None


def _write_text_if_changed(path: Path, content: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8", newline="") as fh:
            if fh.read() == content:
                return False
    except (OSError, UnicodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    return True


def _slug(text: str, limit: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].rstrip("-")) or "entry"


# --------------------------------------------------------------------------
# YAML subset loader
# --------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    out = []
    quote = None
    prev = " "
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            out.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                prev = "x"
                continue
            if ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == "#" and prev.isspace():
                break
            out.append(ch)
        prev = ch
        i += 1
    return "".join(out).rstrip()


def _split_top_level(text: str, sep: str = ",") -> List[str]:
    parts, buf, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return [p for p in parts if p != ""]


def _find_key_colon(text: str) -> int:
    """Index of the ``:`` separating a mapping key from its value, or -1."""
    quote = None
    depth = 0
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"') and (i == 0 or text[i - 1] in " {,["):
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == ":" and depth == 0 and (i + 1 == len(text) or text[i + 1] in " \t"):
            return i
    return -1


def _yaml_key(raw: str) -> str:
    if raw.startswith("*"):
        # PyYAML reads an unquoted leading '*' as an alias and rejects the file.
        raise ValueError(f"unquoted key {raw!r} starts with '*'; quote the glob, e.g. \"{raw}\": ...")
    return _unquote(raw)


def _unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == s[-1] == '"':
        try:
            return json.loads(s)
        except ValueError:
            return s[1:-1]
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


_INT_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_RE = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+(\.\d*)?[eE][-+]?\d+)$")


def parse_yaml_scalar(raw: str) -> Any:
    s = raw.strip()
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    if s[0] in ("'", '"'):
        return _unquote(s)
    if s.startswith("[") and s.endswith("]"):
        return [parse_yaml_scalar(p) for p in _split_top_level(s[1:-1])]
    if s.startswith("{") and s.endswith("}"):
        result: Dict[str, Any] = {}
        for item in _split_top_level(s[1:-1]):
            idx = _find_key_colon(item)
            if idx < 0:
                raise ValueError(f"invalid flow mapping item: {item!r}")
            result[_yaml_key(item[:idx].strip())] = parse_yaml_scalar(item[idx + 1:])
        return result
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s):
        return float(s)
    return s


def _yaml_lines(text: str) -> List[Tuple[int, str]]:
    lines = []
    for raw in text.replace("\t", "  ").splitlines():
        if raw.strip() in ("---", "..."):
            continue
        stripped = _strip_yaml_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.strip()))
    return lines


def _is_list_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(lines: List[Tuple[int, str]], i: int, indent: int) -> Tuple[Any, int]:
    if i >= len(lines):
        return None, i
    if _is_list_item(lines[i][1]):
        return _parse_list(lines, i, indent)
    return _parse_map(lines, i, indent)


def _parse_list(lines, i, indent):
    items: List[Any] = []
    while i < len(lines) and lines[i][0] == indent and _is_list_item(lines[i][1]):
        content = lines[i][1]
        rest = content[1:].lstrip()
        if rest == "":
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                value, i = _parse_block(lines, i, lines[i][0])
            else:
                value = None
            items.append(value)
            continue
        if _find_key_colon(rest) > 0 and not rest.startswith(("[", "{")):
            col = indent + (len(content) - len(rest))
            lines[i] = (col, rest)
            value, i = _parse_map(lines, i, col)
            items.append(value)
            continue
        items.append(parse_yaml_scalar(rest))
        i += 1
    return items, i


def _parse_map(lines, i, indent):
    result: Dict[str, Any] = {}
    while i < len(lines) and lines[i][0] == indent and not _is_list_item(lines[i][1]):
        content = lines[i][1]
        idx = _find_key_colon(content)
        if idx < 0:
            raise ValueError(f"expected 'key: value', got {content!r}")
        key = _yaml_key(content[:idx].strip())
        rest = content[idx + 1:].strip()
        i += 1
        if rest in ("|", ">", "|-", ">-", "|+", ">+"):
            block = []
            while i < len(lines) and lines[i][0] > indent:
                block.append(lines[i][1])
                i += 1
            joiner = "\n" if rest.startswith("|") else " "
            result[key] = joiner.join(block) + ("" if rest.endswith("-") else "\n")
        elif rest == "":
            if i < len(lines) and lines[i][0] > indent:
                result[key], i = _parse_block(lines, i, lines[i][0])
            elif i < len(lines) and lines[i][0] == indent and _is_list_item(lines[i][1]):
                result[key], i = _parse_list(lines, i, indent)
            else:
                result[key] = None
        else:
            result[key] = parse_yaml_scalar(rest)
    return result, i


def load_yaml_subset(text: str) -> Any:
    """Parse the YAML subset used by config files.

    Supports nested block maps and lists, scalars (str/int/float/bool/null),
    quoted strings/keys, inline ``[]``/``{}`` flow collections, ``|``/``>``
    block scalars and ``#`` comments.
    """
    lines = _yaml_lines(text)
    if not lines:
        return None
    value, i = _parse_block(lines, 0, lines[0][0])
    if i < len(lines):
        raise ValueError(f"unexpected indentation near {lines[i][1]!r}")
    return value


def load_yaml(text: str) -> Any:
    try:
        import yaml  # type: ignore
    except ImportError:
        return load_yaml_subset(text)
    return yaml.safe_load(text)


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

DEFAULT_CONFIG: Dict[str, Any] = {
    "client": "auto",
    "roster_extras": [],
    "init_workflows": True,
    "routing": {"strategy": "path-first", "unrouted": "lead", "ownership": {}},
    "dispatch": {"copilot": False},
    "models": {},
}

# Shape used only to split SPECKIT_SQUAD_* names into nested keys.
CONFIG_SCHEMA: Dict[str, Any] = {
    "client": "",
    "roster_extras": [],
    "init_workflows": True,
    "routing": {"strategy": "", "unrouted": "", "ownership": {}},
    "dispatch": {"copilot": False},
    "models": {
        "default_model": "",
        "model_profile": "",
        "agent_overrides": {},
        "reasoning_effort": "",
        "agent_reasoning_overrides": {},
    },
}

V1_KEYS = {
    "agent_model": "use models.default_model",
    "routing_strategy": "use routing.strategy (path-first | keyword | round-robin)",
    "squad_root": "no longer used; Squad resolves its own root",
    "auto_generate": "use the after_plan hook (speckit.squad.sync)",
    "model_tiers": "use models.* (mapped to .squad/config.json)",
    "default_capability_level": "no longer used; charters come from `squad hire`",
}


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _coerce_env_value(raw: str, template: Any) -> Any:
    if isinstance(template, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(template, list):
        s = raw.strip()
        if s.startswith("["):
            try:
                return json.loads(s)
            except ValueError:
                return parse_yaml_scalar(s)
        return [p.strip() for p in s.split(",") if p.strip()]
    if isinstance(template, dict):
        s = raw.strip()
        try:
            value = json.loads(s)
        except ValueError:
            value = parse_yaml_scalar(s)
        return value if isinstance(value, dict) else {}
    if isinstance(template, str):
        return raw
    return parse_yaml_scalar(raw)


def env_config(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Map ``SPECKIT_SQUAD_*`` variables into the ``squad:`` config tree.

    ``_`` separates nesting levels, but known keys that themselves contain
    ``_`` (``roster_extras``, ``init_workflows``, ``default_model``…) are
    matched greedily first, so ``SPECKIT_SQUAD_ROSTER_EXTRAS`` sets
    ``roster_extras`` and ``SPECKIT_SQUAD_ROUTING_UNROUTED`` sets
    ``routing.unrouted``.
    """
    environ = os.environ if environ is None else environ
    result: Dict[str, Any] = {}
    prefix = "SPECKIT_SQUAD_"
    for name in sorted(environ):
        if not name.startswith(prefix):
            continue
        tokens = [t for t in name[len(prefix):].lower().split("_") if t]
        if not tokens:
            continue
        path: List[str] = []
        node: Any = CONFIG_SCHEMA
        while tokens:
            matched = False
            if isinstance(node, dict) and node:
                for j in range(len(tokens), 0, -1):
                    cand = "_".join(tokens[:j])
                    if cand in node:
                        path.append(cand)
                        node = node[cand]
                        tokens = tokens[j:]
                        matched = True
                        break
            if not matched:
                path.append("_".join(tokens))
                node = None
                tokens = []
        value = _coerce_env_value(environ[name], node)
        cur = result
        for part in path[:-1]:
            if not isinstance(cur.get(part), dict):
                cur[part] = {}
            cur = cur[part]
        if not isinstance(cur.get(path[-1]), dict) or isinstance(value, dict):
            cur[path[-1]] = value
    return result


def _load_config_file(path: Path, warnings: List[str], strict: bool = False) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - any read/parse error
        message = f"could not parse {path.name}: {exc}"
        if strict:
            raise BridgeError(message, f"Fix {path} and re-run (quote keys that start with '*', "
                                       "e.g. \"*.sql\": data).")
        warnings.append(message + "; file ignored")
        return {}
    if not isinstance(data, dict):
        return {}
    section = data.get("squad", data) if isinstance(data.get("squad"), dict) else data
    for key, hint in V1_KEYS.items():
        if key in section:
            warnings.append(f"{path.name}: v1 key '{key}' is ignored ({hint})")
    return section


def load_config(repo_root: Path, warnings: List[str], environ: Optional[Dict[str, str]] = None,
                strict: bool = False) -> Dict[str, Any]:
    """defaults < squad-config.yml < local-config.yml < SPECKIT_SQUAD_* env.

    ``strict`` (writes and dispatch planning) turns unparsable config into a BridgeError, not a warning.
    """
    cfg_dir = repo_root / ".specify" / "extensions" / "squad"
    merged = deep_merge(DEFAULT_CONFIG, {})
    merged = deep_merge(merged, _load_config_file(cfg_dir / "squad-config.yml", warnings, strict))
    merged = deep_merge(merged, _load_config_file(cfg_dir / "local-config.yml", warnings, strict))
    merged = deep_merge(merged, env_config(environ))
    for key in V1_KEYS:
        merged.pop(key, None)
    if not isinstance(merged.get("routing"), dict):
        merged["routing"] = dict(DEFAULT_CONFIG["routing"])
    merged["routing"] = deep_merge(DEFAULT_CONFIG["routing"], merged["routing"])
    if not isinstance(merged["routing"].get("ownership"), dict):
        merged["routing"]["ownership"] = {}
    if not isinstance(merged.get("dispatch"), dict):
        merged["dispatch"] = dict(DEFAULT_CONFIG["dispatch"])
    if not isinstance(merged.get("models"), dict):
        merged["models"] = {}
    extras = merged.get("roster_extras")
    if isinstance(extras, str):
        merged["roster_extras"] = [e.strip() for e in extras.split(",") if e.strip()]
    elif not isinstance(extras, list):
        merged["roster_extras"] = []
    strategy = merged["routing"].get("strategy")
    if strategy not in ("path-first", "keyword", "round-robin"):
        warnings.append(f"unknown routing.strategy {strategy!r}; using path-first")
        merged["routing"]["strategy"] = "path-first"
    return merged


# --------------------------------------------------------------------------
# Repository / feature resolution
# --------------------------------------------------------------------------


def _git(args: List[str], cwd: Path) -> Optional[str]:
    try:
        out = subprocess.run(
            ["git"] + args, cwd=str(cwd), capture_output=True, text=True, timeout=15,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip()


def find_repo_root(explicit: Optional[str]) -> Path:
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise BridgeError(f"--repo-root does not exist: {explicit}")
        return root
    init_dir = os.environ.get("SPECIFY_INIT_DIR")
    if init_dir and Path(init_dir).is_dir():
        return Path(init_dir).resolve()
    cur = Path.cwd().resolve()
    for cand in [cur] + list(cur.parents):
        if (cand / ".specify").is_dir():
            return cand
    top = _git(["rev-parse", "--show-toplevel"], cur)
    if top:
        return Path(top).resolve()
    return cur


def extension_dir() -> Path:
    return Path(__file__).resolve().parents[2]


_FEATURE_DIR_RE = re.compile(r"^(\d{3,}|\d{8}-\d{6})-")


def _is_feature_dir(path: Path) -> bool:
    return path.is_dir() and any((path / f).is_file() for f in ("spec.md", "plan.md", "tasks.md"))


def list_features(repo_root: Path) -> List[Path]:
    """Feature dirs under specs/ (also one nested scope level: specs/<scope>/<feature>)."""
    specs = repo_root / "specs"
    if not specs.is_dir():
        return []
    found: List[Path] = []
    for child in sorted(specs.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if _is_feature_dir(child):
            found.append(child)
            continue
        for sub in sorted(child.iterdir()):
            if _is_feature_dir(sub):
                found.append(sub)
    return found


def _feature_sort_key(path: Path) -> Tuple[str, str]:
    m = _FEATURE_DIR_RE.match(path.name)
    num = m.group(1) if m else ""
    return (num.zfill(20) if num.isdigit() else num, path.name)


def resolve_feature(repo_root: Path, explicit: Optional[str], environ=None) -> Tuple[Optional[Path], str]:
    """Resolve the active feature directory.

    Order: --feature-dir, SPECIFY_FEATURE_DIRECTORY, .specify/feature.json
    (``feature_directory``, as written by Spec Kit core), SPECIFY_FEATURE
    (name under specs/), git branch (exact or numeric prefix), latest
    numbered specs/NNN-* directory.
    """
    environ = os.environ if environ is None else environ

    def _abs(value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else repo_root / p

    if explicit:
        p = _abs(explicit)
        if not p.is_dir():
            raise BridgeError(f"feature directory not found: {explicit}",
                              "Pass an existing specs/<feature> directory to --feature-dir.")
        return p.resolve(), "--feature-dir"
    env_dir = environ.get("SPECIFY_FEATURE_DIRECTORY", "")
    if env_dir:
        p = _abs(env_dir)
        if p.is_dir():
            return p.resolve(), "SPECIFY_FEATURE_DIRECTORY"
    fj = _read_json(repo_root / ".specify" / "feature.json")
    if isinstance(fj, dict) and isinstance(fj.get("feature_directory"), str) and fj["feature_directory"]:
        p = _abs(fj["feature_directory"])
        if p.is_dir():
            return p.resolve(), ".specify/feature.json"
    name = environ.get("SPECIFY_FEATURE", "")
    if name:
        p = repo_root / "specs" / name
        if p.is_dir():
            return p.resolve(), "SPECIFY_FEATURE"
    features = list_features(repo_root)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root) or _git(["symbolic-ref", "--short", "HEAD"],
                                                                            repo_root)
    if branch and branch != "HEAD":
        leaf = branch.split("/")[-1]
        for cand in (branch, leaf):
            p = repo_root / "specs" / cand
            if p.is_dir():
                return p.resolve(), "git-branch"
        m = _FEATURE_DIR_RE.match(leaf)
        if m:
            for f in features:
                if f.name.startswith(m.group(1) + "-"):
                    return f.resolve(), "git-branch-prefix"
    numbered = [f for f in features if _FEATURE_DIR_RE.match(f.name)]
    if numbered:
        return sorted(numbered, key=_feature_sort_key)[-1].resolve(), "latest-numbered"
    return None, "none"


def require_feature(ctx: "Context") -> Path:
    if ctx.feature_dir is None:
        raise BridgeError("no Spec Kit feature directory found",
                          "Run /speckit.specify first, or pass --feature-dir specs/<feature>.")
    return ctx.feature_dir


# --------------------------------------------------------------------------
# Spec Kit integration detection
# --------------------------------------------------------------------------

CLIENT_MAP = {
    "copilot": "copilot",
    "claude": "claude",
    "cursor-agent": "cursor",
    "cursor": "cursor",
    "codex": "codex",
    "opencode": "opencode",
    "kiro-cli": "kiro",
    "kiro": "kiro",
    "agy": "antigravity",
}


def detect_speckit(repo_root: Path) -> Dict[str, Any]:
    """Read .specify/integration.json (preferred) and .specify/init-options.json."""
    opts = _read_json(repo_root / ".specify" / "init-options.json")
    opts = opts if isinstance(opts, dict) else {}
    state = _read_json(repo_root / ".specify" / "integration.json")
    state = state if isinstance(state, dict) else {}
    integration = None
    for value in (state.get("default_integration"), state.get("integration"),
                  opts.get("integration"), opts.get("ai")):
        if isinstance(value, str) and value.strip():
            integration = value.strip()
            break
    installed = state.get("installed_integrations")
    if integration is None and isinstance(installed, list) and installed:
        integration = str(installed[0])
    script_type = opts.get("script") if isinstance(opts.get("script"), str) else None
    if script_type is None:
        settings = state.get("integration_settings")
        if isinstance(settings, dict) and integration and isinstance(settings.get(integration), dict):
            script_type = settings[integration].get("script")
    version = opts.get("speckit_version") or state.get("version")
    return {
        "initialized": (repo_root / ".specify").is_dir(),
        "integration": integration,
        "script_type": script_type,
        "version": version if isinstance(version, str) else None,
        "ai_skills": opts.get("ai_skills") is True,
    }


def map_client(integration: Optional[str]) -> str:
    if not integration:
        return "copilot"
    return CLIENT_MAP.get(integration.strip().lower(), "copilot")


# --------------------------------------------------------------------------
# Squad CLI + state (read-only parsing of .squad/)
# --------------------------------------------------------------------------

BUILTIN_ROLES: Dict[str, str] = {
    "lead": "Lead / Architect",
    "frontend": "Frontend Developer",
    "backend": "Backend Developer",
    "fullstack": "Full-Stack Developer",
    "reviewer": "Code Reviewer",
    "tester": "Test Engineer",
    "security": "Security Engineer",
    "data": "Data Engineer",
    "ai": "AI / ML Engineer",
    "fact-checker": "Fact Checker",
    "devops": "DevOps Engineer",
    "docs": "Technical Writer",
    "designer": "UI/UX Designer",
    "marketing-strategist": "Marketing Strategist",
    "sales-strategist": "Sales Strategist",
    "product-manager": "Product Manager",
    "project-manager": "Project Manager",
    "support-specialist": "Support Specialist",
    "game-developer": "Game Developer",
    "media-buyer": "Media Buyer",
    "compliance-legal": "Compliance & Legal",
}
BUILTIN_AGENT_IDS = {"scribe", "ralph", "rai", "fact-checker", "fact checker", "copilot", "@copilot", "squad"}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _version_tuple(v: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", v.split("-")[0])
    return tuple(int(n) for n in nums[:3]) or (0,)


class SquadCLI:
    def __init__(self, argv: Optional[List[str]], source: str):
        self.argv = argv
        self.source = source
        self._version: Optional[str] = None
        self._roles: Optional[Dict[str, str]] = None

    @property
    def available(self) -> bool:
        return bool(self.argv)

    def display(self) -> Optional[str]:
        return " ".join(self.argv) if self.argv else None

    def run(self, args: List[str], cwd: Path, timeout: int = 300) -> subprocess.CompletedProcess:
        if not self.argv:
            raise BridgeError("squad CLI not found",
                              "Install it: npm install -g @bradygaster/squad-cli (>= 2.0.0), "
                              "or set SQUAD_CLI, or SQUAD_ALLOW_NPX=1.")
        env = dict(os.environ)
        env.setdefault("NO_COLOR", "1")
        env["FORCE_COLOR"] = "0"
        try:
            proc = subprocess.run(
                self.argv + args, cwd=str(cwd), capture_output=True, text=True,
                timeout=timeout, stdin=subprocess.DEVNULL, env=env,
                encoding="utf-8", errors="replace",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BridgeError(f"failed to run squad {' '.join(args)}: {exc}")
        proc.stdout = ANSI_RE.sub("", proc.stdout or "")
        proc.stderr = ANSI_RE.sub("", proc.stderr or "")
        return proc

    def version(self, cwd: Path) -> Optional[str]:
        if self._version is None and self.available:
            try:
                proc = self.run(["--version"], cwd, timeout=120)
                m = re.search(r"\d+\.\d+\.\d+[\w.-]*", proc.stdout + proc.stderr)
                self._version = m.group(0) if m else ""
            except BridgeError:
                self._version = ""
        return self._version or None

    def roles(self, cwd: Path) -> Dict[str, str]:
        """Role ids listed by ``squad roles`` (falls back to the v2.0.0 built-ins)."""
        if self._roles is None:
            roles: Dict[str, str] = {}
            if self.available:
                try:
                    proc = self.run(["roles"], cwd, timeout=120)
                    for line in proc.stdout.splitlines():
                        m = re.match(r"^\s+\S+\s+([a-z][a-z0-9-]*)\s{2,}(.+?)(?:\s{2,}|$)", line)
                        if m:
                            roles[m.group(1)] = m.group(2).strip()
                except BridgeError:
                    roles = {}
            self._roles = roles or dict(BUILTIN_ROLES)
        return self._roles


def _strip_quotes(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def _split_command(value: str, posix: bool) -> List[str]:
    """Split a command line; non-POSIX shlex keeps surrounding quotes, so strip one matching pair per token."""
    parts = shlex.split(value, posix=posix)
    return parts if posix else [_strip_quotes(p) for p in parts]


def resolve_squad_cli(repo_root: Path, environ=None) -> SquadCLI:
    """$SQUAD_CLI, then `squad` on PATH, then .squad/squad.mjs, then npx (SQUAD_ALLOW_NPX=1)."""
    environ = os.environ if environ is None else environ
    explicit = environ.get("SQUAD_CLI", "").strip()
    if explicit:
        if Path(_strip_quotes(explicit)).is_file():
            explicit = _strip_quotes(explicit)
            argv = [explicit]
            if explicit.endswith((".js", ".mjs", ".cjs")):
                node = shutil.which("node")
                argv = [node, explicit] if node else argv
            elif explicit.endswith(".py"):
                argv = [sys.executable, explicit]
            return SquadCLI(argv, "SQUAD_CLI")
        parts = _split_command(explicit, posix=os.name != "nt")
        if parts and shutil.which(parts[0]):
            return SquadCLI([shutil.which(parts[0]) or parts[0]] + parts[1:], "SQUAD_CLI")
        return SquadCLI(parts or None, "SQUAD_CLI")
    found = shutil.which("squad")
    if found:
        return SquadCLI([found], "PATH")
    launcher = repo_root / ".squad" / "squad.mjs"
    node = shutil.which("node")
    if launcher.is_file() and node:
        return SquadCLI([node, str(launcher)], ".squad/squad.mjs")
    if environ.get("SQUAD_ALLOW_NPX") == "1":
        npx = shutil.which("npx")
        if npx:
            return SquadCLI([npx, "-y", f"@bradygaster/squad-cli@{MIN_SQUAD_VERSION}"], "npx")
    return SquadCLI(None, "missing")


def squad_dir_for(repo_root: Path, warnings: Optional[List[str]] = None) -> Path:
    local = repo_root / ".squad"
    cfg = _read_json(local / "config.json")
    if isinstance(cfg, dict) and isinstance(cfg.get("teamRoot"), str) and cfg["teamRoot"] not in ("", "."):
        team_root = Path(cfg["teamRoot"]).expanduser()
        if not team_root.is_absolute():
            team_root = (repo_root / team_root).resolve()
        if (team_root / ".squad").is_dir():
            if warnings is not None:
                warnings.append(f"remote team root in use: {team_root}")
            return team_root / ".squad"
    return local


def _clean_cell(cell: str) -> str:
    return re.sub(r"[`*_]", "", cell).strip()


def _status_from_cell(cell: str) -> str:
    low = cell.lower()
    for key in ("retired", "alumni", "inactive", "active"):
        if key in low:
            return "retired" if key == "alumni" else key
    return re.sub(r"[^\w\s-]", "", low).strip() or "unknown"


def parse_team_md(text: str) -> List[Dict[str, str]]:
    """Parse member tables from team.md (read-only)."""
    members: List[Dict[str, str]] = []
    section_kind: Optional[str] = None
    header: Optional[List[str]] = None
    for line in text.splitlines():
        s = line.strip()
        h = re.match(r"^(#{1,6})\s+(.+?)\s*#*$", s)
        if h:
            title = h.group(2).strip().lower()
            header = None
            section_kind = None
            if h.group(1) == "##":
                if re.match(r"^(roster|team roster|members?|team members?|agents?)$", title):
                    section_kind = "specialist"
                elif "built-in" in title or "support" in title:
                    section_kind = "builtin"
                elif "coding agent" in title:
                    section_kind = "coding-agent"
                elif "human" in title:
                    section_kind = "human"
            continue
        if not s.startswith("|"):
            header = None
            continue
        if section_kind is None:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            if any(_clean_cell(c).lower() == "name" for c in cells):
                header = [_clean_cell(c).lower() for c in cells]
            continue
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
            continue

        def get(key: str) -> str:
            for idx, col in enumerate(header or []):
                if key in col and idx < len(cells):
                    return cells[idx]
            return ""

        name = _clean_cell(get("name"))
        if not name:
            continue
        members.append({
            "name": name,
            "role": _clean_cell(get("role")),
            "status_text": get("status"),
            "kind": section_kind,
        })
    return members


class Roster:
    """Agents available for routing (active specialists + coding agent flag)."""

    def __init__(self, members: List[Dict[str, Any]]):
        self.members = members
        self.specialists = [m for m in members if m.get("kind") == "specialist" and m.get("status") == "active"]
        self.has_copilot = any(m.get("kind") == "coding-agent" and "copilot" in m["name"].lower() for m in members)

    @property
    def names(self) -> List[str]:
        return [m["name"] for m in self.specialists]

    def agent_for_role(self, role: str) -> Optional[str]:
        for m in self.specialists:
            if m.get("role_id") == role:
                return m["name"]
        for m in self.specialists:
            if m.get("role_id") is None and m["name"].lower() == role:
                return m["name"]
        return None

    def find(self, name: str) -> Optional[str]:
        for m in self.specialists:
            if m["name"].lower() == name.lower():
                return m["name"]
        return None

    def role_of(self, name: str) -> Optional[str]:
        for m in self.specialists:
            if m["name"].lower() == name.lower():
                return m.get("role_id")
        return None


def role_id_for(role_text: str, roles: Dict[str, str]) -> Optional[str]:
    if not role_text:
        return None
    low = role_text.strip().lower()
    if low in roles:
        return low
    for table in (roles, BUILTIN_ROLES):
        for rid, title in table.items():
            if title.lower() == low:
                return rid
    return None


def read_members(squad_dir: Path, roles: Dict[str, str]) -> List[Dict[str, Any]]:
    """Members from team.md tables, status reconciled with casting/registry.json."""
    team = _read_text(squad_dir / "team.md", required=True)
    registry = _read_json(squad_dir / "casting" / "registry.json")
    reg_agents = registry.get("agents") if isinstance(registry, dict) else None
    reg_agents = reg_agents if isinstance(reg_agents, dict) else {}
    by_key = {}
    for aid, entry in reg_agents.items():
        if isinstance(entry, dict):
            by_key[aid.lower()] = (aid, entry)
            pname = entry.get("persistent_name")
            if isinstance(pname, str):
                by_key[pname.lower()] = (aid, entry)
    members: List[Dict[str, Any]] = []
    seen = set()
    for row in parse_team_md(team):
        name = row["name"]
        status = _status_from_cell(row["status_text"])
        reg = by_key.get(name.lower()) if row["kind"] == "specialist" else None
        if reg:
            status = str(reg[1].get("status") or status)
            seen.add(reg[0].lower())
        members.append({
            "name": name,
            "role": row["role"],
            "role_id": role_id_for(row["role"], roles) if row["kind"] == "specialist" else None,
            "status": status,
            "kind": row["kind"],
            "registered": bool(reg),
        })
    for aid, entry in reg_agents.items():
        if aid.lower() in seen or not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "")
        members.append({
            "name": str(entry.get("persistent_name") or aid),
            "role": role,
            "role_id": role_id_for(role, roles),
            "status": str(entry.get("status") or "unknown"),
            "kind": "specialist",
            "registered": True,
        })
    return members


def parse_health_output(text: str) -> Optional[Dict[str, Any]]:
    start = text.find("{")
    if start < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def run_health(cli: SquadCLI, repo_root: Path) -> Optional[Dict[str, Any]]:
    if not cli.available:
        return None
    proc = cli.run(["health", "--json"], repo_root, timeout=180)
    data = parse_health_output(proc.stdout)
    if data is None:
        return {"status": "error", "checks": [], "error": (proc.stderr or proc.stdout).strip()[:500]}
    return data


def health_ok(health: Optional[Dict[str, Any]]) -> bool:
    return bool(health) and health.get("status") in ("pass", "warn")


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------


class Context:
    def __init__(self, args: argparse.Namespace, environ=None):
        self.environ = os.environ if environ is None else environ
        self.warnings: List[str] = []
        self.repo_root = find_repo_root(getattr(args, "repo_root", None))
        self.extension_dir = extension_dir()
        self.config = load_config(self.repo_root, self.warnings, self.environ,
                                  strict=getattr(args, "command", None) in WRITE_COMMANDS + ("dispatch-plan",))
        self.feature_dir, self.feature_source = resolve_feature(
            self.repo_root, getattr(args, "feature_dir", None), self.environ)
        self.features = list_features(self.repo_root)
        self.speckit = detect_speckit(self.repo_root)
        self.cli = resolve_squad_cli(self.repo_root, self.environ)
        self.squad_dir = squad_dir_for(self.repo_root, self.warnings)
        self._members: Optional[List[Dict[str, Any]]] = None

    def rel(self, path: Optional[Path]) -> Optional[str]:
        return _rel(path, self.repo_root)

    def path_arg(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else self.repo_root / p

    @property
    def squad_initialized(self) -> bool:
        return (self.squad_dir / "team.md").is_file()

    @property
    def sdk_mode(self) -> bool:
        return (self.repo_root / "squad.config.ts").is_file()

    @property
    def state_backend(self) -> str:
        cfg = _read_json(self.repo_root / ".squad" / "config.json")
        if isinstance(cfg, dict) and isinstance(cfg.get("stateBackend"), str):
            return cfg["stateBackend"]
        return "local"

    @property
    def client(self) -> str:
        configured = str(self.config.get("client") or "auto").strip().lower()
        if configured and configured != "auto":
            return configured
        return map_client(self.speckit.get("integration"))

    def roles(self) -> Dict[str, str]:
        return self.cli.roles(self.repo_root)

    def members(self, refresh: bool = False) -> List[Dict[str, Any]]:
        if self._members is None or refresh:
            self._members = read_members(self.squad_dir, self.roles()) if self.squad_initialized else []
        return self._members

    def roster(self, refresh: bool = False) -> Roster:
        return Roster(self.members(refresh))


# --------------------------------------------------------------------------
# tasks.md parsing
# --------------------------------------------------------------------------

TASK_RE = re.compile(r"^(\s*[-*]\s+\[([ xX])\]\s+)(T\d{3,})\b(.*)$")
PATH_EXTS = (
    "py|pyi|ts|tsx|js|jsx|mjs|cjs|vue|svelte|css|scss|sass|less|html|htm|md|mdx|json|ya?ml|toml|ini|cfg|"
    "sql|prisma|graphql|gql|proto|go|rs|java|kt|kts|cs|csproj|sln|rb|php|swift|c|cc|cpp|h|hpp|sh|bash|ps1|"
    "psm1|tf|tfvars|bicep|bicepparam|env|lock|txt|xml|gradle|ipynb"
)
PATH_RE = re.compile(
    r"(?<![\w/.@-])("
    r"(?:\.{0,2}/)?(?:[\w@.+-]+/)+[\w@.+\[\]{}*-]*"
    r"|[\w.+-]+\.(?:" + PATH_EXTS + r")"
    r"|Dockerfile(?:\.[\w-]+)?|Makefile|docker-compose(?:\.[\w-]+)?\.ya?ml"
    r")(?![\w/])",
)
_FILE_LIKE_RE = re.compile(r"\.(" + PATH_EXTS + r")$|^Dockerfile|^Makefile|^docker-compose", re.I)
_PATHY_DIR_RE = re.compile(r"(^|/)(src|lib|app|apps|api|web|tests?|docs|infra|db|packages|frontend|backend|server|"
                           r"client|scripts|\.github)/", re.I)


def extract_paths(text: str) -> List[str]:
    """Repo-relative file paths in task text; the path following " in " (Spec Kit convention) comes first."""
    paths: List[str] = []
    preferred: List[str] = []
    text = re.sub(r"https?://[^\s`<>]+", "", text)
    for m in PATH_RE.finditer(text):
        p = m.group(1).strip("`'\"()[],;:")
        if p.endswith("."):
            p = p.rstrip(".")
        start = m.start(1)
        formatted = start > 0 and text[start - 1] == "`"
        if text[max(0, start - 8):start].lower().endswith(("http://", "https://")) or "://" in p:
            continue
        if not p or p in ("/", "./", "../") or re.match(r"^\d+(\.\d+)+$", p):
            continue
        if "/" not in p and not _FILE_LIKE_RE.search(p):
            continue
        if ("/" not in p and "." in p and not formatted
                and not p.startswith(("Dockerfile.", "Makefile."))):
            stem = p.rsplit(".", 1)[0]
            if not (stem.islower() or stem.isupper() or "-" in stem or "_" in stem):
                # Unformatted mixed-case dotted names can be product names, not files.
                continue
        file_like = bool(_FILE_LIKE_RE.search(p.rstrip("/").rsplit("/", 1)[-1]))
        if p.startswith("/") and not (file_like and _PATHY_DIR_RE.search(p)):
            # "GET /api/albums", "/api/v1/albums/:id" are URL routes, not repo-relative paths
            continue
        if "/" in p and not file_like and not p.endswith("/"):
            # "read/write", "UI/UX" style tokens are not file paths
            if not (formatted or _PATHY_DIR_RE.search(p + "/")):
                continue
        if p in paths:
            continue
        paths.append(p)
        if re.search(r"\b(?:in|at|under|to)\s+[`'\"(]*$", text[max(0, start - 12):start], re.I):
            preferred.append(p)
    return preferred + [p for p in paths if p not in preferred]


def task_paths(title: str) -> Tuple[List[str], List[str]]:
    """Separate writable paths from cited constraints and source documents."""
    reference_blocks = list(re.finditer(
        r"\((?:(?:canonical\s+constraints?|references?|sources?)\s*:|see(?:\s+also)?\b)[^)]*\)",
        title, re.I))
    targets: List[str] = []
    references: List[str] = []
    cues = re.compile(r"\b(from|see(?: also)?(?: details)?(?: in)?|references?|sources?|constraints?|"
                      r"per|according to|based on|as defined in|refer(?:ring)? to|following|using|"
                      r"in|at|under|to|edit|update|modify|create|write|add)\b", re.I)
    target_cues = {"in", "at", "under", "to", "edit", "update", "modify", "create", "write", "add"}
    paths = extract_paths(title)
    occurrences = {path: list(re.finditer(r"(?<![\w/.@+-])" + re.escape(path) + r"(?![\w/])", title))
                   for path in paths}
    context = list(title)
    # Words inside paths or a parenthetical citation must not change later path intent.
    for match in reference_blocks + [m for matches in occurrences.values() for m in matches]:
        context[match.start():match.end()] = " " * (match.end() - match.start())
    context_text = "".join(context)
    clause_breaks = list(re.finditer(r"[,;.!?\n]|\b(?:and|or|but|then)\b", context_text, re.I))
    for path in paths:
        is_target = False
        for occurrence in occurrences[path]:
            if any(b.start() <= occurrence.start() < b.end() for b in reference_blocks):
                continue
            clause_start = max((b.end() for b in clause_breaks if b.end() <= occurrence.start()), default=0)
            preceding = list(cues.finditer(context_text[clause_start:occurrence.start()]))
            if not preceding or preceding[-1].group().lower() in target_cues:
                is_target = True
                break
        (targets if is_target else references).append(path)
    return targets, references


def parse_tasks(text: str) -> List[Dict[str, Any]]:
    """Parse Spec Kit task lines: ``- [ ] T001 [P] [US1] Description with path``."""
    tasks: List[Dict[str, Any]] = []
    phase: Optional[str] = None
    in_comment = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        if line.strip().startswith("<!--") and "-->" not in line:
            in_comment = True
            continue
        h = re.match(r"^##\s+(.+?)\s*$", line)
        if h:
            phase = h.group(1).strip()
            continue
        m = TASK_RE.match(line)
        if not m:
            continue
        rest = ANNOTATION_RE.sub("", m.group(4))
        parallel = False
        story = None
        while True:
            mm = re.match(r"^\s*\[(P|US\d+)\]", rest)
            if not mm:
                break
            if mm.group(1) == "P":
                parallel = True
            else:
                story = mm.group(1)
            rest = rest[mm.end():]
        title = re.sub(r"\s+", " ", rest).strip()
        paths, reference_paths = task_paths(title)
        tasks.append({
            "id": m.group(3),
            "title": title,
            "done": m.group(2).lower() == "x",
            "parallel": parallel,
            "story": story,
            "phase": phase,
            "paths": paths,
            "reference_paths": reference_paths,
            "line": lineno,
        })
    return tasks


def annotate_tasks(text: str, assignments: Dict[str, str]) -> Tuple[str, int]:
    """Idempotently append/update ``<!-- squad:agent=<n> -->`` on task lines."""
    out: List[str] = []
    changed = 0
    newline = "\r\n" if "\r\n" in text else "\n"
    in_comment = False
    for line in text.splitlines():
        # Same comment-block rule as parse_tasks: task lines inside <!-- ... --> are never annotated.
        if in_comment or (line.strip().startswith("<!--") and "-->" not in line):
            in_comment = "-->" not in line
            out.append(line)
            continue
        m = TASK_RE.match(line)
        if m and m.group(3) in assignments:
            base = ANNOTATION_RE.sub("", line).rstrip()
            new = f"{base} <!-- squad:agent={assignments[m.group(3)]} -->"
            if new != line:
                changed += 1
            out.append(new)
        else:
            out.append(line)
    result = newline.join(out)
    if text.endswith(("\n", "\r\n")):
        result += newline
    return result, changed


# --------------------------------------------------------------------------
# Domain inference
# --------------------------------------------------------------------------

DOMAIN_ORDER = ["lead", "frontend", "backend", "data", "ai", "security", "devops", "tester", "designer", "docs"]

DOMAIN_KEYWORDS: Dict[str, str] = {
    "frontend": r"\b(react|vue(?:\.js)?|angular|svelte(?:kit)?|next\.?js|nuxt|remix|css|scss|sass|tailwind\w*|html|"
                r"vite|webpack|ui|front-?end|single[- ]page app\w*|spa|browser|components?|web ?app|redux|zustand)\b",
    "backend": r"\b(apis?|rest(?:ful)?|graphql|grpc|fastapi|flask|django|express(?:\.js)?|nest\.?js|spring(?: boot)?|"
               r"asp\.net|server|back-?end|endpoints?|micro-?services?|web[- ]service|websockets?|"
               r"middleware|openapi)\b",
    "data": r"\b(postgres(?:ql)?|mysql|mariadb|sqlite|sql|t-sql|mongo(?:db)?|redis|cosmos ?db|dynamo ?db|database|"
            r"migrations?|schema|orm|sqlalchemy|prisma|alembic|entity framework|ef core|etl|data pipelines?|"
            r"data warehouse|kafka)\b",
    "tester": r"\b(pytest|jest|vitest|playwright|cypress|mocha|xunit|nunit|junit|unittest|testing library|e2e|"
              r"end-to-end tests?|integration tests?|contract tests?|unit tests?|tdd|test-first|test coverage)\b",
    "security": r"\b(auth[nz]?|authentication|authori[sz]ation|oauth2?|oidc|openid|jwt|secrets?|encrypt\w*|owasp|rbac|"
                r"csrf|xss|pii|gdpr|key ?vault|threat model\w*|sso|mfa|2fa|passwords?)\b",
    "devops": r"\b(docker\w*|containers?|kubernetes|k8s|aks|eks|gke|helm|ci/cd|ci|cd pipeline|github actions|"
              r"azure pipelines|terraform|bicep|pulumi|arm templates?|azure|aws|gcp|deploy\w*|infrastructure|iac|"
              r"observability|monitoring|app service|container apps)\b",
    "ai": r"\b(llms?|openai|azure openai|gpt-?\w*|embeddings?|rag|retrieval[- ]augmented|"
          r"vector (?:store|db|database|search|index)|langchain|semantic kernel|prompts?|prompt engineering|"
          r"(?:ai|llm) agents?|agentic|machine learning|ml models?|pytorch|tensorflow|hugging ?face|anthropic|"
          r"fine-?tun\w*)\b",
    "docs": r"\b(documentation site|docs site|developer docs|user guide|mkdocs|docusaurus|sphinx|api reference|"
            r"technical writing|tutorials?|readme)\b",
    "designer": r"\b(ux|ui/ux|user experience|design system|figma|wireframes?|mockups?|accessibility|a11y|wcag|"
                r"visual design|interaction design)\b",
}
DOMAIN_RES = {d: re.compile(p, re.I) for d, p in DOMAIN_KEYWORDS.items()}
# Minimum evidence items before a domain is proposed.
DOMAIN_THRESHOLD = {"docs": 2}

# First match wins; order resolves overlaps (tests/ before api/, frontend/ before models/ ...).
PATH_RULES: List[Tuple[str, "re.Pattern[str]"]] = [
    ("tester", re.compile(r"(^|/)(tests?|__tests__|e2e|cypress|playwright)/|(^|/)test_[^/]+\.py$|"
                          r"_test\.(py|go)$|\.(test|spec)\.[jt]sx?$|Tests?\.cs$", re.I)),
    ("devops", re.compile(r"(^|/)(infra|infrastructure|deploy|deployment|k8s|kubernetes|helm|charts|terraform|"
                          r"\.azure|\.devcontainer)/|(^|/)\.github/workflows/|(^|/)Dockerfile|docker-compose|"
                          r"\.tfvars?$|\.tf$|\.bicep(param)?$|(^|/)azure\.yaml$", re.I)),
    ("docs", re.compile(r"(^|/)docs?/|(^|/)(README|CHANGELOG|CONTRIBUTING)(\.md)?$|\.mdx$", re.I)),
    ("data", re.compile(r"(^|/)(migrations?|db|database|schema|schemas|alembic|prisma|seeds?|sql)/|\.sql$|"
                        r"\.prisma$", re.I)),
    ("frontend", re.compile(r"^(frontend|web|client|ui|apps/web|packages/web|packages/ui)/", re.I)),
    ("security", re.compile(r"(^|/)(auth|security|iam|identity)/|(^|/)(auth|security|oauth|jwt|permissions?)\.\w+$",
                            re.I)),
    ("ai", re.compile(r"(^|/)(ai|llm|ml|prompts|embeddings|rag)/", re.I)),
    # Code under a backend root (incl. its ORM models) belongs to backend.
    ("backend", re.compile(r"^(backend|server|api|apps/api|packages/api)/", re.I)),
    ("data", re.compile(r"(^|/)(models|entities|repositories)/", re.I)),
    ("frontend", re.compile(r"(^|/)(components|pages|views|styles|hooks|public|assets)/|\.(tsx|jsx|vue|svelte|css|"
                            r"scss|sass|less|html)$", re.I)),
    ("backend", re.compile(r"^(backend|server|api)/|(^|/)(api|server|services|routes|routers|controllers|handlers|"
                           r"endpoints|middleware)/", re.I)),
]

TEST_TASK_RE = re.compile(r"\b(tests?|testing|e2e)\b", re.I)


def domain_for_path(path: str) -> Optional[str]:
    p = re.sub(r"^\./", "", path)
    if p.startswith(("specs/", ".specify/", ".squad/")):
        return None
    for domain, rx in PATH_RULES:
        if rx.search(p):
            return domain
    return None


def _strip_html_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)


def _section_lines(text: str, wanted: Iterable[str]) -> List[Tuple[int, str]]:
    wanted_l = [w.lower() for w in wanted]
    out: List[Tuple[int, str]] = []
    keep = False
    for idx, line in enumerate(text.splitlines(), start=1):
        h = re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if h:
            title = h.group(2).strip().lower()
            keep = any(title.startswith(w) for w in wanted_l)
            continue
        if keep:
            out.append((idx, line))
    return out


def _skip_line(line: str) -> bool:
    s = line.strip()
    return (not s or "NEEDS CLARIFICATION" in s or "[e.g." in s
            or re.search(r"\[[A-Z][A-Z0-9_ ]+\]", s) is not None)


_EVIDENCE_BOUNDARY = re.compile(
    r";|(?<=[.!?])\s+|\b(?:but|however|whereas|yet)\b|"
    r"\b(?:and|then)\s+(?=(?:(?:we|it)\s+)?(?:uses?|using|deploy|run|build|provide|choose)\b)|"
    r",\s*(?=(?:(?:we|it)\s+)?(?:uses?|using|deploy|run|build|provide|choose)\b|"
    r"(?:(?:the|our|a)\s+)?[\w-]+\s+(?:uses?|requires?|provides?|deploys?|runs?|supports?|is|are)\b)", re.I)
_NEGATIVE_EVIDENCE = re.compile(
    r"\b(?:no|not(?!\s+only\b)|never|without|neither|cannot|can't|won't|"
    r"do(?:es)?n't|isn't|aren't|wasn't|shouldn't|mustn't|"
    r"avoid(?:ed|ing)?|exclud(?:e|ed|ing)|reject(?:ed|ing)?|"
    r"out[- ]of[- ]scope|non[- ]goals?|instead of|rather than|"
    r"alternatives?(?:\s+considered)?|not selected)\b", re.I)
_NEGATIVE_AFTER = re.compile(
    r"^\s*(?:[`*_)\]}]+\s*)*(?::\s*)?"
    r"(?:(?:server|service|database|schema|api|endpoint|deployment|infrastructure)\s+)?"
    r"(?:(?:is|are|was|were|be|remains?)\s+)?"
    r"(?:no\b|none\b|n/?a\b|not\b|never\b|isn't\b|aren't\b|wasn't\b|unnecessary\b|unneeded\b|"
    r"out[- ]of[- ]scope\b|exclud(?:ed|es)\b|reject(?:ed|s)\b|considered\b)", re.I)
_EXCLUDED_HEADING = re.compile(
    r"\b(?:out[- ]of[- ]scope|non[- ]goals?|exclusions?|rejected|"
    r"alternatives?(?:\s+considered)?|considered options?|options? considered|"
    r"not[- ](?:selected|used|in[- ]scope))\b", re.I)
_ALTERNATIVE_LINE = re.compile(
    r"^\s*[-*]?\s*[*_`]*(?:alternatives?(?:\s+considered)?|rejected alternatives?|"
    r"out[- ]of[- ]scope|non[- ]goals?)[*_`]*\s*:", re.I)
_SELECTED_CLAUSE = re.compile(
    r"^\s*[*_`]*(?:decision|selected|chosen|approved|we\s+(?:selected|chose|approved)|use)\b", re.I)
_AI_EMBEDDING_CONTEXT = re.compile(
    r"\b(?:llms?|openai|gpt|rag|vector|semantic|machine learning|neural|langchain|"
    r"pytorch|tensorflow|hugging ?face)\b|"
    r"\b(?:text|word|sentence|document|image|ai)\s+embeddings?\b|"
    r"\bembeddings?\s+(?:models?|vectors?|indexes?|indices|search|similarity|generation)\b|"
    r"\b(?:generat\w*|comput\w*|produc\w*|stor\w*|index\w*)\s+"
    r"(?:\w+\s+){0,2}embeddings?\b", re.I)
_AI_PROMPT_CONTEXT = re.compile(
    r"\b(?:llms?|openai|gpt|rag|chatbots?|agentic|"
    r"(?:language|foundation|generative|chat|ml)\s+models?|"
    r"(?:system|chat|few[- ]shot|ai)\s+prompts?|"
    r"prompts?\s+(?:engineering|templates?|chains?|injection))\b", re.I)
_DATABASE_CONTEXT = re.compile(
    r"\b(?:database|db|sql|postgres(?:ql)?|mysql|mariadb|sqlite|mongo(?:db)?|redis|"
    r"cosmos|dynamo|orm|sqlalchemy|prisma|alembic|entity framework|etl|data warehouse)\b", re.I)


def _evidence_clause(line: str, start: int, end: int) -> Tuple[str, int, int]:
    left, right = 0, len(line)
    for boundary in _EVIDENCE_BOUNDARY.finditer(line):
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.start() >= end:
            right = boundary.start()
            break
    return line[left:right], start - left, end - left


def _affirmative_evidence(line: str, start: int, end: int) -> bool:
    clause, start, end = _evidence_clause(line, start, end)
    before = re.sub(r"\([^()]*\)", "", clause[:start])
    return not _NEGATIVE_EVIDENCE.search(before) and not _NEGATIVE_AFTER.search(clause[end:])


def _local_database_mention(clause: str, start: int, end: int, term: str) -> bool:
    if term.lower() not in ("database", "db"):
        return False
    before, after = clause[:start], clause[end:]
    return bool(
        re.search(r"\b(?:in[- ]memory|browser(?:'s)?|client[- ]side|localstorage)"
                  r"(?:\s+[\w-]+){0,2}\s+$", before, re.I)
        or re.search(r"^\s+(?:(?:is|are|runs?|stores?|uses?|lives?|resides?|kept|stored)\s+){1,2}"
                     r"(?:(?:only|entirely)\s+)?(?:in\s+)?(?:browser(?:\s+storage)?|localstorage|memory)\b",
                     after, re.I)
    )


def _domain_match_is_specific(domain: str, line: str, match: "re.Match[str]") -> bool:
    clause, start, end = _evidence_clause(line, match.start(), match.end())
    term = match.group().lower()
    before = clause[:start].lower()
    if domain == "ai" and term in ("embedding", "embeddings"):
        return bool(_AI_EMBEDDING_CONTEXT.search(clause))
    if domain == "ai" and term in ("prompt", "prompts"):
        return bool(_AI_PROMPT_CONTEXT.search(clause))
    if domain == "data" and term in ("schema", "migration", "migrations"):
        return any(_affirmative_evidence(clause, m.start(), m.end())
                   and not _local_database_mention(clause, m.start(), m.end(), m.group())
                   for m in _DATABASE_CONTEXT.finditer(clause))
    if domain == "data" and term in ("database", "db"):
        return not _local_database_mention(clause, start, end, term)
    if domain == "backend" and term in ("api", "apis", "rest", "restful", "graphql", "grpc"):
        if re.search(r"\b(?:browser|storage|localstorage|dom|canvas|audio|web[- ]?audio|javascript|"
                     r"clipboard|geolocation|graphics|external|third[- ]party|remote|public|"
                     r"client[- ]side)(?:[- ]\w+){0,2}\s+$", before):
            return False
    if domain == "backend" and term == "server":
        if (re.search(r"\b(?:static|local|dev|development)\s+$|http\.$", before)
                or re.search(r"\b(?:serve|serving)\s+static files\b", line, re.I)):
            return False
    if domain == "backend" and term in ("endpoint", "endpoints"):
        return bool(re.search(r"\b(?:api|rest|graphql|grpc|https?|service|routes?|url|requests?|"
                              r"webhooks?|get|post|put|patch|delete)\b|/\w+", clause, re.I))
    return True


def _scan_lines(lines: Iterable[Tuple[int, str]], rel: str, feature: Optional[str],
                domains: Iterable[str], out: List[Dict[str, Any]]) -> None:
    domains = list(domains)
    excluded_heading: Optional[int] = None
    for lineno, line in lines:
        heading = re.match(r"^\s*(#{1,6})\s+(.+?)\s*$", line)
        if heading:
            level = len(heading.group(1))
            if excluded_heading is not None and level <= excluded_heading:
                excluded_heading = None
            if _EXCLUDED_HEADING.search(heading.group(2)):
                excluded_heading = level
            continue
        if excluded_heading is not None:
            continue
        if _skip_line(line):
            continue
        alternative_line = bool(_ALTERNATIVE_LINE.search(line))
        for d in domains:
            for m in DOMAIN_RES[d].finditer(line):
                if alternative_line and not _SELECTED_CLAUSE.search(_evidence_clause(line, m.start(), m.end())[0]):
                    continue
                if not _affirmative_evidence(line, m.start(), m.end()) or not _domain_match_is_specific(d, line, m):
                    continue
                out.append({
                    "domain": d, "file": rel, "line": lineno, "feature": feature,
                    "match": m.group(0), "snippet": re.sub(r"\s+", " ", line.strip())[:140],
                })
                break


def collect_evidence(repo_root: Path, feature_dir: Path) -> List[Dict[str, Any]]:
    """Domain evidence for one feature (never from spec.md, which is tech-agnostic)."""
    ev: List[Dict[str, Any]] = []
    feature = feature_dir.name
    all_domains = list(DOMAIN_KEYWORDS)

    def rel(p: Path) -> str:
        return _rel(p, repo_root) or p.as_posix()

    plan = feature_dir / "plan.md"
    plan_text = _strip_html_comments(_read_text(plan))
    if plan_text:
        _scan_lines(_section_lines(plan_text, ["summary", "technical context", "project structure"]),
                    rel(plan), feature, all_domains, ev)
    for name in ("research.md", "quickstart.md"):
        p = feature_dir / name
        txt = _strip_html_comments(_read_text(p))
        if txt:
            _scan_lines(enumerate(txt.splitlines(), start=1), rel(p), feature, all_domains, ev)
    dm = feature_dir / "data-model.md"
    if dm.is_file():
        txt = _strip_html_comments(_read_text(dm))
        _scan_lines(enumerate(txt.splitlines(), start=1), rel(dm), feature, ["data", "security"], ev)
    contracts = feature_dir / "contracts"
    if contracts.is_dir():
        for cf in sorted(contracts.rglob("*")):
            if not cf.is_file():
                continue
            if cf.suffix.lower() in (".md", ".yaml", ".yml", ".json", ".graphql", ".gql", ".proto", ".txt"):
                lines = list(enumerate(_strip_html_comments(_read_text(cf)).splitlines(), start=1))[:400]
                scan_lines = ([(n, re.sub(r"^(\s*)//\s*", r"\1# ", line)) for n, line in lines]
                              if cf.suffix.lower() == ".proto" else lines)
                _scan_lines(scan_lines, rel(cf), feature, ["backend", "security", "ai"], ev)
                declaration = None
                if cf.suffix.lower() in (".graphql", ".gql"):
                    declaration = re.compile(r"^\s*((?:extend\s+)?type\s+(?:Query|Mutation|Subscription))\b", re.I)
                elif cf.suffix.lower() == ".proto":
                    declaration = re.compile(r"^\s*(service\s+[A-Za-z_]\w*)\s*\{", re.I)
                if declaration:
                    excluded = False
                    for lineno, line in lines:
                        comment = re.match(r"^\s*(?:#+|//|/\*+)\s*(.*?)\s*(?:\*/)?\s*$", line)
                        if comment:
                            if _EXCLUDED_HEADING.search(comment.group(1)):
                                excluded = True
                            elif re.match(r"^(?:decision|selected|approved|in[- ]scope)\b", comment.group(1), re.I):
                                excluded = False
                            continue
                        if excluded:
                            continue
                        match = declaration.search(line)
                        if match and _affirmative_evidence(line, match.start(1), match.end(1)):
                            ev.append({"domain": "backend", "file": rel(cf), "line": lineno, "feature": feature,
                                       "match": match.group(1), "snippet": line.strip()[:140]})
                            break
    tasks_path = feature_dir / "tasks.md"
    if tasks_path.is_file():
        for t in parse_tasks(_read_text(tasks_path)):
            seen = set()
            for p in t["paths"]:
                d = domain_for_path(p)
                occurrence = re.search(re.escape(p), t["title"])
                if occurrence and not _affirmative_evidence(t["title"], occurrence.start(), occurrence.end()):
                    continue
                if (d == "data" and re.search(r"(^|/)(models|entities|repositories)/", p, re.I)
                        and not re.search(r"(^|/)(migrations?|db|database|schema|schemas|alembic|prisma|"
                                          r"seeds?|sql)/|\.(?:sql|prisma)$", p, re.I)):
                    continue
                if d and d not in seen:
                    seen.add(d)
                    ev.append({"domain": d, "file": rel(tasks_path), "line": t["line"], "feature": feature,
                               "match": p, "snippet": f"{t['id']} {t['title']}"[:140]})
            test_match = next((m for m in TEST_TASK_RE.finditer(t["title"])
                               if _affirmative_evidence(t["title"], m.start(), m.end())), None)
            if "tester" not in seen and test_match:
                ev.append({"domain": "tester", "file": rel(tasks_path), "line": t["line"], "feature": feature,
                           "match": "test task", "snippet": f"{t['id']} {t['title']}"[:140]})
    return ev


def collect_constitution_evidence(repo_root: Path) -> List[Dict[str, Any]]:
    path = repo_root / ".specify" / "memory" / "constitution.md"
    txt = _strip_html_comments(_read_text(path))
    if not txt:
        return []
    ev: List[Dict[str, Any]] = []
    _scan_lines(enumerate(txt.splitlines(), start=1), _rel(path, repo_root) or str(path), None,
                ["security", "tester", "designer", "devops", "ai", "docs"], ev)
    return ev


def _evidence_strings(items: List[Dict[str, Any]], limit: int = 8) -> List[str]:
    out, seen = [], set()
    for e in items:
        s = f"{e['file']}:{e['line']}: {e['snippet']} [matched: {e['match']}]"
        if s not in seen:
            seen.add(s)
            out.append(s)
        if len(out) >= limit:
            break
    return out


def infer_team(ctx: "Context") -> Dict[str, Any]:
    """Union of domain evidence across ALL features (+ constitution) -> team proposal."""
    evidence: List[Dict[str, Any]] = []
    features = ctx.features or ([ctx.feature_dir] if ctx.feature_dir else [])
    for f in features:
        evidence.extend(collect_evidence(ctx.repo_root, f))
    evidence.extend(collect_constitution_evidence(ctx.repo_root))

    by_domain: Dict[str, List[Dict[str, Any]]] = {}
    for e in evidence:
        by_domain.setdefault(e["domain"], []).append(e)
    roles = ctx.roles()
    # Constitution evidence supports a domain but never creates one on its own.
    detected = [d for d in DOMAIN_ORDER if d != "lead" and d in roles
                and len(by_domain.get(d, [])) >= DOMAIN_THRESHOLD.get(d, 1)
                and any(e["feature"] for e in by_domain.get(d, []))]
    roster = ctx.roster()
    taken = {m["name"].lower() for m in ctx.members()} | BUILTIN_AGENT_IDS

    agents: List[Dict[str, Any]] = []
    add: List[Dict[str, Any]] = []
    keep: List[Dict[str, Any]] = []
    used_existing: set = set()
    for role in ["lead"] + detected:
        items = by_domain.get(role, [])
        existing = roster.agent_for_role(role)
        if existing is None and role in ("frontend", "backend"):
            existing = roster.agent_for_role("fullstack")
        if existing:
            name = existing
        else:
            name, n = role, 2
            while name.lower() in taken:
                name = f"{role}-{n}"
                n += 1
            taken.add(name.lower())
        agent = {
            "name": name,
            "role": role,
            "domains": [role] if role != "lead" else ["architecture", "triage"],
            "features": sorted({e["feature"] for e in items if e["feature"]}),
            "evidence": (_evidence_strings(items) if role != "lead"
                         else ["always included: architecture, triage and review gates"]),
            "evidence_count": len(items),
        }
        agents.append(agent)
        if existing:
            if existing not in used_existing:
                keep.append({"name": existing, "role": roster.role_of(existing) or role, "reason": f"covers {role}"})
                used_existing.add(existing)
        else:
            add.append({"name": name, "role": role, "domains": agent["domains"]})

    retire: List[Dict[str, Any]] = []
    inferable = set(DOMAIN_KEYWORDS) | {"fullstack"}
    for m in roster.specialists:
        if m["name"] in used_existing or m["name"].lower() in BUILTIN_AGENT_IDS:
            continue
        rid = m.get("role_id")
        if rid == "lead":
            keep.append({"name": m["name"], "role": rid, "reason": "lead is always kept"})
        elif rid == "fullstack" and (by_domain.get("frontend") or by_domain.get("backend")):
            keep.append({"name": m["name"], "role": rid, "reason": "frontend/backend evidence"})
        elif rid in inferable and rid not in detected:
            retire.append({"name": m["name"], "role": rid,
                           "reason": f"no {rid} evidence in any of {len(features)} feature(s)"})
        else:
            keep.append({"name": m["name"], "role": rid or m.get("role"),
                         "reason": "role not inferable from artifacts" if rid not in inferable else "has evidence"})

    return {
        "features_scanned": [ctx.rel(f) for f in features],
        "domains": {d: len(v) for d, v in sorted(by_domain.items())},
        "proposal": {"agents": agents, "add": add, "keep": keep, "retire_candidates": retire},
    }


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------

ROLE_FALLBACK: Dict[str, List[str]] = {
    "frontend": ["fullstack", "designer"],
    "backend": ["fullstack"],
    "data": ["backend", "fullstack"],
    "tester": ["reviewer"],
    "security": ["backend", "reviewer"],
    "devops": ["backend", "fullstack"],
    "ai": ["backend", "fullstack"],
    "docs": [],
    "designer": ["frontend", "fullstack"],
    "fullstack": ["backend", "frontend"],
    "reviewer": ["tester"],
}
KEYWORD_PRIORITY = ["tester", "security", "data", "ai", "devops", "docs", "designer", "frontend", "backend"]
RISKY_RE = re.compile(r"\b(architect\w*|security|auth\w*|encrypt\w*|oauth|jwt|secrets?|permissions?|"
                      r"performance|benchmark\w*|refactor\w*|cross-cutting|concurren\w*|payments?)\b", re.I)
SMALL_RE = re.compile(r"\b(tests?|docs?|documentation|readme|boilerplate|scaffold\w*|lint\w*|format\w*|"
                      r"config\w*|rename|typo|fixtures?|seed|changelog|quickstart)\b", re.I)


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    pat = re.sub(r"^\./", "", pattern.strip())
    if pat.endswith("/"):
        pat += "**"
    i, out = 0, []
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def resolve_target(target: str, roster: Roster) -> Tuple[Optional[str], Optional[str]]:
    """Resolve a role id or agent name to a roster agent. Returns (agent, role used)."""
    if not target:
        return None, None
    direct = roster.find(target)
    if direct:
        return direct, roster.role_of(direct) or target
    agent = roster.agent_for_role(target)
    if agent:
        return agent, target
    for alt in ROLE_FALLBACK.get(target, []):
        agent = roster.agent_for_role(alt)
        if agent:
            return agent, alt
    return None, None


def keyword_domain(text: str) -> Optional[str]:
    scores: Dict[str, int] = {}
    for d in KEYWORD_PRIORITY:
        hits = len(DOMAIN_RES[d].findall(text))
        if d == "tester" and TEST_TASK_RE.search(text):
            hits += 1
        if hits:
            scores[d] = hits
    if not scores:
        return None
    best = max(scores.values())
    return next(d for d in KEYWORD_PRIORITY if scores.get(d) == best)


def copilot_fit(task: Dict[str, Any], role: Optional[str]) -> bool:
    """🟢 heuristic: small, well-scoped work; never security/architecture/AI."""
    text = task["title"]
    if RISKY_RE.search(text) or role in ("security", "lead", "ai"):
        return False
    if role in ("tester", "docs") or SMALL_RE.search(text):
        return True
    return len(task["paths"]) == 1 and task["parallel"] and len(text) <= 160


def route_tasks(tasks: List[Dict[str, Any]], roster: Roster, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Ownership globs > path heuristics > keywords > routing.unrouted > lead."""
    routing = cfg.get("routing", {})
    strategy = routing.get("strategy", "path-first")
    ownership = [(str(p), glob_to_regex(str(p)), str(t)) for p, t in (routing.get("ownership") or {}).items()]
    unrouted = str(routing.get("unrouted") or "lead")
    rr_pool = [n for n in roster.names if roster.role_of(n) != "lead"] or roster.names
    rr_index = 0
    result = []

    for task in tasks:
        agent = role = reason = None
        confidence = 0.0
        is_unrouted = False
        for pattern, rx, target in ownership:
            if any(rx.match(re.sub(r"^\./", "", p)) for p in task["paths"]):
                agent, role = resolve_target(target, roster)
                if agent:
                    reason, confidence = f"ownership: {pattern} -> {target}", 1.0
                    if roster.find(target) is None and role != target:
                        reason += f" (fallback to {role})"
                    break

        def by_path():
            for p in task["paths"]:
                d = domain_for_path(p)
                if d:
                    a, r = resolve_target(d, roster)
                    if a:
                        return a, r, f"path: {p} -> {d}" + (f" (fallback to {r})" if r != d else ""), \
                            0.9 if r == d else 0.7
            return None

        def by_keyword():
            text = task["title"]
            for reference in task.get("reference_paths", []):
                text = text.replace(reference, "")
            d = keyword_domain(text)
            if d:
                a, r = resolve_target(d, roster)
                if a:
                    return a, r, f"keyword: {d}" + (f" (fallback to {r})" if r != d else ""), \
                        0.6 if r == d else 0.5
            return None

        if agent is None:
            if strategy == "round-robin" and rr_pool:
                agent = rr_pool[rr_index % len(rr_pool)]
                rr_index += 1
                role, reason, confidence = roster.role_of(agent), "round-robin", 0.4
            else:
                for fn in ([by_keyword, by_path] if strategy == "keyword" else [by_path, by_keyword]):
                    hit = fn()
                    if hit:
                        agent, role, reason, confidence = hit
                        break
        if agent is None:
            is_unrouted = True
            a, r = resolve_target(unrouted, roster)
            if a is None:
                a, r = resolve_target("lead", roster)
            if a is None and roster.names:
                a = roster.names[0]
                r = roster.role_of(a)
            agent, role = a or unrouted, r
            reason = f"unrouted -> {agent}"
            confidence = 0.2
        candidates = []
        for path in task["paths"]:
            owner = None
            for _, rx, target in ownership:
                if rx.match(re.sub(r"^\./", "", path)):
                    owner, _ = resolve_target(target, roster)
                    if owner:
                        break
            if owner is None:
                domain = domain_for_path(path)
                if domain:
                    owner, _ = resolve_target(domain, roster)
            if owner:
                candidates.append((path, owner))
        if len({owner for _, owner in candidates}) > 1:
            reason += "; ambiguous targets: " + ", ".join(f"{p} -> {a}" for p, a in candidates)
            confidence = min(confidence, 0.65)
        entry = {k: task[k] for k in ("id", "title", "done", "parallel", "story", "phase", "paths", "line")}
        entry["reference_paths"] = task.get("reference_paths", [])
        entry.update({
            "agent": agent,
            "role": role,
            "reason": reason,
            "confidence": round(confidence, 2),
            "unrouted": is_unrouted,
            "copilot_fit": copilot_fit(task, role),
        })
        result.append(entry)
    return result


def routing_summary(routed: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_agent: Dict[str, Dict[str, int]] = {}
    for t in routed:
        a = by_agent.setdefault(t["agent"], {"total": 0, "done": 0})
        a["total"] += 1
        a["done"] += 1 if t["done"] else 0
    return {
        "total": len(routed),
        "done": sum(1 for t in routed if t["done"]),
        "unrouted": sum(1 for t in routed if t.get("unrouted")),
        "copilot_fit": sum(1 for t in routed if t["copilot_fit"]),
        "by_agent": dict(sorted(by_agent.items())),
    }


# --------------------------------------------------------------------------
# routing.md marker block
# --------------------------------------------------------------------------

ROLE_WORK_TYPES: Dict[str, Tuple[str, str]] = {
    "lead": ("Architecture & triage", "plan review, cross-cutting decisions, unrouted Spec Kit tasks"),
    "frontend": ("Frontend & UI", "frontend/**, components, pages, styling"),
    "backend": ("APIs & services", "backend/**, api/**, services, endpoints"),
    "fullstack": ("Full-stack features", "end-to-end feature slices"),
    "data": ("Data & persistence", "migrations/**, models, schema, queries"),
    "ai": ("AI & LLM features", "prompts, embeddings, model integration"),
    "security": ("Security & auth", "authentication, secrets, threat models"),
    "devops": ("Infrastructure & CI/CD", "infra/**, .github/workflows/**, Dockerfile, deploy"),
    "tester": ("Tests & quality", "tests/**, contract tests, integration tests, e2e"),
    "designer": ("UX & design", "design system, accessibility, wireframes"),
    "docs": ("Documentation", "docs/**, README, quickstart"),
    "reviewer": ("Code review", "PR review, quality gates"),
}


def build_routing_rows(roster: Roster, ownership: Dict[str, Any]) -> List[str]:
    rows = []
    seen = set()
    for m in roster.specialists:
        rid = m.get("role_id")
        if rid not in ROLE_WORK_TYPES or rid in seen:
            continue
        seen.add(rid)
        work, examples = ROLE_WORK_TYPES[rid]
        owned = [str(p) for p, t in (ownership or {}).items() if str(t).lower() in (rid, m["name"].lower())]
        if owned:
            examples = ", ".join(owned + [examples])
        rows.append(f"| {work} (Spec Kit) | {m['name']} | {examples.replace('|', '/')} |")
    return rows


def upsert_routing_block(text: str, rows: List[str]) -> Tuple[str, bool, Optional[str]]:
    """Insert/replace marker rows inside the ``## Routing Table`` table.

    The markers are table rows themselves (a bare HTML comment line would end
    the markdown table and hide the managed rows from Squad's parser). Rows
    outside the markers are never touched. Returns (new_text, changed, error).
    """
    lines = text.splitlines()
    newline = "\r\n" if "\r\n" in text else "\n"
    block = [f"| {ROUTING_START} | | |"] + rows + [f"| {ROUTING_END} | | |"]

    head = next((i for i, l in enumerate(lines) if re.match(r"^##\s+routing\s+table\s*$", l.strip(), re.I)), None)
    if head is None:
        return text, False, "routing.md has no '## Routing Table' section; routing rows not written"
    sec_end = next((i for i in range(head + 1, len(lines)) if re.match(r"^#{1,2}\s", lines[i])), len(lines))
    s_idx = next((i for i in range(head, sec_end) if ROUTING_START in lines[i]), None)
    e_idx = next((i for i in range(head, sec_end) if ROUTING_END in lines[i]), None)
    if s_idx is not None and e_idx is not None and e_idx >= s_idx:
        new_lines = lines[:s_idx] + block + lines[e_idx + 1:]
    else:
        if s_idx is not None or e_idx is not None:
            drop = {x for x in (s_idx, e_idx) if x is not None}
            lines = [l for i, l in enumerate(lines) if i not in drop]
            sec_end -= len(drop)
        tbl = None
        for i in range(head + 1, max(head + 1, sec_end - 1)):
            if lines[i].strip().startswith("|") and re.match(r"^\|?\s*:?-{3,}", lines[i + 1].strip()):
                tbl = i
                break
        if tbl is None:
            new_lines = (lines[:head + 1] + ["", "| Work Type | Route To | Examples |",
                                              "|-----------|----------|----------|"] + block + lines[head + 1:])
        else:
            j = tbl + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            new_lines = lines[:j] + block + lines[j:]
    result = newline.join(new_lines)
    if text.endswith(("\n", "\r\n")) or not text:
        result += newline
    return result, result != text, None


# --------------------------------------------------------------------------
# Decisions
# --------------------------------------------------------------------------


def _clean_md(s: str) -> str:
    s = re.sub(r"\*\*|__|`", "", s)
    return re.sub(r"\s+", " ", s).strip()


def extract_constitution(repo_root: Path) -> List[Dict[str, Any]]:
    """``### Principle`` entries under the constitution's ``## ...Principles`` section."""
    path = repo_root / ".specify" / "memory" / "constitution.md"
    text = _strip_html_comments(_read_text(path))
    if not text:
        return []
    rel = _rel(path, repo_root)
    entries: List[Dict[str, Any]] = []
    in_principles = False
    cur: Optional[Dict[str, Any]] = None

    def flush():
        if cur and cur["body"]:
            body = " ".join(cur["body"])
            why = ""
            m = re.search(r"\b(?:Rationale|Why)\s*:\s*(.+)$", body, re.I)
            if m:
                why = m.group(1).strip()
                body = body[:m.start()].strip()
            entries.append({
                "title": cur["title"],
                "what": body,
                "why": why or "Constitution principle (non-negotiable project law).",
                "source": f"{rel}:{cur['line']}",
                "kind": "constitution",
            })

    for idx, line in enumerate(text.splitlines(), start=1):
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            flush()
            cur = None
            in_principles = "principle" in h2.group(1).lower()
            continue
        if not in_principles:
            continue
        h3 = re.match(r"^###\s+(.+?)\s*$", line)
        if h3:
            flush()
            title = _clean_md(h3.group(1))
            cur = None if re.search(r"\[[A-Z0-9_]+\]", title) else {"title": title, "line": idx, "body": []}
            continue
        if cur is not None and line.strip() and not re.search(r"\[[A-Z0-9_]+\]", line):
            cur["body"].append(_clean_md(line.strip().lstrip("-* ")))
    flush()
    return entries


def constitution_diagnostic(repo_root: Path, entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    path = repo_root / ".specify/memory/constitution.md"
    text = _strip_html_comments(_read_text(path))
    ratified = re.search(r"\*\*Ratified\*\*\s*:\s*(\d{4}-\d{2}-\d{2})\b", text)
    has_placeholders = bool(re.search(r"\[[A-Z0-9_]+\]", text))
    status = "ratified"
    if not text.strip():
        status = "missing"
    elif has_placeholders or not entries:
        status = "template"
    elif not ratified:
        status = "unratified"
    affected = sorted(
        _rel(feature_dir / name, repo_root)
        for feature_dir in list_features(repo_root)
        for name in ("plan.md", "tasks.md")
        if (feature_dir / name).is_file()
    )
    return {
        "path": _rel(path, repo_root),
        "status": status,
        "has_placeholders": has_placeholders,
        "affected_artifacts": affected,
        "review_required": bool(affected),
        "follow_up": ("Run /speckit-analyze where spec/plan/tasks exist; otherwise explicitly reconcile "
                      "planning with the constitution. Obtain approval for any plan/task changes; "
                      "sync does not perform or approve this review.") if affected else None,
    }


_RESEARCH_KEY_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*\*|__)?(Decision|Rationale|Alternatives(?: considered)?)(?:\*\*|__)?\s*:\s*"
    r"(?:\*\*|__)?\s*(.*)$", re.I)


def extract_research(repo_root: Path, feature_dir: Path) -> List[Dict[str, Any]]:
    """Decision/Rationale blocks from research.md, titled by their heading."""
    path = feature_dir / "research.md"
    text = _strip_html_comments(_read_text(path))
    if not text:
        return []
    rel = _rel(path, repo_root)
    entries: List[Dict[str, Any]] = []
    heading = None
    cur: Optional[Dict[str, Any]] = None
    field = None

    def flush():
        if cur and cur.get("what"):
            entries.append({
                "title": cur["title"],
                "what": _clean_md(cur["what"]),
                "why": _clean_md(cur.get("why", "")),
                "source": f"{rel}:{cur['line']}",
                "kind": "research",
                "feature": feature_dir.name,
            })

    for idx, line in enumerate(text.splitlines(), start=1):
        h = re.match(r"^#{2,4}\s+(.+?)\s*$", line)
        if h:
            flush()
            cur, field = None, None
            heading = _clean_md(re.sub(r"^\d+[.)]\s*", "", h.group(1)))
            continue
        m = _RESEARCH_KEY_RE.match(line)
        if m:
            key, value = m.group(1).lower(), m.group(2).strip()
            if key == "decision":
                flush()
                cur = {"title": heading or _clean_md(value)[:80], "line": idx, "what": value}
                field = "what"
            elif cur is not None and key == "rationale":
                cur["why"] = value
                field = "why"
            else:
                field = None
            continue
        if not line.strip():
            field = None
        elif cur is not None and field and not re.match(r"^\s*[-*]\s+\S", line):
            cur[field] = (cur.get(field, "") + " " + line.strip()).strip()
    flush()
    return entries


def render_inbox_entry(entry: Dict[str, Any], date: Optional[str] = None) -> str:
    date = date or _dt.date.today().isoformat()
    return (
        f"### {date}: {entry['title']}\n"
        f"**By:** speckit-squad bridge (Spec Kit {entry['kind']})\n"
        f"**What:** {entry['what']}\n"
        f"**Why:** {entry['why'] or 'See source.'}\n"
        f"**Source:** `{entry['source']}`\n"
        f"**Revision:** `{_decision_revision(entry)}`\n"
        + (f"**Supersedes:** `{entry['supersedes']}`\n" if entry.get("supersedes") else "")
    )


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------


def cmd_context(ctx: Context, args) -> Dict[str, Any]:
    cli_version = ctx.cli.version(ctx.repo_root)
    if not ctx.cli.available:
        ctx.warnings.append("squad CLI not found (set SQUAD_CLI, install @bradygaster/squad-cli, or SQUAD_ALLOW_NPX=1)")
    elif cli_version and _version_tuple(cli_version) < _version_tuple(MIN_SQUAD_VERSION):
        ctx.warnings.append(f"squad CLI {cli_version} is older than required {MIN_SQUAD_VERSION}")
    health = None
    if ctx.squad_initialized and ctx.cli.available and not getattr(args, "no_health", False):
        health = run_health(ctx.cli, ctx.repo_root)
    if not ctx.speckit["initialized"]:
        ctx.warnings.append("no .specify/ directory; is this a Spec Kit project?")
    features = [{
        "name": f.name,
        "path": ctx.rel(f),
        "has_spec": (f / "spec.md").is_file(),
        "has_plan": (f / "plan.md").is_file(),
        "has_tasks": (f / "tasks.md").is_file(),
        "has_routing": (f / ROUTING_FILE).is_file(),
    } for f in ctx.features]
    members = [{"name": m["name"], "role": m["role"], "role_id": m.get("role_id"),
                "status": m["status"], "kind": m["kind"]} for m in ctx.members()]
    return {
        "repo_root": str(ctx.repo_root),
        "extension_dir": str(ctx.extension_dir),
        "feature_dir": ctx.rel(ctx.feature_dir),
        "feature_source": ctx.feature_source,
        "features": features,
        "speckit": ctx.speckit,
        "squad": {
            "cli": ctx.cli.display(),
            "cli_source": ctx.cli.source,
            "cli_version": cli_version,
            "initialized": ctx.squad_initialized,
            "squad_dir": ctx.rel(ctx.squad_dir),
            "state_backend": ctx.state_backend,
            "sdk_mode": ctx.sdk_mode,
            "client": ctx.client,
            "members": members,
            "health": health,
        },
        "config": ctx.config,
    }


def cmd_infer_team(ctx: Context, args) -> Dict[str, Any]:
    result = {"schema": PROPOSAL_SCHEMA, "generated_at": _now_iso()}
    result.update(infer_team(ctx))
    if getattr(args, "out", None):
        out = ctx.path_arg(args.out)
        _write_text_if_changed(out, json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        result["out"] = ctx.rel(out)
    return result


def _load_plan(ctx: Context, path: str) -> Dict[str, Any]:
    data = _read_json(ctx.path_arg(path))
    if not isinstance(data, dict):
        raise BridgeError(f"cannot read team plan: {path}",
                          "Generate one with: squad_bridge.py infer-team --out <file>")
    proposal = data.get("proposal", data)
    if not isinstance(proposal, dict) or not isinstance(proposal.get("add", []), list):
        raise BridgeError(f"invalid team plan: {path}", "Expected infer-team output with a 'proposal' object.")
    return proposal


MODEL_KEY_MAP = {
    "default_model": "defaultModel", "defaultModel": "defaultModel",
    "model_profile": "modelProfile", "modelProfile": "modelProfile",
    "agent_overrides": "agentModelOverrides", "agentModelOverrides": "agentModelOverrides",
    "reasoning_effort": "defaultReasoningEffort", "defaultReasoningEffort": "defaultReasoningEffort",
    "agent_reasoning_overrides": "agentReasoningEffortOverrides",
    "agentReasoningEffortOverrides": "agentReasoningEffortOverrides",
}


def merge_models(config_json: Dict[str, Any], models: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Merge config ``models`` into .squad/config.json keys; only keys that are set."""
    updated = dict(config_json)
    keys = []
    for k, v in (models or {}).items():
        target = MODEL_KEY_MAP.get(k)
        if target is None or v in (None, "", {}, []):
            continue
        if isinstance(v, dict):
            merged = dict(updated[target]) if isinstance(updated.get(target), dict) else {}
            merged.update(v)
            v = merged
        if updated.get(target) != v:
            updated[target] = v
            keys.append(target)
    return updated, keys


def sdk_guidance(agents: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "message": "SDK mode (squad.config.ts): add these agents with defineAgent(), then run `squad build`.",
        "define_agent": [f"defineAgent({{ name: '{a['name']}', role: '{a['role']}' }})" for a in agents],
        "next": ["squad build --check", "squad build", "squad health --json"],
    }


def _run_action(ctx: Context, actions: List[Dict[str, Any]], action: str, cmd: List[str], apply: bool,
                timeout: int = 300) -> bool:
    act = {"action": action, "cmd": "squad " + " ".join(cmd), "status": "planned"}
    ok = True
    if apply:
        proc = ctx.cli.run(cmd, ctx.repo_root, timeout=timeout)
        ok = proc.returncode == 0
        act["status"] = "ok" if ok else "failed"
        if not ok:
            act["detail"] = (proc.stdout + proc.stderr).strip()[-800:]
    actions.append(act)
    return ok


def cmd_apply_team(ctx: Context, args) -> Tuple[Dict[str, Any], int]:
    proposal = _load_plan(ctx, args.plan)
    apply = bool(args.yes)
    actions: List[Dict[str, Any]] = []
    result: Dict[str, Any] = {"dry_run": not apply, "sdk_mode": ctx.sdk_mode, "client": ctx.client,
                              "state_backend": ctx.state_backend}
    if apply:
        if not ctx.cli.available:
            raise BridgeError("squad CLI not found",
                              "Install @bradygaster/squad-cli >= 2.0.0, set SQUAD_CLI, or SQUAD_ALLOW_NPX=1.")
        v = ctx.cli.version(ctx.repo_root)
        if v and _version_tuple(v) < _version_tuple(MIN_SQUAD_VERSION):
            raise BridgeError(f"squad CLI {v} is too old", f"Upgrade to >= {MIN_SQUAD_VERSION}.")
    roles = ctx.roles()
    to_add = []
    for a in proposal.get("add", []):
        if isinstance(a, str):
            a = {"name": a, "role": a}
        name, role = str(a.get("name", "")).strip(), str(a.get("role", "")).strip()
        if not re.match(r"^[a-z0-9][a-z0-9-]*$", name):
            ctx.warnings.append(f"skipping invalid agent name {name!r}")
        elif role not in roles:
            ctx.warnings.append(f"skipping {name}: role {role!r} is not listed by `squad roles`")
        else:
            to_add.append({"name": name, "role": role})

    if ctx.sdk_mode:
        result["sdk_guidance"] = sdk_guidance(to_add)
        if apply:
            # squad.config.ts is the source of truth: never hire; sync markdown via `squad build` when stale.
            build = {"check": "ok", "build": None}
            if not _run_action(ctx, actions, "build-check", ["build", "--check"], True):
                build["check"] = "failed"
                build["build"] = "ok" if _run_action(ctx, actions, "build", ["build"], True) else "failed"
            result["build"] = build
    else:
        if not ctx.squad_initialized:
            init_args = ["init"]
            if not ctx.config.get("init_workflows", True):
                init_args.append("--no-workflows")
            init_args += ["--client", ctx.client]
            if not _run_action(ctx, actions, "init", init_args, apply, timeout=600):
                raise BridgeError("squad init failed", actions[-1].get("detail", ""))
        roster = ctx.roster(refresh=True)
        hired, skipped = [], []
        for a in to_add:
            existing = roster.find(a["name"]) or roster.agent_for_role(a["role"])
            if existing or a["name"] in BUILTIN_AGENT_IDS:
                skipped.append({"name": a["name"], "role": a["role"],
                                "reason": f"already on roster as {existing or a['name']}"})
                continue
            if _run_action(ctx, actions, "hire", ["hire", "--name", a["name"], "--role", a["role"]], apply):
                hired.append(a)
        result["hired"] = hired
        result["skipped"] = skipped

        # Routing table rows, for registered agents only.
        roster = ctx.roster(refresh=True)
        routing_path = ctx.squad_dir / "routing.md"
        routing_info: Dict[str, Any] = {"file": ctx.rel(routing_path), "changed": False, "rows": []}
        if apply:
            members = [m for m in roster.members if m.get("registered") or m.get("kind") != "specialist"]
        else:
            members = list(roster.members) + [
                {"name": a["name"], "role": BUILTIN_ROLES.get(a["role"], a["role"]), "role_id": a["role"],
                 "status": "active", "kind": "specialist", "registered": True} for a in hired]
        rows = build_routing_rows(Roster(members), ctx.config["routing"].get("ownership") or {})
        routing_info["rows"] = rows
        if routing_path.is_file():
            # newline="" so a CRLF routing.md stays CRLF.
            new_text, changed, err = upsert_routing_block(_read_text(routing_path, newline=""), rows)
            if err:
                ctx.warnings.append(err)
            elif changed:
                routing_info["changed"] = True
                if apply:
                    _write_text_if_changed(routing_path, new_text)
        elif apply:
            ctx.warnings.append(f"{ctx.rel(routing_path)} not found; routing rows not written")
        result["routing"] = routing_info

        # speckit-workflow skill.
        src = ctx.extension_dir / "templates" / "skills" / "speckit-workflow" / "SKILL.md"
        dst = ctx.squad_dir / "skills" / "speckit-workflow" / "SKILL.md"
        skill = {"path": ctx.rel(dst), "installed": False, "changed": False}
        if src.is_file():
            content = _read_text(src)
            skill["changed"] = _read_text(dst) != content
            if apply:
                _write_text_if_changed(dst, content)
                skill["installed"] = True
        else:
            ctx.warnings.append(f"skill template missing: {src}")
        result["skill"] = skill

        extras_done = []
        for extra in ctx.config.get("roster_extras") or []:
            extra = str(extra).strip()
            if extra not in ("rai", "fact-checker", "all"):
                ctx.warnings.append(f"roster_extras: unsupported entry {extra!r} (rai | fact-checker | all)")
                continue
            _run_action(ctx, actions, "roster-add", ["roster", "add", extra], apply)
            extras_done.append(extra)
        result["roster_extras"] = extras_done

        cfg_path = ctx.repo_root / ".squad" / "config.json"
        current = _read_json(cfg_path)
        current = current if isinstance(current, dict) else {}
        updated, keys = merge_models(current, ctx.config.get("models") or {})
        if keys and apply:
            _write_text_if_changed(cfg_path, json.dumps(updated, indent=2) + "\n")
        result["models"] = {"file": ctx.rel(cfg_path), "changed_keys": keys}

    # Retire: only when explicitly named. squad 2.0.0 exposes no retire command.
    retire_out = []
    roster = ctx.roster(refresh=True)
    for name in args.retire or []:
        agent = roster.find(name)
        if name.lower() in BUILTIN_AGENT_IDS or (agent and roster.role_of(agent) == "lead"):
            retire_out.append({"name": name, "status": "refused", "reason": "built-in and lead agents are never retired"})
        elif not agent:
            retire_out.append({"name": name, "status": "not-found", "reason": "not an active roster member"})
        else:
            retire_out.append({
                "name": agent,
                "status": "manual",
                "reason": "the squad CLI has no retire command; registry/team.md must not be hand-edited",
                "steps": [
                    f'copilot --agent squad "retire {agent}"  (the coordinator moves .squad/agents/{agent} to '
                    f".squad/agents/_alumni/{agent} and marks it retired in casting/registry.json)",
                    f"remove routing rows that reference {agent} from .squad/routing.md",
                    "squad health --json",
                ],
            })
    result["retire"] = retire_out
    result["actions"] = actions

    code = 0
    if apply:
        health = run_health(ctx.cli, ctx.repo_root)
        result["health"] = health
        if not health_ok(health):
            code = 2
            if ctx.sdk_mode:
                detail = next((a.get("detail", "") for a in reversed(actions)
                               if a["action"] in ("build", "build-check") and a["status"] == "failed"), "")
                result["hint"] = (
                    "SDK mode: squad.config.ts is the source of truth, so no agents were hired. "
                    "Add the agents from sdk_guidance.define_agent to squad.config.ts, make sure "
                    "`squad build --check` passes, run `squad build`, then re-run apply-team.")
                if detail:
                    result["hint"] += (
                        f" Last build error: {detail.splitlines()[-1]} (squad 2.0.0 `init --sdk` generates an "
                        "invalid `const fact-checker` identifier and the config needs @bradygaster/squad-sdk "
                        "installed locally).")
    # In SDK mode a failed `build --check` repaired by a successful `squad build` is not a failure.
    repaired = (result.get("build") or {}).get("build") == "ok"
    failed = [a["cmd"] for a in actions
              if a.get("status") == "failed" and not (a["action"] == "build-check" and repaired)]
    if failed:
        result["failed_actions"] = failed
        if code == 0:
            code = 3
    return result, code


def _routing_fingerprints(ctx: Context, tasks: List[Dict[str, Any]]) -> Dict[str, str]:
    routing = dict(ctx.config.get("routing", {}))
    # Ownership insertion order is precedence, so retain it in the canonical input.
    routing["ownership"] = list((routing.get("ownership") or {}).items())
    inputs = {
        "tasks": [{k: v for k, v in task.items() if k not in ("done", "line")} for task in tasks],
        "routing": routing,
        "roster": [{k: m.get(k) for k in ("name", "role", "role_id", "status", "kind")}
                   for m in ctx.members()],
    }
    return {key: hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            for key, value in inputs.items()}


def _routing_staleness(ctx: Context, data: Dict[str, Any],
                       tasks: List[Dict[str, Any]]) -> List[str]:
    saved = data.get("input_fingerprints")
    if not isinstance(saved, dict):
        return ["legacy routing has no input fingerprints"]
    current = _routing_fingerprints(ctx, tasks)
    reasons = [f"{key} changed since routing" for key, value in current.items() if saved.get(key) != value]
    if any(w.startswith("could not parse ") for w in ctx.warnings):
        reasons.append("routing config could not be parsed")
    if "roster changed since routing" in reasons:
        reasons.append(f"current roster: {sorted(ctx.roster().names)}")
    return reasons


def _route_feature(ctx: Context, feature_dir: Path, tasks_text: str) -> Dict[str, Any]:
    tasks = parse_tasks(tasks_text)
    roster = ctx.roster()
    if not roster.names:
        ctx.warnings.append("no active Squad agents on the roster; tasks fall back to "
                            f"'{ctx.config['routing'].get('unrouted', 'lead')}' (run speckit.squad.init)")
    routed = route_tasks(tasks, roster, ctx.config)
    return {
        "schema": ROUTING_SCHEMA,
        "feature": feature_dir.name,
        "feature_dir": ctx.rel(feature_dir),
        "generated_at": _now_iso(),
        "strategy": ctx.config["routing"].get("strategy"),
        "roster": sorted(roster.names),
        "input_fingerprints": _routing_fingerprints(ctx, tasks),
        "tasks": routed,
        "summary": routing_summary(routed),
    }


def cmd_route(ctx: Context, args) -> Dict[str, Any]:
    feature_dir = require_feature(ctx)
    tasks_path = feature_dir / "tasks.md"
    if not tasks_path.is_file():
        raise BridgeError(f"tasks.md not found in {ctx.rel(feature_dir)}", "Run /speckit.tasks first.")
    if not ctx.squad_initialized:
        raise BridgeError(f"no Squad team: {ctx.rel(ctx.squad_dir / 'team.md')} not found",
                          "Run speckit.squad.init first, then re-run route.")
    # One strict read (newline="" keeps CRLF) feeds both routing and --annotate.
    text = _read_text(tasks_path, required=True, newline="")
    doc = _route_feature(ctx, feature_dir, text)
    out = ctx.path_arg(args.out) if getattr(args, "out", None) else feature_dir / ROUTING_FILE
    previous = _read_json(out)
    if (isinstance(previous, dict) and previous.get("generated_at")
            and {k: v for k, v in previous.items() if k != "generated_at"}
            == {k: v for k, v in doc.items() if k != "generated_at"}):
        doc["generated_at"] = previous["generated_at"]
    _write_text_if_changed(out, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    result = dict(doc)
    result["routing_file"] = ctx.rel(out)
    if getattr(args, "annotate", False):
        new_text, changed = annotate_tasks(text, {t["id"]: t["agent"] for t in doc["tasks"]})
        if new_text != text:
            with open(tasks_path, "w", encoding="utf-8", newline="") as fh:
                fh.write(new_text)
        result["annotated"] = changed
    return result


def _load_routing(ctx: Context, feature_dir: Path) -> Dict[str, Any]:
    path = feature_dir / ROUTING_FILE
    data = _read_json(path)
    if not isinstance(data, dict) or data.get("schema") != ROUTING_SCHEMA:
        raise BridgeError(f"{ctx.rel(path)} not found or invalid", "Run speckit.squad.route first.")
    tasks_path = feature_dir / "tasks.md"
    tasks = parse_tasks(_read_text(tasks_path, required=True))
    stale = _routing_staleness(ctx, data, tasks)
    if stale:
        raise BridgeError("stale squad-routing.json: " + "; ".join(stale),
                          "Run speckit.squad.route (re-run route) before dispatch-plan.")
    progress = {t["id"]: t["done"] for t in tasks}
    for task in data.get("tasks", []):
        task["done"] = progress[task["id"]]
    return data


def cmd_dispatch_plan(ctx: Context, args) -> Dict[str, Any]:
    feature_dir = require_feature(ctx)
    data = _load_routing(ctx, feature_dir)
    roster = ctx.roster()
    want_copilot = bool(ctx.config.get("dispatch", {}).get("copilot"))
    use_copilot = want_copilot and roster.has_copilot
    if want_copilot and not roster.has_copilot:
        ctx.warnings.append("dispatch.copilot is true but @copilot is not on the roster (run: squad copilot)")
    labels = []
    all_labels = {"squad"}
    for t in data.get("tasks", []):
        lab = ["squad", f"squad:{t['agent']}"]
        if use_copilot and t.get("copilot_fit"):
            lab.append("squad:copilot")
        all_labels.update(lab)
        labels.append({
            "task_id": t["id"],
            "title_prefix": f"{t['id']}:",
            "title": f"{t['id']}: {t['title']}",
            "labels": lab,
            "agent": t["agent"],
            "phase": t.get("phase"),
            "story": t.get("story"),
            "done": t.get("done", False),
        })
    return {
        "feature": data.get("feature"),
        "next": [],
        "routing_file": ctx.rel(feature_dir / ROUTING_FILE),
        "copilot": {"requested": want_copilot, "on_roster": roster.has_copilot, "applied": use_copilot},
        "labels": labels,
        "all_labels": sorted(all_labels),
        "issue_title_pattern": r"\bT\d{3,}\b",
    }


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.strip().strip("*_`").strip()).lower()


_DECISION_HEADING_RE = re.compile(r"^#{2,4}\s+(?:\d{4}-\d{2}-\d{2}\s*:\s*)?(.+?)\s*#*\s*$")


def _recorded_decisions(text: str) -> List[Dict[str, Any]]:
    entries = []
    current = None
    active_field = None
    for line in text.splitlines():
        heading = _DECISION_HEADING_RE.match(line)
        if heading:
            current = {"title": heading.group(1), "what": "", "why": "", "source": ""}
            entries.append(current)
            active_field = None
        elif current is not None:
            field = re.match(r"^\*\*(What|Why|Source|Supersedes):\*\*\s*(.*)$", line)
            if field:
                active_field = field.group(1).lower()
                current[active_field] = field.group(2).strip().strip("`")
            elif not line.strip() or line.startswith("**"):
                active_field = None
            elif active_field in ("what", "why"):
                current[active_field] += " " + line.strip()
    return entries


def _decision_identity(entry: Dict[str, Any]) -> Tuple[str, str]:
    return re.sub(r":\d+$", "", entry["source"]), _norm_title(entry["title"])


def _decision_digest(entry: Dict[str, Any]) -> str:
    # Preserve case and punctuation: either may change the meaning of policy.
    content = [_clean_md(entry.get("what", "")), _clean_md(entry.get("why", "") or "See source.")]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()


def _decision_revision(entry: Dict[str, Any]) -> str:
    content = _decision_digest(entry) + entry.get("supersedes", "")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _active_decisions(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    superseded = {e["supersedes"] for e in entries if e.get("supersedes")}
    return [e for e in entries if _decision_revision(e) not in superseded]


def cmd_decisions(ctx: Context, args) -> Dict[str, Any]:
    entries = [dict(e, scope="constitution") for e in extract_constitution(ctx.repo_root)]
    diagnostic = constitution_diagnostic(ctx.repo_root, entries)
    if diagnostic["status"] != "ratified":
        action = "resolve template placeholders and ratify it" if diagnostic["has_placeholders"] else "ratify it"
        ctx.warnings.append(
            f"{diagnostic['path']}: constitution is {diagnostic['status']}; {action} with "
            "/speckit-constitution before syncing principles as approved policy.")
    if diagnostic["has_placeholders"]:
        ctx.warnings.append(f"{diagnostic['path']}: unresolved template placeholders were not imported.")
    if diagnostic["review_required"]:
        ctx.warnings.append(
            "Constitution adoption/amendment requires review of existing artifacts: "
            + ", ".join(diagnostic["affected_artifacts"]) + ". " + diagnostic["follow_up"])
    features = ctx.features if getattr(args, "all_features", False) else ([ctx.feature_dir] if ctx.feature_dir else [])
    for f in features:
        entries.extend(dict(e, scope=f.name) for e in extract_research(ctx.repo_root, f))
    for e in entries:
        e["file"] = f"speckit-{_slug(e['scope'], 40)}-{_slug(e['title'])}.md"
    backend = ctx.state_backend
    result: Dict[str, Any] = {"state_backend": backend, "entries": entries, "written": [], "unchanged": [],
                              "skipped_existing": [], "skipped_unselected": [], "amendments": [],
                              "conflicts": [], "constitution": diagnostic}
    if backend not in LOCAL_BACKENDS:
        result["mcp_guidance"] = (f"State backend is '{backend}': record each entry with the squad_state MCP "
                                  "(squad_decide for decisions, memory.write class POLICY for constitution "
                                  "principles). Search results are candidates: read full bodies and compare "
                                  "source identity, What and Why. Changed content needs explicit approval; "
                                  "if no update tool is available, create an approved superseding entry with "
                                  "prior record reference and source provenance. Do not write .squad/ files directly.")
    if getattr(args, "write_inbox", False):
        if backend not in LOCAL_BACKENDS:
            raise BridgeError(f"--write-inbox is not allowed with state backend '{backend}'",
                              "Use the squad_state MCP tools (squad_decide / memory.write) instead.")
        if not ctx.squad_initialized:
            raise BridgeError(".squad/ is not initialized", "Run speckit.squad.init first.")
        inbox = ctx.squad_dir / "decisions" / "inbox"
        only_raw = [str(t).strip() for t in (getattr(args, "only", None) or [])]
        only = {_norm_title(t) for t in only_raw}
        known = {_norm_title(e["title"]) for e in entries}
        for t in only_raw:
            if _norm_title(t) not in known:
                ctx.warnings.append(f"--only {t!r} matches no decision entry")
        recorded = _recorded_decisions(_read_text(ctx.squad_dir / "decisions.md"))
        if inbox.is_dir():
            for other in sorted(inbox.glob("*.md")):
                recorded.extend(dict(r, pending_path=ctx.rel(other)) for r in _recorded_decisions(_read_text(other)))
        for e in entries:
            path = inbox / e["file"]
            if only and _norm_title(e["title"]) not in only:
                result["skipped_unselected"].append(e["title"])
                continue
            if e["kind"] == "constitution" and diagnostic["status"] != "ratified":
                continue
            same_source = _active_decisions([r for r in recorded if _decision_identity(r) == _decision_identity(e)])
            digest = _decision_digest(e)
            matching = next((r for r in same_source if _decision_digest(r) == digest), None)
            if matching:
                if matching.get("pending_path"):
                    result["unchanged"].append(matching["pending_path"])
                else:
                    result["skipped_existing"].append(e["title"])
                continue
            if same_source:
                previous = same_source[-1]
                result["amendments"].append({
                    "title": e["title"], "source": e["source"],
                    "previous": {"what": previous["what"], "why": previous["why"]},
                    "proposed": {"what": e["what"], "why": e["why"]},
                    "approved": _norm_title(e["title"]) in only,
                })
                if _norm_title(e["title"]) not in only:
                    ctx.warnings.append(f"{e['title']}: amendment requires explicit approval via --only; not written.")
                    continue
                e = dict(e, supersedes=_decision_revision(previous))
                path = inbox / f"{Path(e['file']).stem}-{_decision_revision(e)[:12]}.md"
            elif any(_norm_title(r["title"]) == _norm_title(e["title"]) and not r["source"] for r in recorded):
                result["conflicts"].append(e["title"])
                ctx.warnings.append(f"{e['title']}: existing decision has no source identity; review manually, not overwritten.")
                continue
            content = render_inbox_entry(e)
            if path.exists() and _read_text(path) != content:
                result["conflicts"].append(e["title"])
                ctx.warnings.append(f"{ctx.rel(path)}: occupied by different content; not overwritten.")
                continue
            if _read_text(path) == content:
                result["skipped_existing"].append(e["title"])
                continue
            _write_text_if_changed(path, content)
            result["written"].append(ctx.rel(path))
    return result


_CHECK_KINDS = {"synthetic", "live", "physical"}
_CHECK_RESULTS = {"PASS", "FAIL", "INCONCLUSIVE"}
_UNKNOWN_TEXT = re.compile(
    r"^(?:n/?a|none|unknown|tbd|todo|pending|planned|missing|unavailable|unverified|unconfirmed|"
    r"inconclusive|not (?:applicable|run|executed|checked|observed|verified|measured|"
    r"performed|tested|available|provided))\b", re.I)


def _status_object(value: Any, where: str, keys: Iterable[str]) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    unknown = sorted(set(value) - set(keys))
    if unknown:
        raise ValueError(f"{where} has unknown field(s): {', '.join(unknown)}")
    return value


def _status_list(value: Any, where: str) -> List[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where} must be an array")
    return value


def _status_string(value: Any, where: str, required: bool = True) -> Optional[str]:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{where} must be a string")
    value = value.strip()
    if not value:
        if required:
            raise ValueError(f"{where} must not be empty")
        return None
    return value


def _status_json_object(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def _validate_status_evidence(data: Any, tasks: List[Dict[str, Any]], warnings: List[str]) -> Dict[str, Any]:
    doc = _status_object(data, "status evidence", ("schema", "blockers", "stories"))
    if doc.get("schema") != STATUS_EVIDENCE_SCHEMA:
        raise ValueError(f"schema must be {STATUS_EVIDENCE_SCHEMA!r}")
    task_ids = [t["id"] for t in tasks]
    blockers: Dict[str, Dict[str, str]] = {}
    for task_id, raw in _status_object(doc.get("blockers", {}), "blockers", task_ids).items():
        if task_ids.count(task_id) != 1:
            raise ValueError(f"blocker {task_id} has an ambiguous task ID")
        block = _status_object(raw, f"blockers.{task_id}", ("reason", "evidence"))
        blockers[task_id] = {
            "reason": _status_string(block.get("reason"), f"blockers.{task_id}.reason"),
            "evidence": _status_string(block.get("evidence"), f"blockers.{task_id}.evidence"),
        }
        if (_UNKNOWN_TEXT.fullmatch(blockers[task_id]["reason"])
                or not _known_status_text(blockers[task_id]["evidence"])):
            raise ValueError(f"blockers.{task_id} needs a known reason and evidence")
        if next(t for t in tasks if t["id"] == task_id)["done"]:
            warnings.append(f"{STATUS_EVIDENCE_FILE}: blocker for completed task {task_id} is stale")

    stories_raw = doc.get("stories", {})
    if not isinstance(stories_raw, dict):
        raise ValueError("stories must be an object keyed by story ID")
    stories: Dict[str, Any] = {}
    for story_id, raw in stories_raw.items():
        if not re.fullmatch(r"US\d+", story_id):
            raise ValueError(f"invalid story ID {story_id!r}")
        where = f"stories.{story_id}"
        story = _status_object(raw, where, ("approval", "criteria", "checks"))
        approval = _status_object(story.get("approval", {}), f"{where}.approval",
                                  ("source", "complete", "spec_sha256", "plan_sha256", "quickstart_sha256"))
        if "complete" in approval and not isinstance(approval["complete"], bool):
            raise ValueError(f"{where}.approval.complete must be a boolean")
        source = _status_string(approval.get("source"), f"{where}.approval.source", required=False)
        hashes = {}
        for key in ("spec_sha256", "plan_sha256", "quickstart_sha256"):
            digest = _status_string(approval.get(key), f"{where}.approval.{key}", required=False)
            if digest and not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
                raise ValueError(f"{where}.approval.{key} must be a SHA-256 hex digest")
            hashes[key] = digest.lower() if digest else None
        normalized_approval = {"source": source, "complete": approval.get("complete", False), **hashes}

        criteria = []
        criterion_ids = set()
        for index, raw_criterion in enumerate(_status_list(story.get("criteria", []), f"{where}.criteria")):
            cw = f"{where}.criteria[{index}]"
            criterion = _status_object(raw_criterion, cw, ("id", "description", "required_checks"))
            criterion_id = _status_string(criterion.get("id"), f"{cw}.id")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", criterion_id):
                raise ValueError(f"{cw}.id is not a valid criterion ID")
            if criterion_id in criterion_ids:
                raise ValueError(f"{cw}.id duplicates criterion {criterion_id}")
            criterion_ids.add(criterion_id)
            required = _status_list(criterion.get("required_checks", []), f"{cw}.required_checks")
            if any(not isinstance(kind, str) or kind not in _CHECK_KINDS for kind in required):
                raise ValueError(f"{cw}.required_checks must contain only synthetic, live, or physical")
            if len(set(required)) != len(required):
                raise ValueError(f"{cw}.required_checks contains a duplicate")
            criteria.append({"id": criterion_id,
                             "description": _status_string(criterion.get("description"), f"{cw}.description"),
                             "required_checks": required})

        checks = []
        check_keys = set()
        for index, raw_check in enumerate(_status_list(story.get("checks", []), f"{where}.checks")):
            cw = f"{where}.checks[{index}]"
            check = _status_object(raw_check, cw, ("criterion", "kind", "result", "environment", "evidence"))
            criterion_id = _status_string(check.get("criterion"), f"{cw}.criterion")
            if criterion_id not in criterion_ids:
                raise ValueError(f"{cw}.criterion {criterion_id!r} is not declared")
            kind = _status_string(check.get("kind"), f"{cw}.kind")
            if kind not in _CHECK_KINDS:
                raise ValueError(f"{cw}.kind must be synthetic, live, or physical")
            check_key = (criterion_id, kind)
            if check_key in check_keys:
                raise ValueError(f"{cw} duplicates the {kind} check for criterion {criterion_id}")
            check_keys.add(check_key)
            outcome = _status_string(check.get("result"), f"{cw}.result")
            if outcome not in _CHECK_RESULTS:
                raise ValueError(f"{cw}.result must be PASS, FAIL, or INCONCLUSIVE")
            checks.append({"criterion": criterion_id, "kind": kind, "result": outcome,
                           "environment": _status_string(check.get("environment"), f"{cw}.environment",
                                                         required=False),
                           "evidence": _status_string(check.get("evidence"), f"{cw}.evidence", required=False)})
        stories[story_id] = {"approval": normalized_approval, "criteria": criteria, "checks": checks}
    return {"blockers": blockers, "stories": stories}


def _load_status_evidence(ctx: Context, tasks: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    empty: Dict[str, Any] = {"blockers": {}, "stories": {}}
    if not ctx.feature_dir:
        return empty, {"state": "unavailable", "path": None}
    path = ctx.feature_dir / STATUS_EVIDENCE_FILE
    info: Dict[str, Any] = {"state": "missing", "path": ctx.rel(path)}
    if not path.exists() and not path.is_symlink():
        return empty, info
    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_status_json_object,
                         parse_constant=_invalid_json_constant)
        data = _validate_status_evidence(raw, tasks, ctx.warnings)
    except (OSError, UnicodeError, ValueError) as exc:
        error = f"invalid JSON: {exc}" if isinstance(exc, json.JSONDecodeError) else str(exc)
        info.update({"state": "invalid", "error": error})
        ctx.warnings.append(f"{ctx.rel(path)}: invalid status evidence: {error}")
        return empty, info
    info["state"] = "available"
    return data, info


def _known_status_text(value: Optional[str]) -> bool:
    return bool(value and not _UNKNOWN_TEXT.search(value.strip()))


def _file_sha256(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _acceptance_story(story_id: str, data: Dict[str, Any], feature_dir: Path) -> Dict[str, Any]:
    approval = data.get("approval", {})
    raw_criteria = data.get("criteria", [])
    raw_checks = data.get("checks", [])
    criteria = []
    any_incomplete = False
    for item in raw_criteria:
        checks = [check for check in raw_checks if check["criterion"] == item["id"]]
        verified = {check["kind"]: check for check in checks
                    if check["result"] != "INCONCLUSIVE" and _known_status_text(check.get("evidence"))
                    and _known_status_text(check.get("environment"))}
        missing = [kind for kind in item["required_checks"] if kind not in verified]
        incomplete = (not _known_status_text(item["description"]) or not item["required_checks"]
                      or missing or len(verified) != len(checks))
        any_incomplete = any_incomplete or bool(incomplete)
        outcome = ("FAIL" if any(check["result"] == "FAIL" for check in verified.values()) else
                   "INCONCLUSIVE" if incomplete else "PASS")
        criteria.append({**item, "result": outcome, "missing_checks": missing, "checks": checks})
    declared = ("INCONCLUSIVE" if not criteria or any_incomplete else
                "FAIL" if any(c["result"] == "FAIL" for c in criteria) else "PASS")

    reasons = []
    coverage = "UNKNOWN"
    if not criteria:
        reasons.append("No approved criterion inventory was supplied.")
    elif not approval.get("complete") or not _known_status_text(approval.get("source")):
        reasons.append("Completeness of the approved criterion inventory is not attested.")
    elif not approval.get("spec_sha256") or not approval.get("plan_sha256"):
        reasons.append("Approval does not identify both spec.md and plan.md snapshots.")
    else:
        files = {"spec_sha256": "spec.md", "plan_sha256": "plan.md"}
        quickstart = feature_dir / "quickstart.md"
        if quickstart.exists() or approval.get("quickstart_sha256"):
            files["quickstart_sha256"] = "quickstart.md"
        current = {key: _file_sha256(feature_dir / name) for key, name in files.items()}
        if "quickstart_sha256" in files and not approval.get("quickstart_sha256"):
            reasons.append("Approval does not identify the existing quickstart.md snapshot.")
        elif not all(current.values()):
            reasons.append("An approved input snapshot is unavailable.")
        elif any(approval[key] != value for key, value in current.items()):
            coverage = "STALE"
            reasons.append("An approved spec.md, plan.md, or quickstart.md snapshot has changed.")
        else:
            coverage = "ATTESTED"
    if declared == "INCONCLUSIVE":
        reasons.append("One or more declared criteria lack required, evidenced checks.")
    if any(c["result"] == "FAIL" for c in criteria):
        reasons.append("One or more declared criterion checks failed.")
    outcome = declared if coverage == "ATTESTED" else "INCONCLUSIVE"
    return {"story": story_id, "status": outcome, "declared_result": declared, "coverage": coverage,
            "approval_source": approval.get("source"), "reasons": reasons, "criteria": criteria}


def cmd_status(ctx: Context, args) -> Dict[str, Any]:
    health = run_health(ctx.cli, ctx.repo_root) if ctx.squad_initialized and ctx.cli.available else None
    roster = ctx.roster()
    brief = bool(getattr(args, "brief", False))
    result: Dict[str, Any] = {
        "feature": ctx.feature_dir.name if ctx.feature_dir else None,
        "health": {"status": health.get("status"), "checks": health.get("checks", [])} if health else None,
        "squad_initialized": ctx.squad_initialized,
        "brief": brief,
    }
    next_cmds: List[str] = []
    if not ctx.squad_initialized:
        next_cmds.append("speckit.squad.init")
    elif health and not health_ok(health):
        next_cmds.append("squad health --json  # fix failing checks, then speckit.squad.sync")

    agents: Dict[str, Dict[str, Any]] = {n: {"name": n, "role": roster.role_of(n), "done": 0, "total": 0}
                                        for n in roster.names}
    unrouted = []
    routing_source = None
    routing_stale = False
    owner_source = "unavailable"
    tasks: List[Dict[str, Any]] = []
    assign: Dict[str, Dict[str, Any]] = {}
    live: Dict[str, Dict[str, Any]] = {}
    if ctx.feature_dir and (ctx.feature_dir / "tasks.md").is_file():
        tasks = parse_tasks(_read_text(ctx.feature_dir / "tasks.md", required=True))
        saved = _read_json(ctx.feature_dir / ROUTING_FILE)
        if isinstance(saved, dict) and saved.get("schema") == ROUTING_SCHEMA:
            routing_source = ctx.rel(ctx.feature_dir / ROUTING_FILE)
            saved_tasks = saved.get("tasks", [])
            if (not isinstance(saved_tasks, list)
                    or any(not isinstance(t, dict) or not isinstance(t.get("id"), str)
                           or not isinstance(t.get("agent"), str) or not t["agent"].strip() for t in saved_tasks)):
                stale = ["invalid routing task entries"]
            else:
                saved_ids = [t["id"] for t in saved_tasks]
                task_ids = [t["id"] for t in tasks]
                if (len(set(saved_ids)) != len(saved_ids) or len(set(task_ids)) != len(task_ids)
                        or set(saved_ids) != set(task_ids)):
                    stale = ["routing task IDs differ from tasks.md"]
                else:
                    stale = _routing_staleness(ctx, saved, tasks)
            if not stale:
                assign = {t["id"]: t for t in saved_tasks}
            if stale:
                routing_stale = True
                ctx.warnings.append("stale squad-routing.json: " + "; ".join(stale) + "; re-run route")
                next_cmds.append("speckit.squad.route  # " + "; ".join(stale))
                assign = {}
            else:
                owner_source = "saved-routing"
        else:
            next_cmds.append("speckit.squad.route")
        if owner_source != "saved-routing":
            owner_source = "live-suggestion"
        live = {t["id"]: t for t in route_tasks(tasks, roster, ctx.config)}
    elif ctx.feature_dir:
        next_cmds.append("/speckit.tasks")
    evidence, result["status_evidence"] = _load_status_evidence(ctx, tasks)
    if not brief:
        for agent in agents.values():
            agent["open_tasks"] = []
    for t in tasks:
        r = assign.get(t["id"]) or live[t["id"]]
        a = agents.setdefault(r["agent"], {"name": r["agent"], "role": r.get("role"), "done": 0, "total": 0})
        a["total"] += 1
        a["done"] += 1 if t["done"] else 0
        if not brief:
            a.setdefault("open_tasks", [])
            if not t["done"]:
                a["open_tasks"].append({
                    "id": t["id"], "title": t["title"], "story": t["story"], "phase": t["phase"],
                    "line": t["line"], "blocker": evidence["blockers"].get(t["id"]),
                })
        if r.get("unrouted"):
            unrouted.append({"id": t["id"], "title": t["title"], "agent": r["agent"]})
    result["progress"] = {"done": sum(1 for t in tasks if t["done"]), "total": len(tasks)}
    result["agents"] = sorted(agents.values(), key=lambda a: (-a["total"], a["name"]))
    result["unrouted"] = unrouted
    result["routing_source"] = routing_source
    result["ownership"] = {"kind": "planned", "source": owner_source}
    result["contributor_attribution"] = None
    story_ids = {t["story"] for t in tasks if t["story"]} | set(evidence["stories"])
    stories = ([_acceptance_story(s, evidence["stories"].get(s, {}), ctx.feature_dir)
                for s in sorted(story_ids, key=lambda value: (int(value[2:]), value))] if ctx.feature_dir else [])
    result["acceptance"] = {
        "counts": {outcome: sum(s["status"] == outcome for s in stories)
                   for outcome in ("PASS", "FAIL", "INCONCLUSIVE")},
    }
    if not brief:
        result["acceptance"]["stories"] = stories

    gaps = []
    result["retire_candidates"] = []
    if ctx.features:
        inferred = infer_team(ctx)
        gaps = [{"domain": a["role"], "suggested_agent": a["name"]} for a in inferred["proposal"]["add"]]
        result["retire_candidates"] = inferred["proposal"]["retire_candidates"]
    result["domain_gaps"] = gaps
    if gaps and ctx.squad_initialized:
        next_cmds.append("speckit.squad.sync  # hire: " + ", ".join(g["suggested_agent"] for g in gaps))
    if routing_source and not routing_stale and result["progress"]["total"] > result["progress"]["done"]:
        next_cmds.append("speckit.squad.dispatch")
    result["next"] = next_cmds
    if brief:
        result.pop("retire_candidates", None)
        if result["health"]:
            result["health"] = {"status": result["health"]["status"]}
    return result


# --------------------------------------------------------------------------
# Human-readable rendering
# --------------------------------------------------------------------------


def render_human(command: str, data: Dict[str, Any]) -> str:
    out: List[str] = []
    w = out.append
    if command == "context":
        w(f"repo:      {data['repo_root']}")
        w(f"feature:   {data['feature_dir'] or '-'} ({data['feature_source']})")
        w(f"features:  {', '.join(f['name'] for f in data['features']) or '-'}")
        sk = data["speckit"]
        w(f"spec kit:  integration={sk['integration']} script={sk['script_type']} version={sk['version']}")
        sq = data["squad"]
        w(f"squad:     cli={sq['cli'] or 'missing'} v{sq['cli_version'] or '?'} initialized={sq['initialized']} "
          f"backend={sq['state_backend']} sdk={sq['sdk_mode']} client={sq['client']}")
        for m in sq["members"]:
            w(f"  - {m['name']:<16} {m['role']:<28} {m['status']} ({m['kind']})")
        if sq["health"]:
            w(f"health:    {sq['health'].get('status')}")
    elif command == "infer-team":
        p = data["proposal"]
        w(f"Scanned: {', '.join(data['features_scanned']) or '-'}")
        for a in p["agents"]:
            w(f"  {a['name']:<14} role={a['role']:<10} evidence={a['evidence_count']}")
            for e in a["evidence"][:3]:
                w(f"      {e}")
        w("Add:    " + (", ".join(f"{a['name']}({a['role']})" for a in p["add"]) or "-"))
        w("Keep:   " + (", ".join(a["name"] for a in p["keep"]) or "-"))
        w("Retire candidates (never automatic): " + (", ".join(a["name"] for a in p["retire_candidates"]) or "-"))
        if data.get("out"):
            w(f"Wrote {data['out']}")
    elif command == "apply-team":
        w("DRY RUN (pass --yes to apply)" if data["dry_run"] else "Applied")
        for a in data.get("actions", []):
            w(f"  [{a['status']}] {a['cmd']}")
        if "routing" in data:
            w(f"  routing rows: {len(data['routing']['rows'])} changed={data['routing']['changed']}")
        if "skill" in data:
            w(f"  skill: {data['skill']['path']} installed={data['skill']['installed']}")
        for r in data.get("retire", []):
            w(f"  retire {r['name']}: {r['status']}")
            for s in r.get("steps", []):
                w(f"      - {s}")
        if data.get("sdk_guidance"):
            w(data["sdk_guidance"]["message"])
            for s in data["sdk_guidance"]["define_agent"]:
                w(f"      {s}")
        if data.get("health"):
            w(f"  health: {data['health'].get('status')}")
    elif command == "route":
        w(f"Feature {data['feature']} -> {data['routing_file']}")
        for t in data["tasks"]:
            mark = "x" if t["done"] else " "
            fit = "copilot" if t["copilot_fit"] else ""
            w(f"  [{mark}] {t['id']:<6} {t['agent']:<12} {fit:<8} {t['title'][:70]}")
        s = data["summary"]
        w(f"Total {s['total']}  done {s['done']}  unrouted {s['unrouted']}  copilot-fit {s['copilot_fit']}")
        if "annotated" in data:
            w(f"Annotated {data['annotated']} task line(s) in tasks.md")
    elif command == "dispatch-plan":
        for lab in data["labels"]:
            w(f"  {lab['title_prefix']:<6} {', '.join(lab['labels'])}")
        w(f"Labels: {', '.join(data['all_labels'])}")
    elif command == "decisions":
        for e in data["entries"]:
            w(f"- {e['title']}: {e['what'][:90]}  [{e['source']}]")
        for p in data["written"]:
            w(f"  wrote {p}")
        for t in data.get("skipped_existing", []):
            w(f"  already recorded: {t}")
        if data.get("mcp_guidance"):
            w(data["mcp_guidance"])
    elif command == "status":
        h = data.get("health")
        w(f"Feature: {data['feature'] or '-'}   health: {h['status'] if h else 'n/a'}   "
          f"checkbox progress: {data['progress']['done']}/{data['progress']['total']}")
        w(f"Planned/routed owners ({data['ownership']['source']}; not contributors):")
        for a in data["agents"]:
            w(f"  {a['name']:<14} {a['done']}/{a['total']}")
            for task in a.get("open_tasks", []):
                block = task["blocker"]
                blocker = (f"blocked: {block['reason']} (evidence: {block['evidence']})"
                           if block else "blocker: unknown")
                story_label = f" [{task['story']}]" if task["story"] else ""
                w(f"    {task['id']}{story_label} {task['title']} [{blocker}]")
        if not data.get("brief"):
            w("Contributor attribution: unavailable")
            w("Story acceptance (reported evidence, not checks executed by status):")
            for story in data["acceptance"]["stories"]:
                w(f"  {story['story']}: {story['status']} "
                  f"(declared: {story['declared_result']}; coverage: {story['coverage']})")
                if story["approval_source"]:
                    w(f"    approval source: {story['approval_source']} (not independently verified)")
                for reason in story["reasons"]:
                    w(f"    {reason}")
                for criterion in story["criteria"]:
                    w(f"    {criterion['id']}: {criterion['result']} — {criterion['description']}")
                    if criterion["missing_checks"]:
                        w(f"      missing/unverified: {', '.join(criterion['missing_checks'])}")
                    for check in criterion["checks"]:
                        w(f"      {check['kind']}: {check['result']}; "
                          f"environment: {check['environment'] or 'unknown'}; "
                          f"evidence: {check['evidence'] or 'unavailable'}")
            if not data["acceptance"]["stories"]:
                w("  unavailable: no stories identified")
        else:
            counts = data["acceptance"]["counts"]
            w(f"Acceptance (reported): PASS {counts['PASS']}, FAIL {counts['FAIL']}, "
              f"INCONCLUSIVE {counts['INCONCLUSIVE']}")
        if data["unrouted"]:
            w("Unrouted: " + ", ".join(t["id"] for t in data["unrouted"]))
        if data["domain_gaps"]:
            w("Domain gaps: " + ", ".join(g["domain"] for g in data["domain_gaps"]))
        for n in data["next"]:
            w(f"next: {n}")
    if data.get("error"):
        w(f"error: {data['error']}")
    for warn in data.get("warnings", []):
        w(f"warning: {warn}")
    return "\n".join(out)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BridgeError(message, "Run with --help for usage.")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")
    common.add_argument("--repo-root", default=argparse.SUPPRESS, help="project root (default: auto-detect)")
    common.add_argument("--feature-dir", default=argparse.SUPPRESS, help="feature directory (specs/<feature>)")
    parser = _Parser(prog="squad_bridge.py", description="spec-kit-squad bridge engine", parents=[common])
    parser.add_argument("--version", action="version", version=ENGINE_VERSION)
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    p = sub.add_parser("context", parents=[common], help="describe project, features and squad state")
    p.add_argument("--no-health", action="store_true", help="skip squad health --json")
    p = sub.add_parser("infer-team", parents=[common], help="propose a team from Spec Kit artifacts")
    p.add_argument("--all-features", action="store_true", help="scan every feature (always on; kept for clarity)")
    p.add_argument("--out", help="also write the proposal JSON to FILE")
    p = sub.add_parser("apply-team", parents=[common], help="apply a team proposal through the squad CLI")
    p.add_argument("--plan", required=True, help="infer-team output file")
    p.add_argument("--yes", action="store_true", help="apply (default is a dry run)")
    p.add_argument("--retire", action="extend", nargs="+", default=[], metavar="NAME",
                   help="agents to retire (explicit only; repeatable)")
    p = sub.add_parser("route", parents=[common], help="route tasks.md tasks to squad agents")
    p.add_argument("--annotate", action="store_true", help="append <!-- squad:agent=<n> --> to task lines")
    p.add_argument("--out", help="write routing JSON here instead of <feature>/squad-routing.json")
    sub.add_parser("dispatch-plan", parents=[common], help="issue labels from squad-routing.json")
    p = sub.add_parser("decisions", parents=[common], help="extract constitution + research decisions")
    p.add_argument("--write-inbox", action="store_true",
                   help="write .squad/decisions/inbox/speckit-<feature|constitution>-<slug>.md")
    p.add_argument("--only", action="append", default=[], metavar="TITLE",
                   help="with --write-inbox: write only entries with this title (repeatable)")
    p.add_argument("--all-features", action="store_true", help="include research.md of every feature")
    p = sub.add_parser("status", parents=[common], help="health, progress per agent, gaps")
    p.add_argument("--brief", action="store_true", help="compact output")
    return parser


HANDLERS = {
    "context": cmd_context,
    "infer-team": cmd_infer_team,
    "route": cmd_route,
    "dispatch-plan": cmd_dispatch_plan,
    "decisions": cmd_decisions,
    "status": cmd_status,
}


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    _UNDECODABLE.clear()
    try:
        args = build_parser().parse_args(argv)
        as_json = bool(getattr(args, "json", False))
        if not args.command:
            raise BridgeError("missing subcommand",
                              "One of: context, infer-team, apply-team, route, dispatch-plan, decisions, status")
        ctx = Context(args)
        code = 0
        if args.command == "apply-team":
            data, code = cmd_apply_team(ctx, args)
        else:
            data = HANDLERS[args.command](ctx, args)
        for p in dict.fromkeys(_UNDECODABLE):
            ctx.warnings.append(f"{ctx.rel(Path(p))} is not valid UTF-8; ignored")
        payload: Dict[str, Any] = {"ok": code == 0, "command": args.command}
        payload.update(data)
        payload["warnings"] = ctx.warnings
        failed = data.get("failed_actions") or []
        if code == 2:
            payload["error"] = "squad health gate failed"
            if failed:
                payload["error"] += f" ({len(failed)} squad command(s) also failed: {'; '.join(failed)})"
            payload["hint"] = data.get("hint") or "Inspect health.checks, fix the failing items, then re-run."
        elif code == 3:
            payload["error"] = f"{len(failed)} squad command(s) failed: {'; '.join(failed)}"
            payload["hint"] = ("Partial apply: see actions[] (status 'failed', detail). Fix the cause and re-run "
                               "apply-team (agents already hired are skipped).")
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        else:
            print(render_human(args.command, payload))
        return code
    except BridgeError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": exc.message, "hint": exc.hint}, indent=2))
        else:
            print(f"error: {exc.message}", file=sys.stderr)
            if exc.hint:
                print(f"hint: {exc.hint}", file=sys.stderr)
        return exc.code


def _utf8_stdio() -> None:
    """Write UTF-8 whatever the console code page is (Windows pipes default to cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


if __name__ == "__main__":
    _utf8_stdio()
    sys.exit(main())
