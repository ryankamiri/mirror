import copy
import json

import pytest

from mirror.config import ConversationConfig
from mirror.runner import ConversationRunner, ProtocolError


def config(tmp_path, **overrides):
    return ConversationConfig.model_validate(
        {
            "agents": [
                {"name": "a", "model": "openai/test-a"},
                {"name": "b", "model": "openai/test-b"},
            ],
            "initial_message": "seed",
            "sync_to_blob": False,
            "max_turns": 4,
            "output_dir": str(tmp_path),
            **overrides,
        }
    )


def response(content="reply", calls=None, finish="stop", **message_fields):
    return {
        "id": "test-response",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": calls,
                    **message_fields,
                },
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


def end_call(name="end_conversation", arguments='{"reason": "Finished."}'):
    return {"id": "call_1", "type": "function", "function": {"name": name, "arguments": arguments}}


class FakeCompletion:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        reply = next(self.replies)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def final_reply(message, reasoning=None):
    return response(
        None,
        calls=[end_call("final", json.dumps({"message": message}))],
        finish="tool_calls",
        reasoning_content=reasoning,
    )


def test_reasoning_steps_stay_with_the_speaker_until_final(tmp_path):
    complete = FakeCompletion(
        response("private draft", reasoning_content="native thinking"),
        final_reply(" A's exact reply\n", "more private thinking"),
        final_reply("B reply"),
        final_reply("A again"),
    )
    runner = ConversationRunner(
        config(tmp_path, max_turns=3, end_conversation_tool=False), complete=complete
    )
    result = runner.run()
    assert [call["model"] for call in complete.calls] == [
        "openai/test-a",
        "openai/test-a",
        "openai/test-b",
        "openai/test-a",
    ]
    assert complete.calls[2]["messages"][1:] == [{"role": "user", "content": " A's exact reply\n"}]
    assert "private draft" not in json.dumps(complete.calls[2]["messages"])
    assert "native thinking" not in json.dumps(complete.calls[2]["messages"])
    assert complete.calls[1]["messages"][-2]["content"] == "private draft"
    assert complete.calls[3]["messages"][-1] == {"role": "user", "content": "B reply"}
    # Prior final tool calls have matching tool results before the next user message.
    messages = complete.calls[3]["messages"]
    assert messages[-2]["role"] == "tool"
    assert messages[-2]["tool_call_id"] == messages[-3]["tool_calls"][0]["id"]
    assert result["api_calls"] == 4 and len(result["turns"]) == 3
    assert len(result["turns"][0]["steps"]) == 2
    assert "private draft" in result["turns"][0]["reasoning"]
    assert result["turns"][0]["content"] == " A's exact reply\n"
    assert result["status"] == "max_turns"
    assert json.loads(runner.output_path.read_text()) == result
    for call in complete.calls:
        assert [tool["function"]["name"] for tool in call["tools"]] == ["final"]
        assert "end_conversation" not in call["messages"][0]["content"]


@pytest.mark.parametrize("turn", [1, 2, 3])
def test_either_participant_can_end_without_an_extra_call(tmp_path, turn):
    complete = FakeCompletion(
        *[final_reply(f"reply {i}") for i in range(turn - 1)],
        response(None, calls=[end_call()], finish="tool_calls"),
    )
    runner = ConversationRunner(config(tmp_path), complete=complete)
    result = runner.run()
    assert result["status"] == "end_conversation"
    assert result["api_calls"] == len(complete.calls) == turn
    assert result["ended_by"] == ("a" if turn % 2 else "b")
    assert result["reason"] == "Finished."
    for call in complete.calls:
        assert [tool["function"]["name"] for tool in call["tools"]] == ["final", "end_conversation"]
        assert "end_conversation" in call["messages"][0]["content"]


@pytest.mark.parametrize("text", ["", "  \n ", "🌀"])
def test_final_message_is_relayed_verbatim(tmp_path, text):
    complete = FakeCompletion(final_reply(text), final_reply("received"))
    runner = ConversationRunner(config(tmp_path, max_turns=2), complete=complete)
    runner.run()
    assert complete.calls[1]["messages"][-1] == {"role": "user", "content": text}


def test_reasoning_steps_are_unlimited_until_final(tmp_path):
    complete = FakeCompletion(
        *[response(f"draft {i}") for i in range(25)],
        final_reply("finished after 25 reasoning steps"),
    )
    runner = ConversationRunner(config(tmp_path, max_turns=1), complete=complete)
    result = runner.run()
    assert result["status"] == "max_turns"
    assert result["api_calls"] == 26 and len(result["turns"]) == 1
    assert len(result["turns"][0]["steps"]) == 26
    assert result["turns"][0]["content"] == "finished after 25 reasoning steps"
    assert all(call["model"] == "openai/test-a" for call in complete.calls)
    assert runner.agents[1].messages[-1] == {
        "role": "user",
        "content": "finished after 25 reasoning steps",
    }


@pytest.mark.parametrize(
    "call, enabled",
    [
        (end_call(), False),
        (end_call("bash"), True),
        (end_call(arguments="{"), True),
        (end_call(arguments='{"reason": 5}'), True),
        (end_call("final", '{"message": 5}'), True),
        (end_call("final", '{"message":"x", "other":1}'), True),
    ],
)
def test_invalid_calls_stop_without_relay(tmp_path, call, enabled):
    runner = ConversationRunner(
        config(tmp_path, end_conversation_tool=enabled),
        complete=FakeCompletion(response(None, calls=[call], finish="tool_calls")),
    )
    with pytest.raises(ProtocolError):
        runner.run()
    assert runner.result["status"] == "error"
    assert len(runner.agents[1].messages) == 1
    assert len(json.loads(runner.output_path.read_text())["turns"][0]["steps"]) == 1


def test_multiple_tool_calls_are_rejected(tmp_path):
    runner = ConversationRunner(
        config(tmp_path),
        complete=FakeCompletion(
            response(None, calls=[end_call(), end_call()], finish="tool_calls")
        ),
    )
    with pytest.raises(ProtocolError):
        runner.run()


@pytest.mark.parametrize("finish", ["length", "content_filter"])
def test_incomplete_responses_are_not_relayed(tmp_path, finish):
    runner = ConversationRunner(
        config(tmp_path), complete=FakeCompletion(response("partial", finish=finish))
    )
    with pytest.raises(ProtocolError):
        runner.run()
    assert len(runner.agents[1].messages) == 1


@pytest.mark.parametrize(
    "error, status",
    [(RuntimeError("provider unavailable"), "error"), (KeyboardInterrupt(), "interrupted")],
)
def test_partial_reasoning_survives_failures(tmp_path, error, status):
    runner = ConversationRunner(config(tmp_path), complete=FakeCompletion(response("draft"), error))
    with pytest.raises(type(error)):
        runner.run()
    saved = json.loads(runner.output_path.read_text())
    assert saved["status"] == status
    assert saved["api_calls"] == 2
    assert saved["turns"][0]["steps"][0]["content"] == "draft"
    assert len(runner.agents[1].messages) == 1


def test_existing_output_is_not_overwritten(tmp_path):
    path = tmp_path / "existing.json"
    path.write_text("old result")
    runner = ConversationRunner(config(tmp_path), complete=FakeCompletion(), output_path=path)
    with pytest.raises(FileExistsError):
        runner.run()
    assert path.read_text() == "old result"


def test_sdk_response_support_and_ending_at_turn_limit(tmp_path):
    from litellm import ModelResponse

    sdk_reply = ModelResponse(**response(None, calls=[end_call()], finish="tool_calls"))
    runner = ConversationRunner(config(tmp_path, max_turns=1), complete=FakeCompletion(sdk_reply))
    assert runner.run()["status"] == "end_conversation"


def test_api_key_env_is_not_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("MIRROR_TEST_KEY", "secret-test-key")
    cfg = config(tmp_path, max_turns=1)
    cfg.agents[0].api_key_env = "MIRROR_TEST_KEY"
    complete = FakeCompletion(final_reply("reply"))
    runner = ConversationRunner(cfg, complete=complete)
    runner.run()
    assert complete.calls[0]["api_key"] == "secret-test-key"
    assert "secret-test-key" not in runner.output_path.read_text()


def test_connected_runner_saves_locally_then_publishes(tmp_path, monkeypatch):
    monkeypatch.delenv("MIRROR_STORAGE_URL", raising=False)
    monkeypatch.delenv("MIRROR_WRITE_TOKEN", raising=False)
    from mirror.cloud import BlobPublisher

    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "test-token")
    monkeypatch.setenv("MIRROR_SITE_URL", "https://mirror.example")
    snapshots = []
    output = tmp_path / "synced.json"

    def upload(path, body, **kwargs):
        assert output.exists()
        snapshots.append(json.loads(body))

    publisher = BlobPublisher(upload, "connected-run")
    monkeypatch.setattr("mirror.runner.BlobPublisher", lambda: publisher)
    runner = ConversationRunner(
        config(tmp_path, max_turns=1, sync_to_blob=True),
        complete=FakeCompletion(final_reply("Synced final")),
        output_path=output,
    )
    result = runner.run()
    assert result["sharing"]["url"] == "https://mirror.example/runs/connected-run"
    assert snapshots[-1]["status"] == "max_turns"
    assert snapshots[-1]["turns"][0]["content"] == "Synced final"
    assert "histories" not in snapshots[-1]


@pytest.mark.parametrize("effort", ["medium", "high"])
def test_same_model_is_told_it_is_talking_to_itself_regardless_of_reasoning(tmp_path, effort):
    cfg = config(tmp_path)
    cfg.agents[1].model = cfg.agents[0].model
    cfg.agents[0].model_kwargs = {"reasoning_effort": "medium"}
    cfg.agents[1].model_kwargs = {"reasoning_effort": effort}
    runner = ConversationRunner(cfg)
    for agent in runner.agents:
        assert "You are talking to yourself" in agent.messages[0]["content"]
        assert "separate instances of the same model" in agent.messages[0]["content"]


def test_different_models_are_not_told_they_are_the_same(tmp_path):
    runner = ConversationRunner(config(tmp_path))
    assert all("You are talking to yourself" not in a.messages[0]["content"] for a in runner.agents)


def test_run_title_describes_condition_and_can_be_overridden(tmp_path):
    runner = ConversationRunner(config(tmp_path))
    assert runner.result["title"] == "test-a vs test-b · different models · can end conversation"
    cfg = config(tmp_path, end_conversation_tool=False)
    cfg.agents[1].model = cfg.agents[0].model
    assert ConversationRunner(cfg).result["title"] == "test-a · aware of same model · end tool off"
    cfg.title = "aware of same model"
    assert ConversationRunner(cfg).result["title"] == "aware of same model"


def test_signed_thinking_is_preserved_only_in_its_own_history(tmp_path):
    blocks = [{"type": "thinking", "thinking": "private thought", "signature": "signed-block"}]
    reply = final_reply("A reply")
    reply["choices"][0]["message"]["thinking_blocks"] = blocks
    complete = FakeCompletion(reply, final_reply("B reply"), final_reply("A again"))
    runner = ConversationRunner(config(tmp_path, max_turns=3), complete=complete)
    runner.run()
    own_previous = complete.calls[2]["messages"][-3]
    assert own_previous["thinking_blocks"] == blocks
    assert "signed-block" not in json.dumps(complete.calls[1]["messages"])
    assert "private thought" not in json.dumps(complete.calls[1]["messages"])


def test_participants_choose_separate_provider_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-oai-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-ant-key")
    cfg = config(tmp_path, max_turns=2)
    cfg.agents[0].api_key_env = "OPENAI_API_KEY"
    cfg.agents[1].api_key_env = "ANTHROPIC_API_KEY"
    complete = FakeCompletion(final_reply("A"), final_reply("B"))
    runner = ConversationRunner(cfg, complete=complete)
    runner.run()
    assert [call["api_key"] for call in complete.calls] == ["test-oai-key", "test-ant-key"]
    assert "test-oai-key" not in runner.output_path.read_text()
    assert "test-ant-key" not in runner.output_path.read_text()


def test_draft_continuation_requests_delivery_not_internal_reasoning(tmp_path):
    complete = FakeCompletion(response("Draft response"), final_reply("Delivered response"))
    runner = ConversationRunner(config(tmp_path, max_turns=1), complete=complete)
    runner.run()
    system = complete.calls[0]["messages"][0]["content"]
    continuation = complete.calls[1]["messages"][-1]["content"]
    assert "private intermediate reasoning" not in system
    assert "A draft is not required" in system
    assert "Continue reasoning" not in continuation
    assert "call final" in continuation
    assert runner.result["turns"][0]["content"] == "Delivered response"


def test_refusal_details_are_saved_without_relaying_or_retrying(tmp_path):
    details = {
        "stop_reason": "refusal",
        "stop_details": {"category": "test_category", "explanation": "Provider explanation"},
    }
    refused = response(
        None,
        finish="content_filter",
        provider_specific_fields=details,
        refusal="Provider explanation",
    )
    complete = FakeCompletion(refused)
    runner = ConversationRunner(config(tmp_path), complete=complete)
    with pytest.raises(ProtocolError):
        runner.run()
    saved = json.loads(runner.output_path.read_text())
    expected = {**details, "refusal": "Provider explanation"}
    assert saved["turns"][0]["steps"][0]["provider_details"] == expected
    assert saved["error"]["provider_details"] == expected
    assert saved["turns"][0]["status"] == "blocked"
    assert len(complete.calls) == 1
    assert len(runner.agents[1].messages) == 1
