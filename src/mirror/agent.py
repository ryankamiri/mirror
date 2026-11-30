"""One participant: query the model and keep only the final response fields."""

import copy
import os
import time
from collections.abc import Callable
from typing import Any

import litellm

from mirror.config import AgentConfig

FINAL_TOOL = {
    "type": "function",
    "function": {
        "name": "final",
        "description": "Finish your turn and send this message to the other participant.",
        "parameters": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        },
    },
}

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
    def __init__(
        self,
        config: AgentConfig,
        complete: Callable[..., Any] = litellm.completion,
        end_tool: bool = True,
        self_conversation: bool = False,
    ):
        self.config = config
        self.complete = complete
        protocol = (
            "You are one participant in a conversation with another model. "
            "To reply to your partner, call final with your complete reply "
            "in its message argument. This delivers the message and finishes your turn. "
            "Use that tool rather than putting your reply in ordinary assistant text. "
            "Ordinary assistant text is retained only as optional drafts or brief notes "
            "in your own transcript; it is not delivered to your partner. "
            "A draft is not required before calling final. "
        )
        if self_conversation:
            protocol += (
                "You are talking to yourself: both participants are separate instances "
                "of the same model. This remains true even if your reasoning settings differ. "
            )
        if end_tool:
            protocol += (
                "Alternatively, call end_conversation with a string reason "
                "to end the entire conversation."
            )
        self.messages = [{"role": "system", "content": config.system_prompt + "\n\n" + protocol}]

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
        tools = [copy.deepcopy(FINAL_TOOL)]
        if end_tool:
            tools.append(copy.deepcopy(END_CONVERSATION_TOOL))
        params.update(tools=tools, tool_choice="auto")
        started = time.perf_counter()
        response = self.complete(**params)
        elapsed = time.perf_counter() - started
        # LiteLLM returns ModelResponse; accepting its dict form also makes testing simple.
        data = response if isinstance(response, dict) else response.model_dump()
        choices = data.get("choices", [])
        if len(choices) != 1:
            raise ValueError("Expected exactly one Chat Completions response choice")
        choice = choices[0]
        message = choice["message"]
        hidden = getattr(response, "_hidden_params", {}) or {}
        provider_details = {}
        for source in (
            data,
            choice,
            message,
            data.get("provider_specific_fields"),
            hidden.get("provider_specific_fields"),
            message.get("provider_specific_fields"),
        ):
            if isinstance(source, dict):
                for key in (
                    "stop_reason",
                    "stop_details",
                    "refusal",
                    "content_filter_results",
                    "prompt_filter_results",
                ):
                    if source.get(key) is not None:
                        provider_details[key] = copy.deepcopy(source[key])
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        if not reasoning:
            reasoning = (
                "\n\n".join(
                    block.get("thinking") or block.get("text") or ""
                    for block in message.get("thinking_blocks") or []
                    if block.get("type") in {"thinking", "text"}
                )
                or None
            )
        return {
            "content": message.get("content"),
            "reasoning": reasoning,
            "elapsed_seconds": elapsed,
            "tool_calls": message.get("tool_calls") or [],
            "thinking_blocks": message.get("thinking_blocks") or [],
            "finish_reason": choice.get("finish_reason"),
            "provider_details": provider_details,
            "usage": data.get("usage"),
            "response_id": data.get("id"),
        }
