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


def test_two_independent_histories_relay_exact_content_only(tmp_path):
    complete = FakeCompletion(
        response(
            " A's exact reply\n", reasoning_content="PRIVATE-A", provider_specific_fields={"x": 1}
        ),
        response("B's reply", reasoning_content="PRIVATE-B"),
        response("A again"),
        response("B again"),
    )
    runner = ConversationRunner(config(tmp_path, end_conversation_tool=False), complete=complete)
    result = runner.run()
    calls = complete.calls
    assert [call["model"] for call in calls] == [
        "openai/test-a",
        "openai/test-b",
        "openai/test-a",
        "openai/test-b",
    ]
    assert calls[0]["messages"][1:] == [{"role": "user", "content": "seed"}]
    assert calls[1]["messages"][1:] == [{"role": "user", "content": " A's exact reply\n"}]
    assert calls[2]["messages"][1:] == [
        {"role": "user", "content": "seed"},
        {"role": "assistant", "content": " A's exact reply\n"},
        {"role": "user", "content": "B's reply"},
    ]
    assert calls[3]["messages"][1:] == [
        {"role": "user", "content": " A's exact reply\n"},
        {"role": "assistant", "content": "B's reply"},
        {"role": "user", "content": "A again"},
    ]
    assert result["status"] == "max_turns"
    assert result["api_calls"] == 4
    assert "PRIVATE" not in json.dumps(result)
    assert "provider_specific_fields" not in json.dumps(result)
    assert json.loads(runner.output_path.read_text()) == result
    for call in calls:
        assert "tools" not in call and "tool_choice" not in call
        assert call["stream"] is False and call["n"] == 1 and call["num_retries"] == 0


@pytest.mark.parametrize("turn", [1, 2, 3])
def test_either_participant_can_end_without_an_extra_call(tmp_path, turn):
    complete = FakeCompletion(
        *[response(f"reply {i}") for i in range(turn - 1)],
        response(None, calls=[end_call()], finish="tool_calls"),
    )
    runner = ConversationRunner(config(tmp_path), complete=complete)
    result = runner.run()
    assert result["status"] == "end_conversation"
    assert result["api_calls"] == len(complete.calls) == turn
    assert result["ended_by"] == ("a" if turn % 2 else "b")
    assert result["reason"] == "Finished."
    for call in complete.calls:
        assert [tool["function"]["name"] for tool in call["tools"]] == ["end_conversation"]
        assert call["tool_choice"] == "auto"


def test_terminal_reply_is_not_forwarded_even_if_it_has_text(tmp_path):
    complete = FakeCompletion(response("Goodbye", calls=[end_call()], finish="tool_calls"))
    runner = ConversationRunner(config(tmp_path), complete=complete)
    runner.run()
    assert runner.agents[1].messages == [
        {"role": "system", "content": runner.config.agents[1].system_prompt}
    ]
    assert runner.result["turns"][0]["content"] == "Goodbye"


@pytest.mark.parametrize("content", ["", "  \n ", "🌀"])
def test_blank_and_symbol_replies_are_relayed_without_becoming_stop_signals(tmp_path, content):
    complete = FakeCompletion(response(content), response("received"))
    runner = ConversationRunner(config(tmp_path, max_turns=2), complete=complete)
    assert runner.run()["status"] == "max_turns"
    assert complete.calls[1]["messages"][-1] == {"role": "user", "content": content}


@pytest.mark.parametrize(
    "calls, enabled",
    [
        ([end_call()], False),
        ([end_call(name="bash")], True),
        ([end_call(arguments="{")], True),
        ([end_call(arguments='{"reason": 5}')], True),
        ([end_call(arguments='{"reason": "x", "extra": 1}')], True),
        ([end_call(arguments="[]")], True),
        ([end_call(), end_call()], True),
    ],
)
def test_unexpected_or_malformed_tools_stop_without_dispatch_or_retry(tmp_path, calls, enabled):
    complete = FakeCompletion(response(None, calls=calls, finish="tool_calls"))
    runner = ConversationRunner(config(tmp_path, end_conversation_tool=enabled), complete=complete)
    with pytest.raises(ProtocolError):
        runner.run()
    assert len(complete.calls) == 1
    saved = json.loads(runner.output_path.read_text())
    assert saved["status"] == "error" and saved["finished_at"]
    assert saved["turns"][0]["tool_calls"] == calls
    assert len(runner.agents[1].messages) == 1


@pytest.mark.parametrize(
    "content, finish",
    [
        ("truncated text", "length"),
        (None, "content_filter"),
        (None, "stop"),
        ("unexpected", "tool_calls"),
    ],
)
def test_incomplete_responses_are_saved_without_relaying_them(tmp_path, content, finish):
    complete = FakeCompletion(response(content, finish=finish))
    runner = ConversationRunner(config(tmp_path), complete=complete)
    with pytest.raises(ProtocolError):
        runner.run()
    assert runner.result["status"] == "error"
    assert len(runner.agents[1].messages) == 1
    assert json.loads(runner.output_path.read_text())["turns"][0]["finish_reason"] == finish


@pytest.mark.parametrize(
    "error, status",
    [
        (RuntimeError("provider unavailable"), "error"),
        (KeyboardInterrupt(), "interrupted"),
    ],
)
def test_partial_trajectory_survives_provider_failure_and_interrupt(tmp_path, error, status):
    complete = FakeCompletion(response("first reply"), error)
    runner = ConversationRunner(config(tmp_path), complete=complete)
    with pytest.raises(type(error)):
        runner.run()
    saved = json.loads(runner.output_path.read_text())
    assert saved["status"] == status
    assert saved["api_calls"] == 2
    assert len(saved["turns"]) == 1
    assert saved["histories"]["b"][-1] == {"role": "user", "content": "first reply"}


def test_existing_output_is_not_overwritten_or_charged(tmp_path):
    path = tmp_path / "existing.json"
    path.write_text("old result")
    complete = FakeCompletion()
    runner = ConversationRunner(config(tmp_path), complete=complete, output_path=path)
    with pytest.raises(FileExistsError):
        runner.run()
    assert path.read_text() == "old result"
    assert not complete.calls


def test_terminal_call_at_the_limit_wins_over_max_turns(tmp_path):
    complete = FakeCompletion(response(None, calls=[end_call()], finish="tool_calls"))
    runner = ConversationRunner(config(tmp_path, max_turns=1), complete=complete)
    assert runner.run()["status"] == "end_conversation"


def test_sdk_model_response_is_supported_without_an_api_request(tmp_path):
    from litellm import ModelResponse

    sdk_response = ModelResponse(**response("SDK reply"))
    complete = FakeCompletion(sdk_response)
    runner = ConversationRunner(config(tmp_path, max_turns=1), complete=complete)
    assert runner.run()["turns"][0]["content"] == "SDK reply"


def test_explicit_api_key_env_is_resolved_but_not_written_to_trajectory(tmp_path, monkeypatch):
    monkeypatch.setenv("MIRROR_TEST_KEY", "secret-test-key")
    cfg = config(tmp_path, max_turns=1)
    cfg.agents[0].api_key_env = "MIRROR_TEST_KEY"
    complete = FakeCompletion(response("reply"))
    runner = ConversationRunner(cfg, complete=complete)
    runner.run()
    assert complete.calls[0]["api_key"] == "secret-test-key"
    assert "secret-test-key" not in runner.output_path.read_text()
