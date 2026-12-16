"""Swagger UI with a search box that looks inside the endpoints.

Swagger UI ships a filter box (`filter: true`), but out of the box it matches
tag names only, case-sensitively - typing `thumbnail` or `/pages` finds
nothing. With a few hundred routes that is the search people actually want, so
`/docs` is served from here instead of by FastAPI itself: the same page, plus a
small plugin that replaces the filter's matching rule.

The plugin has to be JavaScript, which is why this cannot be done through
`swagger_ui_parameters` - those are serialised as JSON, and a function does not
survive that. FastAPI's own page is generated and the plugin spliced into it,
rather than keeping a copy of the template, so its defaults keep tracking the
installed FastAPI version. `tests/integration/test_health.py` checks the splice landed.
"""

import json

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from starlette.requests import Request
from starlette.responses import HTMLResponse

SEARCH_PLACEHOLDER = "Search endpoints - path, method, summary or module"

#: Every word typed must appear somewhere in an endpoint's module, path,
#: method, summary or operation id. A module whose own name matches is kept
#: whole; otherwise only its matching endpoints are, and a module left with
#: none is hidden. The long description is left out on purpose: it mentions
#: neighbouring endpoints, so `delete menu` would also return the GETs whose
#: description happens to talk about deleting.
_SEARCH_PLUGIN = r"""
    const EndpointSearchPlugin = () => ({
        fn: {
            opsFilter: (taggedOps, phrase) => {
                const typed = String(phrase).toLowerCase();
                const words = typed.split(/\s+/).filter(Boolean);
                if (!words.length) return taggedOps;
                const matches = (text) => words.every((w) => text.includes(w));

                return taggedOps
                    .map((tagObj, tag) => {
                        if (matches(String(tag).toLowerCase())) return tagObj;
                        return tagObj.update("operations", (operations) =>
                            operations.filter((op) => {
                                const detail = op.get("operation");
                                const text = [
                                    tag,
                                    op.get("path"),
                                    op.get("method"),
                                    detail.get("summary"),
                                    detail.get("operationId"),
                                ].join(" ").toLowerCase();
                                return matches(text);
                            })
                        );
                    })
                    .filter((tagObj) => tagObj.get("operations").size > 0);
            },
        },
    });

    // The box is rendered by Swagger UI after the schema loads, and again
    // whenever the layout re-renders, so the wording is re-applied each time.
    new MutationObserver(() => {
        const box = document.querySelector(".operation-filter-input");
        const wording = __PLACEHOLDER__;
        if (box && box.placeholder !== wording) box.placeholder = wording;
    }).observe(document.getElementById("swagger-ui"), {
        childList: true,
        subtree: true,
    });
""".replace("__PLACEHOLDER__", json.dumps(SEARCH_PLACEHOLDER))

_BUNDLE_CALL = "const ui = SwaggerUIBundle({"
_PRESETS = "presets: ["
_PLUGINS = "plugins: [EndpointSearchPlugin],\n    "


def install_searchable_docs(application: FastAPI, docs_url: str | None) -> None:
    """Serve Swagger UI at `docs_url`, with endpoint search.

    Call with the application built with `docs_url=None`, so FastAPI does not
    register its own page at the same address. A `docs_url` of `None` - which
    is what production passes - installs nothing.
    """
    if docs_url is None or application.openapi_url is None:
        return

    async def swagger_ui(request: Request) -> HTMLResponse:
        root_path = request.scope.get("root_path", "").rstrip("/")
        page = get_swagger_ui_html(
            openapi_url=root_path + application.openapi_url,
            title=f"{application.title} - Swagger UI",
            swagger_ui_parameters={"filter": True},
        )
        html = bytes(page.body).decode("utf-8")
        html = html.replace(_BUNDLE_CALL, _SEARCH_PLUGIN + _BUNDLE_CALL, 1)
        html = html.replace(_PRESETS, _PLUGINS + _PRESETS, 1)

        return HTMLResponse(html)

    application.add_route(docs_url, swagger_ui, include_in_schema=False)
