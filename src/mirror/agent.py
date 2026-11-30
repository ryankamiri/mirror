"""One participant: query the model and keep only the final response fields."""

import copy
import os
from collections.abc import Callable
from typing import Any

import litellm

from mirror.config import AgentConfig

END_CONVERSATION_TOOL = {
    "type": "function",
    "function": {
        "name": "end_conversation",
        "description": "End this conversation now. Neither participant will be called again.",
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
            "additionalProperties": False,
        },
    },
}


class DialogueAgent:
    def __init__(self, config: AgentConfig, complete: Callable[..., Any] = litellm.completion):
        self.config = config
        self.complete = complete
        self.messages = [{"role": "system", "content": config.system_prompt}]

    def query(self, end_tool: bool, timeout: float) -> dict[str, Any]:
        params = {
            **self.config.model_kwargs,
            "model": self.config.model,
            "messages": copy.deepcopy(self.messages),
            "stream": False,
            "n": 1,
            "timeout": timeout,
            "num_retries": 0,
        }
        if self.config.api_key_env:
            params["api_key"] = os.environ[self.config.api_key_env]
        if end_tool:
            params.update(tools=[copy.deepcopy(END_CONVERSATION_TOOL)], tool_choice="auto")
        response = self.complete(**params)
        # LiteLLM returns ModelResponse; accepting its dict form also makes testing simple.
        data = response if isinstance(response, dict) else response.model_dump()
        choices = data.get("choices", [])
        if len(choices) != 1:
            raise ValueError("Expected exactly one Chat Completions response choice")
        choice = choices[0]
        message = choice["message"]
        return {
            "content": message.get("content"),
            "tool_calls": message.get("tool_calls") or [],
            "finish_reason": choice.get("finish_reason"),
            "usage": data.get("usage"),
            "response_id": data.get("id"),
        }
