from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_yaml_subset_nested_maps_lists_and_scalars(engine):
    text = """
# comment
squad:
  client: "claude"   # trailing comment
  roster_extras: [rai, 'fact-checker']
  init_workflows: no
  routing:
    strategy: keyword
    ownership:
      "src/web/**": frontend
      'infra/#1/**': devops
    empty_map: {}
    empty_list: []
  models:
    agent_overrides: { lead: claude-opus-4.6, tester: "gpt-5" }
    ratio: 0.5
    retries: 3
    nothing: ~
  items:
    - plain
    - name: a
      role: lead
    -
      - nested
  note: |
    line one
    line two
"""
    data = engine.load_yaml_subset(text)["squad"]
    assert data["client"] == "claude"
    assert data["roster_extras"] == ["rai", "fact-checker"]
    assert data["init_workflows"] is False
    assert data["routing"]["ownership"] == {"src/web/**": "frontend", "infra/#1/**": "devops"}
    assert data["routing"]["empty_map"] == {} and data["routing"]["empty_list"] == []
    assert data["models"]["agent_overrides"] == {"lead": "claude-opus-4.6", "tester": "gpt-5"}
    assert data["models"]["ratio"] == 0.5 and data["models"]["retries"] == 3 and data["models"]["nothing"] is None
    assert data["items"] == ["plain", {"name": "a", "role": "lead"}, ["nested"]]
    assert data["note"] == "line one\nline two\n"


def test_yaml_subset_matches_shipped_template(engine):
    data = engine.load_yaml_subset((REPO / "squad-config.template.yml").read_text(encoding="utf-8"))
    squad = data["squad"]
    assert squad["client"] == "auto"
    assert squad["routing"]["strategy"] == "path-first"
    assert squad["routing"]["ownership"] == {}
    assert squad["dispatch"] == {"copilot": False}
    assert squad["roster_extras"] == [] and squad["models"] == {}


def test_yaml_subset_rejects_bad_indentation(engine):
    with pytest.raises(ValueError):
        engine.load_yaml_subset("a:\n    b: 1\n  c: 2\n")


def test_yaml_subset_rejects_unquoted_star_keys(engine):
    with pytest.raises(ValueError, match="quote the glob"):
        engine.load_yaml_subset("ownership:\n  *.sql: data\n")
    with pytest.raises(ValueError, match="quote the glob"):
        engine.load_yaml_subset("ownership: {*.sql: data}\n")
    assert engine.load_yaml_subset('ownership:\n  "*.sql": data\n') == {"ownership": {"*.sql": "data"}}


def test_config_parse_error_fatal_for_write_commands(run, fake_squad, project):
    _write(project, "squad-config.yml", "squad:\n  routing:\n    ownership:\n      *.sql: data\n")
    for args in (["route"], ["decisions"], ["apply-team", "--plan", "plan.json"]):
        code, data = run(*args)
        assert code == 1 and data["ok"] is False and "squad-config.yml" in data["error"], args
    code, data = run("status")
    assert code == 0 and any("could not parse squad-config.yml" in w for w in data["warnings"])


def _write(project, name, text):
    (project / ".specify" / "extensions" / "squad" / name).write_text(text, encoding="utf-8")


def test_config_layering_defaults_file_local_env(engine, project):
    _write(project, "squad-config.yml", "squad:\n  client: codex\n  routing:\n    unrouted: tester\n"
                                        "    ownership:\n      'a/**': backend\n")
    _write(project, "local-config.yml", "squad:\n  client: kiro\n")
    env = {"SPECKIT_SQUAD_ROUTING_UNROUTED": "docs", "SPECKIT_SQUAD_DISPATCH_COPILOT": "true"}
    warnings = []
    cfg = engine.load_config(project, warnings, env)
    assert cfg["client"] == "kiro"  # local > file
    assert cfg["routing"]["unrouted"] == "docs"  # env > file
    assert cfg["routing"]["ownership"] == {"a/**": "backend"}  # file, deep-merged
    assert cfg["routing"]["strategy"] == "path-first"  # default survives
    assert cfg["dispatch"]["copilot"] is True
    assert cfg["init_workflows"] is True
    assert warnings == []


def test_config_file_without_squad_root_and_v1_keys(engine, project):
    _write(project, "squad-config.yml", "routing:\n  strategy: keyword\nagent_model: gpt-4\nrouting_strategy: x\n")
    warnings = []
    cfg = engine.load_config(project, warnings, {})
    assert cfg["routing"]["strategy"] == "keyword"
    assert "agent_model" not in cfg and "routing_strategy" not in cfg
    assert any("agent_model" in w for w in warnings) and any("routing_strategy" in w for w in warnings)


def test_env_keys_with_underscores_map_greedily(engine):
    cfg = engine.env_config({
        "SPECKIT_SQUAD_ROSTER_EXTRAS": "rai, fact-checker",
        "SPECKIT_SQUAD_INIT_WORKFLOWS": "0",
        "SPECKIT_SQUAD_MODELS_DEFAULT_MODEL": "claude-sonnet-4.6",
        "SPECKIT_SQUAD_MODELS_AGENT_OVERRIDES": '{"lead": "claude-opus-4.6"}',
        "SPECKIT_SQUAD_ROUTING_STRATEGY": "round-robin",
        "OTHER": "x",
    })
    assert cfg == {
        "roster_extras": ["rai", "fact-checker"],
        "init_workflows": False,
        "models": {"default_model": "claude-sonnet-4.6", "agent_overrides": {"lead": "claude-opus-4.6"}},
        "routing": {"strategy": "round-robin"},
    }


def test_invalid_strategy_falls_back(engine, project):
    warnings = []
    cfg = engine.load_config(project, warnings, {"SPECKIT_SQUAD_ROUTING_STRATEGY": "magic"})
    assert cfg["routing"]["strategy"] == "path-first"
    assert any("magic" in w for w in warnings)


@pytest.mark.parametrize("integration,client", [
    ("copilot", "copilot"), ("claude", "claude"), ("cursor-agent", "cursor"), ("codex", "codex"),
    ("opencode", "opencode"), ("kiro-cli", "kiro"), ("gemini", "copilot"), (None, "copilot"),
])
def test_client_mapping(engine, integration, client):
    assert engine.map_client(integration) == client


def test_detect_speckit_and_client_override(engine, project, run, fake_squad, monkeypatch):
    sk = engine.detect_speckit(project)
    assert sk["integration"] == "claude" and sk["script_type"] == "sh" and sk["version"] == "1.4.6"
    _, data = run("context", "--no-health")
    assert data["squad"]["client"] == "claude"
    monkeypatch.setenv("SPECKIT_SQUAD_CLIENT", "opencode")
    _, data = run("context", "--no-health")
    assert data["squad"]["client"] == "opencode"
