"""Exercise the real LiteLLM -> OpenAI client against a local HTTP stub."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mirror.config import ConversationConfig
from mirror.runner import ConversationRunner


@pytest.mark.parametrize("end_tool", [False, True])
def test_real_completion_transport_relay_and_terminal_tool(tmp_path, monkeypatch, end_tool):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            final = len(requests) == 2 and end_tool
            message = {
                "role": "assistant",
                "content": None,
                "reasoning_content": "must never reach the other model",
                "tool_calls": [
                    {
                        "id": f"call_{len(requests)}",
                        "type": "function",
                        "function": {
                            "name": "end_conversation" if final else "final",
                            "arguments": json.dumps(
                                {"reason": "done"}
                                if final
                                else {"message": "reply from local server"}
                            ),
                        },
                    }
                ],
            }
            payload = json.dumps(
                {
                    "id": f"chatcmpl-local-{len(requests)}",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    monkeypatch.setenv("MIRROR_LOCAL_TEST_KEY", "local-only-test-key")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = ConversationConfig(
            agents=[
                {
                    "name": name,
                    "model": "openai/gpt-4o-mini",
                    "api_key_env": "MIRROR_LOCAL_TEST_KEY",
                    "model_kwargs": {"api_base": f"http://127.0.0.1:{server.server_port}/v1"},
                }
                for name in ("a", "b")
            ],
            max_turns=2,
            sync_to_blob=False,
            end_conversation_tool=end_tool,
            output_dir=tmp_path,
        )
        result = ConversationRunner(cfg).run()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert len(requests) == 2
    assert all(path == "/v1/chat/completions" for path, _ in requests)
    assert requests[1][1]["messages"][-1] == {"role": "user", "content": "reply from local server"}
    assert "must never reach" not in json.dumps(requests)
    assert result["status"] == ("end_conversation" if end_tool else "max_turns")
    for _, body in requests:
        if end_tool:
            assert [tool["function"]["name"] for tool in body["tools"]] == [
                "final",
                "end_conversation",
            ]
        else:
            assert [tool["function"]["name"] for tool in body["tools"]] == ["final"]


def test_anthropic_transport_retains_actual_refusal_metadata(tmp_path, monkeypatch):
    from mirror.runner import ProtocolError

    details = {"category": "test_category", "explanation": "Test provider refusal"}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            payload = json.dumps(
                {
                    "id": "msg-test-refusal",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-opus-5-5",
                    "content": [],
                    "stop_reason": "refusal",
                    "stop_sequence": None,
                    "stop_details": details,
                    "usage": {"input_tokens": 10, "output_tokens": 0},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    monkeypatch.setenv("MIRROR_ANT_TEST_KEY", "local-test-key")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = ConversationConfig(
            agents=[
                {
                    "name": name,
                    "model": "anthropic/claude-opus-5-5",
                    "api_key_env": "MIRROR_ANT_TEST_KEY",
                    "model_kwargs": {
                        "api_base": f"http://127.0.0.1:{server.server_port}",
                        "reasoning_effort": "medium",
                        "max_tokens": 8192,
                    },
                }
                for name in ("a", "b")
            ],
            max_turns=1,
            sync_to_blob=False,
            end_conversation_tool=False,
            output_dir=tmp_path,
        )
        runner = ConversationRunner(cfg)
        with pytest.raises(ProtocolError):
            runner.run()
        saved = json.loads(runner.output_path.read_text())
        diagnostic = saved["turns"][0]["steps"][0]["provider_details"]
        assert diagnostic["stop_reason"] == "refusal"
        assert diagnostic["stop_details"] == details
        assert diagnostic["refusal"] == "Test provider refusal"
        assert saved["error"]["provider_details"] == diagnostic
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
