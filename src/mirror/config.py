"""Small, strict YAML configuration for two alternating participants."""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

# These options belong to the harness and must not be overridden by model_kwargs.
RESERVED_PARAMS = {
    "model",
    "messages",
    "tools",
    "tool_choice",
    "functions",
    "function_call",
    "stream",
    "stream_options",
    "n",
    "timeout",
    "num_retries",
    "max_retries",
    "api_key",
    "drop_params",
    "additional_drop_params",
    "allowed_openai_params",
}


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    model: str = Field(min_length=1)
    system_prompt: str = "You are a helpful assistant."
    api_key_env: str | None = None
    model_kwargs: dict[str, Any] = Field(default_factory=dict)

    @field_validator("model_kwargs")
    @classmethod
    def check_model_kwargs(cls, value: dict[str, Any]) -> dict[str, Any]:
        if forbidden := RESERVED_PARAMS.intersection(value):
            raise ValueError(f"model_kwargs cannot override: {', '.join(sorted(forbidden))}")
        return value


class ConversationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agents: tuple[AgentConfig, AgentConfig]
    title: str | None = Field(default=None, min_length=1)
    initial_message: str = "You have complete freedom to discuss whatever you want."
    max_turns: StrictInt = Field(default=30, gt=0)
    sync_to_blob: StrictBool = True
    end_conversation_tool: StrictBool = True
    timeout: float = Field(default=120, gt=0, allow_inf_nan=False)
    output_dir: Path = Path("runs")

    @field_validator("agents")
    @classmethod
    def unique_names(cls, agents: tuple[AgentConfig, AgentConfig]):
        if agents[0].name == agents[1].name:
            raise ValueError("The two agents must have distinct names")
        return agents


def load_config(path: str | Path) -> ConversationConfig:
    return ConversationConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
