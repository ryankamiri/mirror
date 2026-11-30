import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from mirror.cli import main
from mirror.config import RESERVED_PARAMS, AgentConfig, ConversationConfig, load_config


def test_example_config_loads():
    cfg = load_config(Path(__file__).parents[1] / "configs/conversation.yaml")
    assert len(cfg.agents) == 2
    assert cfg.max_turns == 30 and cfg.end_conversation_tool is True


@pytest.mark.parametrize("key", sorted(RESERVED_PARAMS))
def test_model_kwargs_cannot_override_the_message_or_tool_protocol(key):
    with pytest.raises(ValidationError):
        AgentConfig(name="a", model="test", model_kwargs={key: "override"})


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "30"])
def test_max_turns_must_be_a_positive_integer(value):
    with pytest.raises(ValidationError):
        ConversationConfig(
            agents=[{"name": "a", "model": "test"}, {"name": "b", "model": "test"}], max_turns=value
        )


def test_duplicate_participant_names_are_rejected():
    with pytest.raises(ValidationError):
        ConversationConfig(agents=[{"name": "a", "model": "test"}] * 2)


def test_config_typos_are_rejected():
    with pytest.raises(ValidationError):
        AgentConfig(name="a", model="test", model_kwarg={})


def test_dry_run_overrides_settings_without_calling_a_model(capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("dry run must not construct or call a runner")

    monkeypatch.setattr("mirror.cli.ConversationRunner", forbidden)
    assert main(["--dry-run", "--max-turns", "2", "--no-end-conversation-tool"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["max_turns"] == 2 and data["end_conversation_tool"] is False


def test_invalid_cli_override_fails_before_running(capsys):
    assert main(["--dry-run", "--max-turns", "0"]) == 1
    assert "greater than 0" in capsys.readouterr().err
