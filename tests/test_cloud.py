import json
from unittest.mock import Mock

from mirror.cloud import BlobPublisher, shared_trace


def trace():
    return {
        "status": "max_turns",
        "histories": {"a": ["private history"]},
        "config": {
            "agents": [
                {
                    "name": "a",
                    "model": "test",
                    "api_key_env": "KEY",
                    "model_kwargs": {
                        "api_key": "secret",
                        "api_base": "secret-url",
                        "reasoning_effort": "medium",
                    },
                }
            ]
            * 2
        },
        "turns": [
            {
                "content": "reply",
                "reasoning": "thinking",
                "status": "final",
                "steps": [{"content": "draft", "response_id": "private-id"}],
            }
        ],
    }


def test_export_excludes_credentials_and_histories():
    exported = shared_trace(trace())
    text = json.dumps(exported)
    assert "secret" not in text and "histories" not in text and "private-id" not in text
    assert exported["turns"][0]["reasoning"] == "thinking"
    assert exported["config"]["agents"][0]["model_kwargs"] == {"reasoning_effort": "medium"}


def test_uploads_stable_private_path_and_deduplicates(monkeypatch):
    monkeypatch.setenv("MIRROR_SITE_URL", "https://mirror.example")
    upload = Mock()
    publisher = BlobPublisher(upload, "run-id")
    data = trace()
    assert publisher.publish(data)
    assert publisher.publish(data)
    assert upload.call_count == 1
    assert publisher.url == "https://mirror.example/runs/run-id"
    assert upload.call_args.args[0] == "runs/run-id.json"
    assert upload.call_args.kwargs["access"] == "private"
    assert upload.call_args.kwargs["allow_overwrite"] is False
    data["finished_at"] = "later"
    publisher.publish(data)
    assert upload.call_args.kwargs["allow_overwrite"] is True


def test_failure_preserves_local_flow_and_can_retry(caplog):
    upload = Mock(side_effect=[RuntimeError("secret-key"), None])
    publisher = BlobPublisher(upload, "run-id")
    assert not publisher.publish(trace())
    assert "secret-key" not in caplog.text
    assert publisher.publish(trace())


def test_reasoning_sync_is_throttled_but_final_state_flushes(monkeypatch):
    monkeypatch.setattr("mirror.cloud.time.monotonic", lambda: 100)
    upload = Mock()
    publisher = BlobPublisher(upload, "run-id")
    data = trace()
    data["status"] = "running"
    data["turns"][0]["status"] = "reasoning"
    publisher.publish(data)
    data["api_calls"] = 2
    assert not publisher.publish(data)
    data["status"] = "max_turns"
    assert publisher.publish(data)
    assert upload.call_count == 2
