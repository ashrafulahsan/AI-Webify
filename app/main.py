"""Application entrypoint: builds and exposes the FastAPI instance."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.router import api_router
from app.core.catalog import catalog
from app.core.config import settings
from app.core.context import RequestContextMiddleware
from app.core.database import AsyncSessionFactory, dispose_engine
from app.core.docs import install_searchable_docs
from app.core.exceptions import register_exception_handlers
from app.core.i18n import LanguageMiddleware, Message
from app.modules.media.constants import MEDIA_MOUNT_PATH
from app.modules.media.static import MediaFiles
from app.modules.permissions.services.permission import PermissionService
from app.modules.translations.services.translation import TranslationService
from app.shared.access import enforcement
from app.shared.access.audit import audit, endpoint_catalogue
from app.shared.access.registry import install_registry
from app.shared.schemas.response import APIResponse, success_response

logger = logging.getLogger(__name__)


async def install_translations() -> None:
    """Copy the locale files' new keys into the table, then load the catalog.

    Only keys the table lacks are added - an edit made through the API is
    never overwritten by a deploy. A database that is briefly unreachable
    does not stop the API starting: the catalog falls back to the locale
    files and reloads on a later request.
    """
    try:
        async with AsyncSessionFactory() as session:
            await TranslationService(session).sync_missing()
    except SQLAlchemyError:
        logger.exception("Could not copy the locale files into the translations table")

    await catalog.load()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown hooks."""
    await install_translations()

    # The role-permission database follows the routes. Every permission a
    # route is guarded by - listed in SYSTEM_PERMISSIONS or not - is written
    # to it now, so a new endpoint's permission is on the roles screen from
    # its first start; a built-in permission no route uses any more is
    # deleted, with its grants. Routes with no access policy at all are named
    # in the log; the test suite refuses them outright.
    route_codes = {
        code
        for entry in endpoint_catalogue(api_router, settings.api_v1_prefix)
        for code in entry.codes
    }
    for problem in audit(api_router, route_codes, settings.api_v1_prefix):
        logger.warning("Route access: %s", problem)

    async with AsyncSessionFactory() as session:
        await PermissionService(session).sync_system_permissions(route_codes)

    yield

    await dispose_engine()


def create_application() -> FastAPI:
    """Application factory, keeps startup testable and import-order safe."""
    # Row-level data scopes: which models each permission's scope filters,
    # and the session hook that applies them. See app/shared/access/.
    install_registry()
    enforcement.install()

    application = FastAPI(
        title=settings.project_name,
        description=settings.description,
        version=settings.version,
        # Swagger UI is served by `install_searchable_docs` below instead, so
        # its filter box can search inside the endpoints - see app/core/docs.py.
        docs_url=None,
        redoc_url=settings.redoc_url,
        openapi_url=settings.openapi_url,
        lifespan=lifespan,
    )
    install_searchable_docs(application, settings.docs_url)

    # Middleware added last sits outermost, so CORS goes after the others and
    # gets to answer preflight requests first. The request context is added
    # after the language middleware and so wraps it: every log entry written
    # anywhere inside a request needs it, including one written while
    # resolving the language.
    application.add_middleware(LanguageMiddleware)
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Language"],
    )

    register_exception_handlers(application)

    application.include_router(api_router, prefix=settings.api_v1_prefix)

    # Uploaded images, written by the local storage backend, are served
    # straight from disk. The directory is created here because the mount
    # refuses one that does not exist yet.
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    application.mount(
        MEDIA_MOUNT_PATH, MediaFiles(directory=settings.upload_dir), name="media"
    )

    return application


app = create_application()


@app.get("/", tags=["Root"], response_model=APIResponse[dict], include_in_schema=False)
async def root() -> APIResponse[dict]:
    """Entry point pointing clients at the docs and the versioned API."""
    return success_response(
        data={
            "name": settings.project_name,
            "version": settings.version,
            "docs": settings.docs_url,
            "api": settings.api_v1_prefix,
        },
        message=Message("common.api_running", name=settings.project_name),
    )
