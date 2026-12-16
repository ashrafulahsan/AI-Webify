"""Claude Code hooks: run the tests when Claude has changed the project.

Both subcommands read the hook payload from stdin.

`mark` (PostToolUse on Edit, Write, NotebookEdit, Bash and PowerShell)
    Notes that this session touched the project: an edit to a file inside it,
    or a shell command run in it or naming it. Cheap; never blocks.

`check` (Stop)
    For a marked session, fingerprints the files the tests depend on. If they
    are unchanged since the last run, nothing runs. Otherwise the whole suite
    runs: unit tests first, then integration, which ends with the gate that
    every endpoint has a passing test. A failure blocks Claude from stopping
    and hands it the output, at most MAX_BLOCKS times in a row. A database
    that is down, a timeout or a missing venv is reported but never blocks.

Set WEBIFY_TEST_GATE=off (for example under "env" in
.claude/settings.local.json) to turn the gate off.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / ".claude" / "state"
STATE_FILE = STATE_DIR / "test-gate.json"
LOCK_FILE = STATE_DIR / "test-gate.lock"

#: What the tests depend on. Edits elsewhere (docs, .claude/) run nothing.
WATCHED = (
    "app",
    "tests",
    "alembic",
    "scripts",
    "requirements",
    "alembic.ini",
    "pyproject.toml",
    "sitecustomize.py",
)
SKIPPED_PARTS = {"__pycache__", ".pytest_cache"}

MAX_BLOCKS = 3
#: Below the hook's own timeout in settings.json (900 s), so the hook can
#: still report a timeout instead of being killed.
TEST_TIMEOUT = 840
STALE_LOCK = 30 * 60
SESSION_TTL = 7 * 24 * 3600
OUTPUT_LIMIT = 12_000

#: tests/integration/support.py exits with this when Postgres is unreachable.
DATABASE_UNAVAILABLE_EXIT = 10

FILE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}


# -- State --------------------------------------------------------------


def load_state() -> dict[str, Any]:
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sessions": {}}
    if not isinstance(state, dict) or not isinstance(state.get("sessions"), dict):
        return {"sessions": {}}
    return state


def save_state(state: dict[str, Any]) -> None:
    now = time.time()
    state["sessions"] = {
        key: value
        for key, value in state["sessions"].items()
        if now - value.get("seen", now) < SESSION_TTL
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(temporary, STATE_FILE)


def session_state(state: dict[str, Any], session_id: str) -> dict[str, Any]:
    session = state["sessions"].setdefault(session_id, {"marked": False, "blocks": 0})
    session["seen"] = time.time()
    return session


@contextlib.contextmanager
def run_lock() -> Iterator[bool]:
    """True while this process holds the lock; False if another run does."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if time.time() - LOCK_FILE.stat().st_mtime > STALE_LOCK:
            LOCK_FILE.unlink()
    try:
        handle = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
        yield True
    finally:
        with contextlib.suppress(OSError):
            LOCK_FILE.unlink()


# -- What changed -------------------------------------------------------


def inside_project(raw: str | None) -> bool:
    if not raw:
        return False
    try:
        Path(raw).resolve().relative_to(ROOT)
    except (ValueError, OSError):
        return False
    return True


def touches_project(payload: dict[str, Any]) -> bool:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input") or {}
    if tool in FILE_TOOLS:
        return inside_project(
            tool_input.get("file_path") or tool_input.get("notebook_path")
        )
    if tool in SHELL_TOOLS:
        command = str(tool_input.get("command") or "")
        return ROOT.name in command or inside_project(payload.get("cwd"))
    return False


def _git(*args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _watched_files() -> Iterator[Path]:
    for name in WATCHED:
        path = ROOT / name
        if path.is_file():
            yield path
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and not SKIPPED_PARTS.intersection(child.parts):
                    yield child


def fingerprint() -> str:
    """A digest of the watched files: HEAD plus whatever differs from it."""
    digest = hashlib.sha256()
    head = _git("rev-parse", "HEAD")
    changed = _git("diff", "HEAD", "--name-only", "-z", "--", *WATCHED)
    untracked = _git("ls-files", "--others", "--exclude-standard", "-z", "--", *WATCHED)

    if head is None or changed is None or untracked is None:
        # No git, or no commit yet: every watched file's size and mtime.
        for path in _watched_files():
            stat = path.stat()
            digest.update(f"{path.relative_to(ROOT)}|{stat.st_size}|".encode())
            digest.update(str(stat.st_mtime_ns).encode())
        return digest.hexdigest()

    digest.update(head.strip().encode())
    for name in sorted(set(filter(None, (changed + untracked).split("\0")))):
        digest.update(name.encode())
        path = ROOT / name
        digest.update(path.read_bytes() if path.is_file() else b"<deleted>")
    return digest.hexdigest()


# -- Running the suite ----------------------------------------------------


STAGES = (("unit", "tests/unit"), ("integration", "tests/integration"))


def run_suite() -> tuple[int | None, str, str, float]:
    """Run each stage until one fails.

    Returns (exit code, or None on timeout; the last stage's output; a
    summary of every stage run; seconds taken). Unit tests go first: they
    take seconds, so a broken one is reported without waiting for the
    database-backed run.
    """
    env = os.environ | {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    started = time.monotonic()
    summaries: list[str] = []
    output = ""

    for name, path in STAGES:
        remaining = TEST_TIMEOUT - (time.monotonic() - started)
        command = [
            sys.executable,
            "-m",
            "pytest",
            path,
            "-q",
            "--maxfail=10",
            "--tb=short",
            "-p",
            "no:cacheprovider",
        ]
        try:
            result = subprocess.run(
                command,
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(remaining, 1),
            )
        except subprocess.TimeoutExpired:
            return None, output, "; ".join(summaries), time.monotonic() - started
        output = result.stdout + result.stderr
        summaries.append(f"{name}: {summary_line(output)}")
        if result.returncode != 0:
            return (
                result.returncode,
                output,
                "; ".join(summaries),
                time.monotonic() - started,
            )

    return 0, output, "; ".join(summaries), time.monotonic() - started


def summary_line(output: str) -> str:
    """pytest's last line, e.g. '253 passed, 1 warning in 147.35s'."""
    for line in reversed(output.strip().splitlines()):
        text = line.strip("= ").strip()
        if re.search(r"\b(passed|failed|error|errors|skipped|no tests ran)\b", text):
            return text
    return "no summary"


def tail(output: str) -> str:
    output = output.strip()
    if len(output) <= OUTPUT_LIMIT:
        return output
    return "[... earlier output cut ...]\n" + output[-OUTPUT_LIMIT:]


# -- Hook entry points ----------------------------------------------------


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload))


def mark(payload: dict[str, Any]) -> None:
    session_id = payload.get("session_id")
    if not session_id or not touches_project(payload):
        return
    state = load_state()
    session = session_state(state, session_id)
    if not session["marked"]:
        session["marked"] = True
        save_state(state)


def check(payload: dict[str, Any]) -> None:
    session_id = payload.get("session_id")
    if not session_id:
        return
    state = load_state()
    session = state["sessions"].get(session_id)
    if not session or not session.get("marked"):
        return

    current = fingerprint()
    last = state.get("last_run") or {}
    if current == last.get("fingerprint"):
        session["marked"] = False
        save_state(state)
        if not last.get("ok"):
            emit(
                {
                    "systemMessage": (
                        "Webify tests are still failing (files unchanged since "
                        f"the last run: {last.get('summary', 'no summary')})."
                    )
                }
            )
        return

    with run_lock() as held:
        if not held:
            emit({"systemMessage": "Webify tests: another run is in progress."})
            return
        code, output, summary, seconds = run_suite()

    state = load_state()  # The run took minutes; reread before writing.
    session = session_state(state, session_id)
    session["marked"] = False
    if not payload.get("stop_hook_active"):
        # A fresh stop, not Claude continuing after a block: a new turn
        # starts with a fresh allowance of blocks.
        session["blocks"] = 0

    if code is None:
        save_state(state)
        emit(
            {
                "systemMessage": (
                    f"Webify tests did not finish within {TEST_TIMEOUT} s; "
                    "run `python -m pytest` yourself."
                )
            }
        )
        return

    if code == DATABASE_UNAVAILABLE_EXIT:
        save_state(state)
        emit(
            {
                "systemMessage": (
                    "Webify unit tests passed, but the integration tests did not "
                    "run: PostgreSQL is not reachable. Start it and run "
                    "`python -m pytest`."
                )
            }
        )
        return

    state["last_run"] = {
        "fingerprint": current,
        "ok": code == 0,
        "summary": summary,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    if code == 0:
        session["blocks"] = 0
        save_state(state)
        emit({"systemMessage": f"Webify tests passed: {summary} ({seconds:.0f} s)."})
        return

    if session.get("blocks", 0) >= MAX_BLOCKS:
        save_state(state)
        emit(
            {
                "systemMessage": (
                    f"Webify tests still fail ({summary}) after {MAX_BLOCKS} "
                    "attempts to fix them. Stopping anyway."
                )
            }
        )
        return

    session["blocks"] = session.get("blocks", 0) + 1
    save_state(state)
    emit(
        {
            "decision": "block",
            "reason": (
                f"The Webify test suite fails after your changes ({summary}; "
                f"exit code {code}). Fix the cause and finish again. If the "
                "failure is not caused by your change or cannot be fixed now, "
                "stop and tell the user instead of retrying. A missing "
                "endpoint test is reported by test_endpoint_coverage.py: add "
                "an integration test that gets a successful response from it.\n\n"
                + tail(output)
            ),
        }
    )


def main() -> int:
    if os.environ.get("WEBIFY_TEST_GATE", "").lower() in {"0", "off", "false"}:
        return 0
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0

    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "mark":
        mark(payload)
    elif command == "check":
        check(payload)
    else:
        print(f"usage: {Path(__file__).name} mark|check", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
