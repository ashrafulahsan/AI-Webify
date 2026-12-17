"""Authorization for the posts module.

`post.*` guards the post screens. Publishing is a code of its own, as in
bwin: an editor writes and revises, and whoever holds `post.publish` decides
what goes live, so the transition has its own endpoints rather than a
`status` field on the update. `post_comment.*` guards moderation.

Writing a comment or a reaction needs no permission, only an account: those
routes act on the caller's own records and are marked `own_account()`.
Posts and comments are not in the access registry, so grants of these codes
are at `all`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class PostPermission(StrEnum):
    """Permission codes for posts, seeded by migration."""

    VIEW = "post.view"
    CREATE = "post.create"
    UPDATE = "post.update"
    DELETE = "post.delete"
    PUBLISH = "post.publish"


class PostCommentPermission(StrEnum):
    """Permission codes for moderating comments, seeded by migration."""

    VIEW = "post_comment.view"
    UPDATE = "post_comment.update"
    DELETE = "post_comment.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read any post, drafts included."""
    return Depends(require_permission(PostPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(PostPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Edit, reorder, and change a post's picture and custom fields."""
    return Depends(require_permission(PostPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete and restore posts."""
    return Depends(require_permission(PostPermission.DELETE))


def can_publish() -> Depends:  # type: ignore[valid-type]
    """Take a post live, pull it back to draft, or archive it."""
    return Depends(require_permission(PostPermission.PUBLISH))


def can_view_comments() -> Depends:  # type: ignore[valid-type]
    """Read every comment, whatever its status."""
    return Depends(require_permission(PostCommentPermission.VIEW))


def can_moderate_comments() -> Depends:  # type: ignore[valid-type]
    """Approve or reject comments."""
    return Depends(require_permission(PostCommentPermission.UPDATE))


def can_delete_comments() -> Depends:  # type: ignore[valid-type]
    """Delete and restore anyone's comments."""
    return Depends(require_permission(PostCommentPermission.DELETE))
