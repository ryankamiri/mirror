"""Validated configuration and declarative action extensions."""

from typing import Literal

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from mirror.relay.store import RelayError


class ActionDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terminal: StrictBool
    effect: Literal["handoff", "question", "complete", "record"]
    input_schema: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1}},
            "required": ["text"],
            "additionalProperties": False,
        }
    )


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_handoffs: StrictInt | None = Field(default=None, gt=0)
    max_elapsed_seconds: StrictInt | None = Field(default=None, gt=0)
    enabled_actions: list[str] = Field(
        default_factory=lambda: ["core.handoff.v1", "core.ask-human.v1", "core.done.v1"]
    )


class AdapterSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executable: str | None = None
    home: str | None = None


class Installation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codex_skills_dir: str | None = None
    claude_skills_dir: str | None = None
    node: str | None = None
    npm: str | None = None


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    defaults: Defaults = Field(default_factory=Defaults)
    actions: dict[str, ActionDefinition] = Field(default_factory=dict)
    adapters: dict[str, AdapterSettings] = Field(default_factory=dict)
    installation: Installation = Field(default_factory=Installation)


def load_settings(root):
    path = root / "config.yaml"
    try:
        content = yaml.safe_load(path.read_text()) if path.exists() else {}
    except yaml.YAMLError as exc:
        raise RelayError(f"Invalid YAML configuration: {exc}") from exc
    settings = Settings.model_validate(content or {})
    for name, definition in settings.actions.items():
        if name.startswith("core.") or not name.endswith(".v1"):
            raise RelayError("Extension names must be versioned and cannot replace core actions")
        if definition.terminal != (definition.effect != "record"):
            raise RelayError("Routing, question and completion actions must end the turn")
        try:
            Draft202012Validator.check_schema(definition.input_schema)
        except SchemaError as exc:
            raise RelayError(f"Invalid action schema for {name}: {exc.message}") from exc
    return settings
