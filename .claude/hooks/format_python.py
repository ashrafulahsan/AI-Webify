"""PostToolUse hook: format a Python file Claude Code just wrote or edited.

Reads the hook payload from stdin, and for a `.py` file inside the project
(outside `.venv`) runs `ruff check --fix` and `black` with the interpreter
running this script - the project's venv. Lint problems ruff cannot fix are
passed back to Claude as context rather than blocking the edit.

Never fails the tool call: a formatter that is missing or blocked (Smart App
Control) only skips formatting.
"""

import json
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SKIPPED = {".venv", "venv", ".git", "__pycache__"}


def _target() -> Path | None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return None
    tool_input = payload.get("tool_input") or {}
    tool_response = payload.get("tool_response") or {}
    raw = tool_input.get("file_path") or tool_response.get("filePath")
    if not raw:
        return None

    path = Path(raw).resolve()
    if path.suffix != ".py" or not path.is_file():
        return None
    try:
        relative = path.relative_to(PROJECT)
    except ValueError:
        return None
    if SKIPPED.intersection(relative.parts):
        return None
    return path


def _run(*args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            [sys.executable, "-m", *args],
            cwd=PROJECT,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def main() -> None:
    path = _target()
    if path is None:
        return

    lint = _run("ruff", "check", "--fix", "--quiet", str(path))
    _run("black", "--quiet", str(path))

    if lint is not None and lint.returncode != 0 and lint.stdout.strip():
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": (
                            f"ruff found problems it could not fix in {path.name}:\n"
                            + lint.stdout.strip()
                        ),
                    }
                }
            )
        )


if __name__ == "__main__":
    main()
