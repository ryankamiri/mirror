"""Installation and native lifecycle registration, scoped to relay-launched sessions."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mirror.relay.store import RelayError, uid

REPO = Path(__file__).resolve().parents[3]


def command_path():
    return str(Path(sys.executable).parent / "mirror-chat")


def write_json(path, data):
    path = Path(path)
    temp = path.with_suffix(".tmp-" + uid())
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.chmod(0o600)
    temp.replace(path)


def hook(store, payload):
    launch = os.environ.get("MIRROR_CHAT_LAUNCH_ID")
    if not launch:
        return {}
    session = payload.get("session_id")
    event = payload.get("hook_event_name")
    if not session:
        raise RelayError("Hook did not provide a native session ID")
    manifest_path = store.root / "launches" / f"{launch}.json"
    if event == "SessionStart":
        write_json(
            manifest_path,
            {
                "session": session,
                "launch": launch,
                "cwd": payload.get("cwd"),
                "transcript": payload.get("transcript_path"),
                "updated": time.time(),
            },
        )
        env_file = os.environ.get("CLAUDE_ENV_FILE")
        if env_file:
            with open(env_file, "a") as stream:
                stream.write(f"\nexport MIRROR_CHAT_SESSION_ID={shlex.quote(session)}\n")
                stream.write(f"export MIRROR_CHAT_HOME={shlex.quote(str(store.root))}\n")
                stream.write('export PATH="' + str(Path(command_path()).parent) + ':$PATH"\n')
    with store.transaction():
        try:
            signal = store.get("signal", session)
        except RelayError:
            signal = {"generation": 0}
        if event == "Stop":
            signal["generation"] += 1
            signal["status"] = "idle"
        elif event in ("UserPromptSubmit", "ChannelMessage"):
            signal["status"] = "busy"
        elif event == "SessionStart":
            signal["status"] = "idle"
        elif event == "SessionEnd":
            signal["status"] = "disconnected"
        signal.update(session=session, launch=launch, updated=time.time())
        store.put("signal", session, signal)
    if event == "SessionStart":
        return {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": (
                    "Mirror relay is available. Use the mirror-agent-relay skill when explicitly "
                    "starting or receiving a relay discussion. Do not start one merely on launch."
                ),
            }
        }
    return {}


def install(store):
    source = REPO / "skills" / "mirror-agent-relay"
    if not source.is_dir():
        raise RelayError(f"Cannot find canonical skill: {source}")
    installed = []
    for target in (
        Path.home() / ".codex/skills/mirror-agent-relay",
        Path.home() / ".claude/skills/mirror-agent-relay",
    ):
        marker = target / ".mirror-managed"
        if target.exists() and not marker.exists():
            raise RelayError(f"Refusing to overwrite an unmanaged skill: {target}")
        if target.exists():
            shutil.copytree(target, store.root / "backups" / (target.parent.parent.name + uid()))
        shutil.copytree(source, target, dirs_exist_ok=True)
        marker.write_text("Managed by mirror-chat install\n")
        installed.append(str(target))
    executable = command_path()
    config_path = store.root / "config.yaml"
    if not config_path.exists():
        config_path.write_text(
            "schema_version: 1\ndefaults:\n  max_handoffs: null\n  max_elapsed_seconds: null\n"
            "  enabled_actions:\n    - core.handoff.v1\n"
            "    - core.ask-human.v1\n    - core.done.v1\nactions: {}\n"
        )
        config_path.chmod(0o600)
    hook_command = shlex.join([executable, "--home", str(store.root), "hook"])
    settings = {
        "hooks": {
            name: [{"hooks": [{"type": "command", "command": hook_command, "timeout": 10}]}]
            for name in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")
        }
    }
    write_json(store.root / "claude-settings.json", settings)
    node = shutil.which("node")
    if not node:
        raise RelayError("Node is required for the Claude Channel")
    channel = REPO / "relay" / "channel.mjs"
    write_json(
        store.root / "claude-mcp.json",
        {
            "mcpServers": {
                "mirror": {
                    "command": node,
                    "args": [str(channel)],
                    "env": {"MIRROR_CHAT_HOME": str(store.root), "MIRROR_CHAT_BIN": executable},
                }
            }
        },
    )
    return {
        "skills": installed,
        "state": str(store.root),
        "claude_settings": str(store.root / "claude-settings.json"),
    }


def launch(store, resume=None, model=None, extra=None):
    if not (store.root / "claude-mcp.json").exists():
        raise RelayError("Run mirror-chat install first")
    env = dict(os.environ, MIRROR_CHAT_HOME=str(store.root), MIRROR_CHAT_LAUNCH_ID=uid())
    cmd = [
        shutil.which("claude") or "claude",
        "--settings",
        str(store.root / "claude-settings.json"),
        "--mcp-config",
        str(store.root / "claude-mcp.json"),
        "--dangerously-load-development-channels",
        "server:mirror",
    ]
    if resume:
        cmd += ["--resume", resume]
    if model:
        cmd += ["--model", model]
    cmd += extra or []
    os.execvpe(cmd[0], cmd, env)


def start_service(store):
    """A user LaunchAgent on macOS, explicit foreground serve on other systems."""
    if sys.platform != "darwin":
        raise RelayError("Use mirror-chat serve under your service manager on this platform")
    import plistlib

    path = Path.home() / "Library/LaunchAgents/org.mirror.chat.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "Label": "org.mirror.chat",
        "ProgramArguments": [command_path(), "--home", str(store.root), "serve"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(store.root / "logs/service.out.log"),
        "StandardErrorPath": str(store.root / "logs/service.err.log"),
    }
    if path.exists():
        shutil.copy2(path, store.root / "backups" / ("service-" + uid() + ".plist"))
    path.write_bytes(plistlib.dumps(config))
    path.chmod(0o600)
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", domain, str(path)], capture_output=True)
    result = subprocess.run(
        ["launchctl", "bootstrap", domain, str(path)], capture_output=True, text=True
    )
    if result.returncode:
        raise RelayError(result.stderr)
    return {"service": "org.mirror.chat", "plist": str(path)}


def stop_service(store, uninstall=False):
    path = Path.home() / "Library/LaunchAgents/org.mirror.chat.plist"
    result = subprocess.run(
        ["launchctl", "bootout", f"gui/{os.getuid()}", str(path)], capture_output=True, text=True
    )
    if uninstall and path.exists():
        path.rename(store.root / "backups" / ("uninstalled-service-" + uid() + ".plist"))
    return {
        "stopped": result.returncode == 0,
        "uninstalled": uninstall,
        "detail": result.stderr.strip(),
    }
