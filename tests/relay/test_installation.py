import json

import pytest

from mirror.relay.cli import execute, parser
from mirror.relay.core import Relay
from mirror.relay.integration import install
from mirror.relay.paths import ASSETS, codex_executable
from mirror.relay.store import RelayError, Store


def test_codex_only_install_needs_no_node_and_respects_custom_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(
        "mirror.relay.integration.prepare_channel",
        lambda *args: pytest.fail("Codex-only setup must not install Node deps"),
    )
    store = Store(tmp_path / "state")
    result = install(store, "codex")
    skill = tmp_path / "codex/skills/mirror-agent-relay"
    assert result["skills"] == [str(skill)]
    assert (skill / "SKILL.md").read_bytes() == (ASSETS / "skill/SKILL.md").read_bytes()
    obsolete = skill / "obsolete.md"
    obsolete.write_text("Old managed resource")
    install(store, "codex")
    assert not obsolete.exists()
    assert list((store.root / "backups").glob("*/obsolete.md"))
    store.close()


def test_unmanaged_skill_rejected_before_partial_install(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    target = tmp_path / "claude/skills/mirror-agent-relay"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("User-authored skill")
    store = Store(tmp_path / "state")
    with pytest.raises(RelayError, match="unmanaged"):
        install(store)
    assert not (tmp_path / "codex/skills").exists()
    assert (target / "SKILL.md").read_text() == "User-authored skill"
    store.close()


def test_missing_codex_is_reported_by_doctor_not_a_crash(tmp_path, monkeypatch):
    def missing(*args):
        raise RelayError("No compatible Codex")

    monkeypatch.setattr("mirror.relay.cli.codex_executable", missing)
    store = Store(tmp_path)
    result = execute(parser().parse_args(["doctor"]), store)
    assert result["codex_queue"] is False
    assert result["codex_error"] == "No compatible Codex"
    store.close()


def test_explicit_codex_path_is_not_silently_replaced(tmp_path, monkeypatch):
    binary = tmp_path / "custom codex"
    binary.write_text("#!/bin/sh\nprintf 'old command help'\n")
    binary.chmod(0o700)
    with pytest.raises(RelayError, match="Configured Codex"):
        codex_executable(str(binary))


def test_no_personal_paths_or_labels_in_packaged_resources():
    for resource in (ASSETS / "skill").rglob("*.md"):
        content = resource.read_text().lower()
        assert "/users/" not in content
        assert "ask-ryan" not in content
        assert "astra" not in content
        assert "fable" not in content


def test_invalid_action_schema_has_a_clear_configuration_error(tmp_path):
    store = Store(tmp_path)
    (store.root / "config.yaml").write_text(
        json.dumps(
            {
                "actions": {
                    "review.note.v1": {
                        "terminal": False,
                        "effect": "record",
                        "input_schema": {"type": "imaginary"},
                    }
                }
            }
        )
    )
    with pytest.raises(RelayError, match="Invalid action schema"):
        Relay(store)
    store.close()
