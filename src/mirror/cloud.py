"""Automatic, credential-free trace exports to the connected private Blob store."""

import hashlib
import json
import logging
import os
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from vercel.blob.sync import put_blob

logger = logging.getLogger(__name__)


def shared_trace(trace: dict) -> dict:
    config = trace["config"]
    agents = []
    for agent in config["agents"]:
        params = agent.get("model_kwargs", {})
        agents.append(
            {
                "name": agent["name"],
                "model": agent["model"],
                "model_kwargs": {
                    key: params[key] for key in ("reasoning_effort", "thinking") if key in params
                },
            }
        )
    data = {
        key: trace[key]
        for key in (
            "schema_version",
            "title",
            "status",
            "started_at",
            "finished_at",
            "api_calls",
            "ended_by",
            "reason",
        )
        if key in trace
    }
    data["config"] = {
        key: config[key]
        for key in (
            "initial_message",
            "max_turns",
            "end_conversation_tool",
        )
        if key in config
    }
    data["config"]["agents"] = agents
    step_keys = {
        "content",
        "reasoning",
        "reasoning_content",
        "elapsed_seconds",
        "tool_calls",
        "finish_reason",
        "usage",
        "provider_details",
    }
    data["turns"] = []
    for turn in trace["turns"]:
        clean = {
            key: value
            for key, value in turn.items()
            if key in step_keys | {"turn", "agent", "model", "status"}
        }
        if "steps" in turn:
            clean["steps"] = [
                {key: value for key, value in step.items() if key in step_keys}
                for step in turn["steps"]
            ]
        data["turns"].append(clean)
    return data


class BlobPublisher:
    def __init__(self, upload=put_blob, run_id=None):
        self.upload = upload
        self.run_id = run_id or uuid4().hex
        site = os.getenv("MIRROR_SITE_URL", "").rstrip("/")
        self.url = f"{site}/runs/{self.run_id}"
        self.last_attempt = float("-inf")
        self.last_digest = None
        self.uploaded = False

    def publish(self, trace: dict) -> bool:
        data = json.dumps(shared_trace(trace), ensure_ascii=False).encode()
        digest = hashlib.sha256(data).hexdigest()
        if digest == self.last_digest:
            return True
        finished = trace["status"] != "running"
        final_turn = trace["turns"] and trace["turns"][-1].get("status") == "final"
        now = time.monotonic()
        if not finished and not final_turn and now - self.last_attempt < 5:
            return False
        self.last_attempt = now
        try:
            self.upload(
                f"runs/{self.run_id}.json",
                data,
                access="private",
                add_random_suffix=False,
                allow_overwrite=self.uploaded,
                content_type="application/json",
                cache_control_max_age=60,
            )
        except Exception as exc:
            # Keep the local trace and avoid leaking SDK errors that may contain credentials.
            logger.warning("Blob sync failed (%s); local trace is preserved", type(exc).__name__)
            return False
        self.last_digest = digest
        self.uploaded = True
        return True


class VpsPublisher(BlobPublisher):
    def __init__(self, run_id=None):
        self.endpoint = os.environ["MIRROR_STORAGE_URL"].rstrip("/")
        self.token = os.environ["MIRROR_WRITE_TOKEN"]
        if not self.endpoint.startswith("https://"):
            raise ValueError("MIRROR_STORAGE_URL must use HTTPS")
        super().__init__(self.upload_trace, run_id)

    def upload_trace(self, pathname, body, **options):
        request = Request(
            f"{self.endpoint}/{pathname.removesuffix('.json')}",
            data=body,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method="PUT",
        )
        with urlopen(request, timeout=20) as response:
            if response.status != 200:
                raise RuntimeError("Storage upload failed")
