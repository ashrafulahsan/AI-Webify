#!/bin/sh
# Run the project's virtualenv Python, on Windows (.venv/Scripts) or
# elsewhere (.venv/bin). Git hooks and Claude Code hooks use this, so they
# never depend on which `python` happens to be first on PATH.
#
#     sh scripts/venv-python.sh -m pytest tests/unit
root=$(cd "$(dirname "$0")/.." && pwd)
for candidate in "$root/.venv/Scripts/python.exe" "$root/.venv/bin/python"; do
    if [ -x "$candidate" ]; then
        exec "$candidate" "$@"
    fi
done
echo "No virtualenv at $root/.venv - create it as the README describes." >&2
exit 1
