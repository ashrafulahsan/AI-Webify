from app.modules.announcements.routers.announcements import router
from app.modules.announcements.routers.public import router as public_router

__all__ = ["public_router", "router"]
