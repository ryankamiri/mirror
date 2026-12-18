"""Installation and native lifecycle registration, scoped to relay-launched sessions."""

import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from mirror.relay.paths import ASSETS, command_path, executable, node_executable
from mirror.relay.settings import Settings, load_settings
from mirror.relay.store import RelayError, uid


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
                prefix = shlex.quote(str(Path(command_path()).parent))
                stream.write(f'export PATH={prefix}:"$PATH"\n')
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


def prepare_channel(store, settings):
    node = node_executable(settings.installation.node)
    npm = executable("npm", settings.installation.npm)
    destination = store.root / "channel"
    destination.mkdir(exist_ok=True, mode=0o700)
    lock = ASSETS / "package-lock.json"
    installed_lock = destination / "package-lock.json"
    needs_dependencies = (
        not installed_lock.exists()
        or installed_lock.read_bytes() != lock.read_bytes()
        or not (destination / "node_modules/@modelcontextprotocol/sdk").is_dir()
    )
    if needs_dependencies:
        with TemporaryDirectory(prefix="channel-setup-", dir=store.root) as staging:
            staging = Path(staging)
            for name in ("package.json", "package-lock.json", "channel.ts"):
                shutil.copy2(ASSETS / name, staging / name)
            env = dict(os.environ)
            env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
            result = subprocess.run(
                [npm, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"],
                cwd=staging,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if result.returncode:
                raise RelayError("Channel dependency installation failed: " + result.stderr[-1500:])
            old_modules = destination / "node_modules"
            if old_modules.exists():
                shutil.rmtree(old_modules)
            shutil.move(str(staging / "node_modules"), old_modules)
            for name in ("package.json", "package-lock.json"):
                shutil.copy2(staging / name, destination / name)
    shutil.copy2(ASSETS / "channel.ts", destination / "channel.ts")

    return node, destination / "channel.ts"


def install(store, harness="both"):
    source = ASSETS / "skill"
    if not source.is_dir():
        raise RelayError(f"Cannot find canonical skill: {source}")
    settings = load_settings(store.root)
    targets = []
    if harness in ("both", "codex"):
        home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
        targets.append(
            Path(settings.installation.codex_skills_dir or home / "skills").expanduser()
            / "mirror-agent-relay"
        )
    if harness in ("both", "claude-code"):
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
        targets.append(
            Path(settings.installation.claude_skills_dir or home / "skills").expanduser()
            / "mirror-agent-relay"
        )
    for target in targets:
        if target.exists() and not (target / ".mirror-managed").exists():
            raise RelayError(f"Refusing to overwrite an unmanaged skill: {target}")
    channel = prepare_channel(store, settings) if harness in ("both", "claude-code") else None
    installed = []
    for target in targets:
        marker = target / ".mirror-managed"
        if target.exists():
            shutil.move(str(target), store.root / "backups" / (target.parent.parent.name + uid()))
        shutil.copytree(source, target)
        marker.write_text("Managed by mirror-chat install\n")
        installed.append(str(target))
    binary = command_path()
    config_path = store.root / "config.yaml"
    if not config_path.exists():
        config_path.write_text(yaml.safe_dump(Settings().model_dump(), sort_keys=False))
        config_path.chmod(0o600)
    hook_command = shlex.join([binary, "--home", str(store.root), "hook"])
    settings = {
        "hooks": {
            name: [{"hooks": [{"type": "command", "command": hook_command, "timeout": 10}]}]
            for name in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")
        }
    }
    if channel:
        write_json(store.root / "claude-settings.json", settings)
        node, channel_path = channel
        write_json(
            store.root / "claude-mcp.json",
            {
                "mcpServers": {
                    "mirror": {
                        "command": node,
                        "args": [str(channel_path)],
                        "env": {"MIRROR_CHAT_HOME": str(store.root), "MIRROR_CHAT_BIN": binary},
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
    settings = load_settings(store.root)
    configured = settings.adapters.get("claude-code")
    cmd = [
        executable("claude", configured.executable if configured else None),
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
