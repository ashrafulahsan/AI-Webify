from app.modules.support.routers.admin import router as admin_router
from app.modules.support.routers.agent import router as agent_router
from app.modules.support.routers.tickets import router

__all__ = ["admin_router", "agent_router", "router"]
