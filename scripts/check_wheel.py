"""Verify a wheel installs and bootstraps outside the source checkout."""

import json
import os
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path


def main():
    wheels = list(Path(sys.argv[1]).resolve().glob("mirror_relay-*.whl"))
    if len(wheels) != 1:
        raise SystemExit("Expected one built Relay wheel")
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for required in ("channel.ts", "package-lock.json", "package.json", "skill/SKILL.md"):
            assert "mirror/relay/assets/" + required in names, required
        assert not any("node_modules/" in n for n in names)
    with tempfile.TemporaryDirectory(prefix="relay wheel ") as folder:
        root = Path(folder)
        venv.EnvBuilder(with_pip=True, symlinks=True).create(root / "env")
        binary = root / "env/bin/mirror-chat"
        subprocess.run(
            [str(root / "env/bin/python"), "-m", "pip", "install", str(wheel)],
            check=True,
            capture_output=True,
            text=True,
        )
        home = root / "state"
        home.mkdir()
        config = {
            "installation": {
                "codex_skills_dir": str(root / "codex-skills"),
                "claude_skills_dir": str(root / "claude-skills"),
            }
        }
        (home / "config.yaml").write_text(json.dumps(config))
        env = dict(os.environ, MIRROR_CHAT_HOME=str(home))
        for args in (["install"], ["config"], ["status"], ["doctor"], ["serve", "--once"]):
            result = subprocess.run(
                [str(binary), *args], env=env, cwd=root, check=True, capture_output=True, text=True
            )
            json.loads(result.stdout)
        assert (root / "codex-skills/mirror-agent-relay/SKILL.md").is_file()
        assert (root / "claude-skills/mirror-agent-relay/SKILL.md").is_file()
        mcp = json.loads((home / "claude-mcp.json").read_text())
        channel = Path(mcp["mcpServers"]["mirror"]["args"][0])
        assert channel == home.resolve() / "channel/channel.ts"
        assert channel.is_file()
        subprocess.run(
            [
                str(root / "env/bin/python"),
                "-c",
                "import importlib.util; "
                "assert importlib.util.find_spec('litellm') is None; "
                "assert importlib.util.find_spec('vercel_blob') is None",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        print(
            json.dumps(
                {
                    "passed": True,
                    "wheel": wheel.name,
                    "source_checkout_required": False,
                    "api_model_dependencies_required": False,
                }
            )
        )


if __name__ == "__main__":
    main()
