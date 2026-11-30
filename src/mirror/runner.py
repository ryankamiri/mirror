"""A linear query -> relay loop, with an optional terminal tool and turn cap."""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import litellm

from mirror.agent import DialogueAgent
from mirror.cloud import BlobPublisher, VpsPublisher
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
        same_model = config.agents[0].model == config.agents[1].model
        self.agents = [
            DialogueAgent(agent, complete, config.end_conversation_tool, same_model)
            for agent in config.agents
        ]
        self.agents[0].messages.append({"role": "user", "content": config.initial_message})
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        self.output_path = (
            Path(output_path)
            if output_path
            else (config.output_dir / f"{timestamp}-{uuid4().hex[:8]}.json")
        )
        self.on_turn = on_turn
        self.publisher = None
        if config.sync_to_blob:
            if os.getenv("MIRROR_STORAGE_URL") and os.getenv("MIRROR_WRITE_TOKEN"):
                self.publisher = VpsPublisher()
            elif os.getenv("BLOB_READ_WRITE_TOKEN"):
                self.publisher = BlobPublisher()
        models = [agent.model.split("/", 1)[-1] for agent in config.agents]
        identity = "aware of same model" if same_model else "different models"
        ending = "can end conversation" if config.end_conversation_tool else "end tool off"
        title = config.title or f"{' vs '.join(dict.fromkeys(models))} · {identity} · {ending}"
        self.result: dict[str, Any] = {
            "title": title,
            "schema_version": 2,
            "status": "pending",
            "config": config.model_dump(mode="json"),
            "started_at": None,
            "finished_at": None,
            "api_calls": 0,
            "turns": [],
            "histories": {agent.config.name: agent.messages for agent in self.agents},
        }

        if self.publisher:
            self.result["sharing"] = {"id": self.publisher.run_id, "url": self.publisher.url}

    def save(self) -> None:
        temporary = self.output_path.with_suffix(self.output_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(self.output_path)
        if self.publisher:
            self.publisher.publish(self.result)

    def step(self) -> None:
        index = len(self.result["turns"]) % 2
        agent, partner = self.agents[index], self.agents[1 - index]
        turn = {
            "turn": len(self.result["turns"]) + 1,
            "agent": agent.config.name,
            "model": agent.config.model,
            "status": "reasoning",
            "content": None,
            "reasoning": "",
            "elapsed_seconds": 0,
            "steps": [],
            "tool_calls": [],
        }
        self.result["turns"].append(turn)
        while True:
            self.result["api_calls"] += 1
            reply = agent.query(self.config.end_conversation_tool, self.config.timeout)
            turn["steps"].append(reply)
            turn["elapsed_seconds"] += reply["elapsed_seconds"]
            thoughts = [reply.get("reasoning"), reply.get("content")]
            turn["reasoning"] = "\n\n".join(
                [turn["reasoning"]] + [text for text in thoughts if isinstance(text, str) and text]
            ).strip()
            self.save()
            if reply["finish_reason"] not in {"stop", "tool_calls"}:
                turn["status"] = (
                    "blocked" if reply["finish_reason"] == "content_filter" else "incomplete"
                )
                raise ProtocolError(f"Incomplete or blocked response: {reply['finish_reason']!r}")
            calls = reply["tool_calls"]
            assistant_message = {"role": "assistant", "content": reply["content"]}
            if reply.get("thinking_blocks"):
                assistant_message["thinking_blocks"] = reply["thinking_blocks"]
            if not calls:
                if reply["finish_reason"] == "tool_calls" or not any(thoughts):
                    raise ProtocolError("Expected reasoning or a final/end tool call")
                assistant_message["content"] = reply["content"] or ""
                agent.messages.append(assistant_message)
                agent.messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous text was not sent to the other participant. "
                            "To deliver your reply, call final with the complete message "
                            "in its message argument."
                        ),
                    }
                )
                continue
            name, value = self._action(calls)
            turn["tool_calls"] = calls
            assistant_message["tool_calls"] = calls
            agent.messages.append(assistant_message)
            if name == "end_conversation":
                turn["status"] = "end_conversation"
                self.result.update(
                    status="end_conversation", ended_by=agent.config.name, reason=value
                )
            else:
                turn.update(status="final", content=value)
                agent.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": calls[0]["id"],
                        "content": "Final message delivered to the other participant.",
                    }
                )
                partner.messages.append({"role": "user", "content": value})
            if self.on_turn:
                self.on_turn(turn)
            return

    def _action(self, calls: list[dict]) -> tuple[str, str]:
        if len(calls) != 1:
            raise ProtocolError("Expected exactly one final or end_conversation call")
        call = calls[0]
        function = call.get("function", {})
        name = function.get("name")
        if call.get("type") != "function" or name not in {"final", "end_conversation"}:
            raise ProtocolError("Only final and end_conversation are supported")
        if not isinstance(call.get("id"), str) or not call["id"]:
            raise ProtocolError("Tool calls require an id")
        if name == "end_conversation" and not self.config.end_conversation_tool:
            raise ProtocolError("The end_conversation tool is disabled")
        try:
            arguments = json.loads(function["arguments"])
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ProtocolError("Tool arguments must be valid JSON") from exc
        key = "message" if name == "final" else "reason"
        if (
            not isinstance(arguments, dict)
            or set(arguments) != {key}
            or not isinstance(arguments[key], str)
        ):
            raise ProtocolError(f"{name} requires only a string {key}")
        return name, arguments[key]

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
            if self.result["turns"]:
                steps = self.result["turns"][-1]["steps"]
                if steps and steps[-1].get("provider_details"):
                    self.result["error"]["provider_details"] = steps[-1]["provider_details"]
            raise
        finally:
            self.result["finished_at"] = datetime.now(UTC).isoformat()
            self.save()
        return self.result
