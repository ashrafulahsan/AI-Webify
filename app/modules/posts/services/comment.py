"""Business logic for comments on posts.

Any signed-in account comments on a live post that allows comments, through
the `/my-post-comments` routes. A comment waits as `pending` until a
moderator approves it, as bwin's course reviews do - unless its author holds
`post_comment.update`, the moderators' own code, in which case waiting for
their own approval would be a formality. Editing a comment sends it back for
review, for the same reason: approval was of the words it had then.

Replies go one level deep, to a shown top-level comment of the same post
(or the replier's own, still pending). The website shows a reply only while
the comment it answers is shown too.
"""

import logging
import uuid
from collections import defaultdict
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.posts.constants import (
    COMMENT_SEARCH_FIELDS,
    CommentStatus,
    comment_status_label,
)
from app.modules.posts.labels import post_label, post_title
from app.modules.posts.models.post import Post
from app.modules.posts.models.post_comment import PostComment
from app.modules.posts.permissions import PostCommentPermission
from app.modules.posts.repositories.post_comment import PostCommentRepository
from app.modules.posts.schemas.comment import CommentCreate, CommentEdit
from app.modules.posts.services.post import PostService
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)


def _moderates(user: "User") -> bool:
    """Whether `user` may approve comments, and so needs no approval."""
    return user.has_permission(PostCommentPermission.UPDATE)


class CommentService:
    """Coordinates comments: writing, moderation and the website's threads.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = PostCommentRepository(session)
        self.posts = PostService(session)
        self.activity = ActivityLogService(session, ActivityModule.POSTS)

    # -- Moderation -----------------------------------------------------

    async def get(self, comment_id: uuid.UUID) -> PostComment:
        return await self.repository.get_or_raise(comment_id)

    async def list_comments(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        post_id: uuid.UUID | None = None,
        status: CommentStatus | None = None,
        user_id: uuid.UUID | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[PostComment], int]:
        """One page of comments, newest first unless `sort_by` says otherwise."""
        filters = []
        if post_id is not None:
            filters.append(Filter.eq("post_id", post_id))
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if user_id is not None:
            filters.append(Filter.eq("user_id", user_id))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=COMMENT_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def moderate(
        self,
        comment_id: uuid.UUID,
        status: CommentStatus,
        *,
        actor: "User | None" = None,
    ) -> PostComment:
        """Approve, reject or hold back a comment. The same status again
        changes nothing."""
        comment = await self.repository.get_or_raise(comment_id)
        if comment.status == status:
            return comment

        before = snapshot(comment, fields=("status",))
        updated = await self.repository.update(
            comment,
            status=status.value,
            moderated_by=actor.id if actor is not None else None,
            moderated_at=utc_now(),
        )
        old_values, new_values = diff(before, snapshot(updated, fields=("status",)))

        await self.activity.record(
            ActivityAction.STATUS_CHANGE,
            entity=updated,
            description=Message(
                "activity.posts.comment_moderated",
                post=post_label(updated.post),
                status=comment_status_label(updated.status),
            ),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        return await self.repository.reload(updated)

    async def delete(
        self, comment_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Soft delete anyone's comment; its replies drop out of sight with it."""
        comment = await self.repository.get_or_raise(comment_id)
        await self._remove(comment)

    async def restore(
        self, comment_id: uuid.UUID, *, actor: "User | None" = None
    ) -> PostComment:
        """Undo a delete. The comment comes back with the status it had."""
        comment = await self.repository.get_or_raise(comment_id, include_deleted=True)
        restored = await self.repository.restore(comment)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.posts.comment_restored", post=post_label(restored.post)
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return await self.repository.reload(restored)

    # -- Your own -------------------------------------------------------

    async def list_mine(
        self,
        pagination: SupportsPagination,
        user: "User",
        *,
        post_id: uuid.UUID | None = None,
        status: CommentStatus | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[PostComment], int]:
        """One page of `user`'s comments, whatever their status."""
        filters = [Filter.eq("user_id", user.id)]
        if post_id is not None:
            filters.append(Filter.eq("post_id", post_id))
        if status is not None:
            filters.append(Filter.eq("status", status.value))

        return await self.repository.paginate(
            pagination, filters=filters, sort_by=sort_by, sort_order=sort_order
        )

    async def create_mine(self, payload: CommentCreate, user: "User") -> PostComment:
        post = await self._open_post(payload.post_id)
        if payload.parent_id is not None:
            await self._check_parent(payload.parent_id, post, user)

        approved = _moderates(user)
        comment = await self.repository.create(
            post_id=post.id,
            user_id=user.id,
            parent_id=payload.parent_id,
            body=payload.body,
            status=(
                CommentStatus.APPROVED if approved else CommentStatus.PENDING
            ).value,
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=comment,
            description=Message(
                "activity.posts.comment_created", post=post_label(post)
            ),
            new_values=snapshot(comment),
        )
        await self.session.commit()
        logger.info("Comment %s on post %s", comment.id, post.slug)
        return await self.repository.reload(comment)

    async def edit_mine(
        self, comment_id: uuid.UUID, payload: CommentEdit, user: "User"
    ) -> PostComment:
        """Change the wording of your own comment, which goes back for
        review unless you moderate comments yourself."""
        comment = await self._own(comment_id, user)
        if comment.body == payload.body:
            return comment
        await self._open_post(comment.post_id)

        changes: dict[str, object] = {"body": payload.body, "edited_at": utc_now()}
        if not _moderates(user):
            changes["status"] = CommentStatus.PENDING.value

        before = snapshot(comment, fields=changes.keys())
        updated = await self.repository.update(comment, **changes)
        old_values, new_values = diff(before, snapshot(updated, fields=changes.keys()))

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.posts.comment_edited", post=post_label(updated.post)
            ),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        return await self.repository.reload(updated)

    async def delete_mine(self, comment_id: uuid.UUID, user: "User") -> None:
        comment = await self._own(comment_id, user)
        await self._remove(comment)

    # -- The website ----------------------------------------------------

    async def public_thread(
        self, slug: str, pagination: SupportsPagination
    ) -> tuple[list[PostComment], int]:
        """One page of a live post's shown comments, oldest first, each with
        its shown replies in `replies`."""
        post = await self.posts.get_public(slug)
        comments, total = await self.repository.list_thread(post.id, pagination)

        replies: dict[uuid.UUID, list[PostComment]] = defaultdict(list)
        for reply in await self.repository.shown_replies(
            [comment.id for comment in comments]
        ):
            replies[reply.parent_id].append(reply)  # type: ignore[index]
        for comment in comments:
            comment.replies = replies.get(comment.id, [])  # type: ignore[attr-defined]
        return comments, total

    # -- Helpers --------------------------------------------------------

    async def _open_post(self, post_id: uuid.UUID) -> Post:
        """A live post that takes comments."""
        post = await self.posts.live_post(post_id)
        if not post.allow_comments:
            raise ConflictException(
                Message("posts.comments_closed", post=post_title(post))
            )
        return post

    async def _check_parent(
        self, parent_id: uuid.UUID, post: Post, user: "User"
    ) -> None:
        """A reply answers a top-level comment of the same post that the
        replier can see: a shown one, or their own."""
        parent = await self.repository.get(parent_id)
        if (
            parent is None
            or parent.post_id != post.id
            or parent.parent_id is not None
            or not (parent.is_approved or parent.user_id == user.id)
        ):
            raise BadRequestException(Message("posts.comment_parent_invalid"))

    async def _own(self, comment_id: uuid.UUID, user: "User") -> PostComment:
        """One of `user`'s comments; anyone else's is not found, rather than
        forbidden, so ids reveal nothing."""
        comment = await self.repository.get(comment_id)
        if comment is None or comment.user_id != user.id:
            raise NotFoundException("post_comment")
        return comment

    async def _remove(self, comment: PostComment) -> None:
        before = snapshot(comment)
        await self.repository.soft_delete(comment)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=comment,
            description=Message(
                "activity.posts.comment_deleted", post=post_label(comment.post)
            ),
            old_values=before,
        )
        await self.session.commit()
