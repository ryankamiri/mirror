import json
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from mirror.viewer import TraceServer, list_runs, read_run, render_run


def trace():
    return {
        "status": "max_turns",
        "config": {"agents": [{"name": "a", "model": "test-a"}, {"name": "b", "model": "test-b"}]},
        "turns": [{"content": "**Final** <script>alert(1)</script>", "reasoning": "A thought."}],
    }


def test_recursive_runs_skip_invalid_files_and_outside_symlinks(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "trace.json").write_text(json.dumps(trace()))
    (tmp_path / "bad.json").write_text("{")
    (tmp_path / "other.json").write_text("[]")
    (tmp_path / "outside.json").symlink_to("/etc/passwd")
    result = list_runs(tmp_path)
    assert [run["id"] for run in result["runs"]] == ["nested/trace.json"]
    assert set(result["unreadable"]) == {"bad.json", "other.json", "outside.json"}
    with pytest.raises(ValueError):
        read_run(tmp_path, "../outside.json")


def test_markdown_escapes_html_and_disallows_javascript_links():
    data = trace()
    data["turns"][0]["reasoning"] = "[click](javascript:alert(1))"
    result = render_run(data)["turns"][0]
    assert "<strong>Final</strong>" in result["content_html"]
    assert "<script>" not in result["content_html"]
    assert 'href="javascript:' not in result["reasoning_html"]


def test_http_server_reads_new_and_updated_runs(tmp_path):
    server = TraceServer(("127.0.0.1", 0), tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:

        def get(path):
            with urlopen(base + path) as response:
                return json.load(response)

        assert get("/api/runs")["runs"] == []
        (tmp_path / "run.json").write_text(json.dumps(trace()))
        assert get("/api/runs")["runs"][0]["turns"] == 1
        assert "<strong>Final</strong>" in get("/api/run?id=run.json")["turns"][0]["content_html"]
        updated = trace()
        updated["turns"].append({"content": "New turn"})
        (tmp_path / "run.json").write_text(json.dumps(updated))
        assert get("/api/runs")["runs"][0]["turns"] == 2
        with pytest.raises(HTTPError) as error:
            get("/api/run?id=../pyproject.toml")
        assert error.value.code == 400
        assert len(get("/api/demos")) == 2
        with urlopen(base) as response:
            assert b"Conversation messages" in response.read()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
