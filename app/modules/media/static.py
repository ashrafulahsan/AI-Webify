"""Serving uploaded files back out under `/media`."""

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope


class MediaFiles(StaticFiles):
    """Static files that the browser must take at their declared type.

    `nosniff` stops a browser second-guessing an upload's type, which would
    let a file that slipped past the checks run as a page on this origin.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
