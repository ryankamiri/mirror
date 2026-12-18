"""Portable executable discovery and packaged resources."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from mirror.relay.store import RelayError

ASSETS = Path(__file__).resolve().parent / "assets"


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def command_path():
    candidate = Path(sys.executable).parent / "mirror-chat"
    if candidate.is_file():
        return str(candidate)

    return executable("mirror-chat")


def executable(name, configured=None):
    candidate = str(Path(configured).expanduser()) if configured else shutil.which(name)
    if not candidate:
        raise RelayError(f"Cannot find {name}; install it or configure its executable")
    resolved = shutil.which(candidate)
    if not resolved:
        raise RelayError(f"Executable does not exist or is not executable: {candidate}")

    return str(Path(resolved).absolute())


def supports_queue(candidate):
    try:
        result = subprocess.run(
            [candidate, "queue", "--help"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return False

    return result.returncode == 0 and "--thread" in result.stdout and "--message" in result.stdout


def codex_executable(configured=None):
    if configured:
        candidate = executable("codex", configured)
        if not supports_queue(candidate):
            raise RelayError("Configured Codex must support queue --thread --message")

        return candidate

    candidates = [shutil.which("codex")]
    for app in (Path("/Applications/ChatGPT.app"), Path.home() / "Applications/ChatGPT.app"):
        candidates.append(str(app / "Contents/Resources/codex-cli/bin/codex"))
    for candidate in dict.fromkeys(candidates):
        if candidate and supports_queue(candidate):
            return str(Path(candidate).absolute())

    raise RelayError("No compatible Codex found; configure adapters.codex.executable")


def node_executable(configured=None):
    candidate = executable("node", configured)
    result = subprocess.run([candidate, "--version"], capture_output=True, text=True, timeout=10)
    try:
        version = tuple(int(part) for part in result.stdout.strip().lstrip("v").split(".")[:3])
    except ValueError as exc:
        raise RelayError("Cannot determine Node.js version") from exc
    if version < (22, 18, 0):
        raise RelayError("Claude Channel requires Node.js 22.18+ (24 LTS recommended)")

    return candidate
