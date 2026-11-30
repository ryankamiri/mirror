"""A linear query -> relay loop, with an optional terminal tool and turn cap."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import litellm

from mirror.agent import DialogueAgent
from mirror.config import ConversationConfig


class ProtocolError(ValueError):
    """The response cannot be relayed as a final text reply or a valid end call."""


class ConversationRunner:
    def __init__(
        self,
        config: ConversationConfig,
        complete: Callable[..., Any] = litellm.completion,
        output_path: str | Path | None = None,
        on_turn: Callable[[dict], None] | None = None,
    ):
        self.config = config
        self.agents = [DialogueAgent(agent, complete) for agent in config.agents]
        self.agents[0].messages.append({"role": "user", "content": config.initial_message})
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        self.output_path = (
            Path(output_path)
            if output_path
            else (config.output_dir / f"{timestamp}-{uuid4().hex[:8]}.json")
        )
        self.on_turn = on_turn
        self.result: dict[str, Any] = {
            "status": "pending",
            "config": config.model_dump(mode="json"),
            "started_at": None,
            "finished_at": None,
            "api_calls": 0,
            "turns": [],
            "histories": {agent.config.name: agent.messages for agent in self.agents},
        }

    def save(self) -> None:
        temporary = self.output_path.with_suffix(self.output_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(self.output_path)

    def step(self) -> None:
        index = len(self.result["turns"]) % 2
        agent, partner = self.agents[index], self.agents[1 - index]
        self.result["api_calls"] += 1
        reply = agent.query(end_tool=self.config.end_conversation_tool, timeout=self.config.timeout)
        turn = {
            "turn": len(self.result["turns"]) + 1,
            "agent": agent.config.name,
            "model": agent.config.model,
            **reply,
        }
        self.result["turns"].append(turn)
        if reply["finish_reason"] not in {"stop", "tool_calls"}:
            raise ProtocolError(f"Incomplete or blocked response: {reply['finish_reason']!r}")
        content, calls = reply["content"], reply["tool_calls"]
        if calls:
            reason = self._end_reason(calls)
            agent.messages.append({"role": "assistant", "content": content, "tool_calls": calls})
            self.result.update(status="end_conversation", ended_by=agent.config.name, reason=reason)
        else:
            if reply["finish_reason"] == "tool_calls" or not isinstance(content, str):
                raise ProtocolError("Expected a final text reply or an end_conversation tool call")
            # Preserve exact text, including whitespace. No labels, tool results, or reasoning.
            agent.messages.append({"role": "assistant", "content": content})
            partner.messages.append({"role": "user", "content": content})
        if self.on_turn:
            self.on_turn(turn)

    def _end_reason(self, calls: list[dict]) -> str:
        if not self.config.end_conversation_tool:
            raise ProtocolError("Received a tool call while tools are disabled")
        if len(calls) != 1:
            raise ProtocolError("Expected exactly one end_conversation tool call")
        call = calls[0]
        function = call.get("function", {})
        if call.get("type") != "function" or function.get("name") != "end_conversation":
            raise ProtocolError("Only the end_conversation function is supported")
        try:
            arguments = json.loads(function["arguments"])
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ProtocolError("end_conversation arguments must be valid JSON") from exc
        if (
            not isinstance(arguments, dict)
            or set(arguments) != {"reason"}
            or not isinstance(arguments["reason"], str)
        ):
            raise ProtocolError("end_conversation requires only a string reason")
        return arguments["reason"]

    def run(self) -> dict[str, Any]:
        if self.result["status"] != "pending":
            raise RuntimeError("Create a new runner for each conversation")
        # Reserve the output before making API calls, rather than overwrite a previous run.
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        with self.output_path.open("x", encoding="utf-8"):
            pass
        self.result.update(status="running", started_at=datetime.now(UTC).isoformat())
        try:
            self.save()
            for _ in range(self.config.max_turns):
                self.step()
                self.save()
                if self.result["status"] == "end_conversation":
                    break
            else:
                self.result["status"] = "max_turns"
        except KeyboardInterrupt:
            self.result["status"] = "interrupted"
            raise
        except Exception as exc:
            self.result.update(
                status="error", error={"type": type(exc).__name__, "message": str(exc)}
            )
            raise
        finally:
            self.result["finished_at"] = datetime.now(UTC).isoformat()
            self.save()
        return self.result
