"""Run the API: `python -m app`, or `python -m app --reload` while developing.

Serves `app.main:app` on `HOST` and `PORT` from the settings.

On Windows the event loop is pinned to the selector loop. psycopg's async mode
cannot run on the Proactor loop, which is what uvicorn picks on Windows
whenever it serves in-process - that is, without `--reload` or `--workers`.
Plain `uvicorn app.main:app` there fails on the first database query; the
same command with `--loop asyncio:SelectorEventLoop` is equivalent to this.
"""

import argparse
import sys

import uvicorn

from app.core.config import settings

#: A loop factory uvicorn imports by name: the class itself builds the loop.
SELECTOR_LOOP = "asyncio:SelectorEventLoop"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description=__doc__)
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument(
        "--reload", action="store_true", help="Restart when the code changes."
    )
    args = parser.parse_args(argv)

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        loop=SELECTOR_LOOP if sys.platform == "win32" else "auto",
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
