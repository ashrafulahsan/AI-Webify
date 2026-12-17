"""Aggregates every v1 router into a single mount point."""

from fastapi import APIRouter

from app.api.v1 import health
from app.modules.activity_logs.routers import my_router as my_activity_logs_router
from app.modules.activity_logs.routers import router as activity_logs_router
from app.modules.announcements.routers import (
    public_router as public_announcements_router,
)
from app.modules.announcements.routers import router as announcements_router
from app.modules.auth.routers import router as auth_router
from app.modules.categories.routers import public_router as public_categories_router
from app.modules.categories.routers import (
    public_type_router as public_category_types_router,
)
from app.modules.categories.routers import router as categories_router
from app.modules.categories.routers import type_router as category_types_router
from app.modules.galleries.routers import public_router as public_galleries_router
from app.modules.galleries.routers import router as galleries_router
from app.modules.inquiries.routers import contact_form_router
from app.modules.inquiries.routers import public_router as public_contact_form_router
from app.modules.inquiries.routers import router as contact_inquiries_router
from app.modules.lists.routers import fields_router as list_fields_router
from app.modules.lists.routers import items_router as list_items_router
from app.modules.lists.routers import public_router as public_lists_router
from app.modules.lists.routers import router as lists_router
from app.modules.media.routers import router as media_router
from app.modules.menus.routers import public_router as public_menus_router
from app.modules.menus.routers import router as menus_router
from app.modules.notifications.routers import my_router as my_notifications_router
from app.modules.notifications.routers import router as notifications_router
from app.modules.permissions.routers import router as permissions_router
from app.modules.posts.routers import (
    my_post_comments_router,
    my_post_reactions_router,
    post_comments_router,
    posts_router,
    public_posts_router,
)
from app.modules.roles.routers import router as roles_router
from app.modules.settings.routers import public_router as public_settings_router
from app.modules.settings.routers import router as settings_router
from app.modules.subscriptions.routers import newsletter_router
from app.modules.subscriptions.routers import router as subscriptions_router
from app.modules.support.routers import admin_router as support_admin_router
from app.modules.support.routers import agent_router as support_agent_router
from app.modules.support.routers import router as support_router
from app.modules.translations.routers import router as translations_router
from app.modules.users.routers import router as users_router
from app.modules.users.routers.user_details import router as user_details_router

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(user_details_router)
api_router.include_router(roles_router)
api_router.include_router(permissions_router)
api_router.include_router(translations_router)
api_router.include_router(activity_logs_router)
api_router.include_router(my_activity_logs_router)
api_router.include_router(category_types_router)
api_router.include_router(categories_router)
api_router.include_router(public_categories_router)
api_router.include_router(public_category_types_router)
api_router.include_router(media_router)
api_router.include_router(galleries_router)
api_router.include_router(public_galleries_router)
api_router.include_router(menus_router)
api_router.include_router(public_menus_router)
api_router.include_router(lists_router)
api_router.include_router(list_items_router)
api_router.include_router(list_fields_router)
api_router.include_router(public_lists_router)
api_router.include_router(posts_router)
api_router.include_router(post_comments_router)
api_router.include_router(my_post_comments_router)
api_router.include_router(my_post_reactions_router)
api_router.include_router(public_posts_router)
api_router.include_router(settings_router)
api_router.include_router(public_settings_router)
api_router.include_router(contact_inquiries_router)
api_router.include_router(contact_form_router)
api_router.include_router(public_contact_form_router)
api_router.include_router(notifications_router)
api_router.include_router(my_notifications_router)
api_router.include_router(subscriptions_router)
api_router.include_router(newsletter_router)
api_router.include_router(announcements_router)
api_router.include_router(public_announcements_router)
# The desk's routes before the shared ones, as bwin mounts them: the shared
# `/support/tickets/{ticket_id}` must not shadow a fixed path.
api_router.include_router(support_admin_router)
api_router.include_router(support_agent_router)
api_router.include_router(support_router)
