"""Business logic for posts.

Ported from bwin's blog service, without the blog/article split. A post is
written as a draft and goes live through `publish`, which needs a permission
of its own: whoever writes need not be whoever decides what goes live. A
published post dated in the future is scheduled - it is simply not served
until that moment, with no job needed to flip it.

A post's text - title, excerpt, content and the text of its search and
social metadata - lives in the `translations` table under
`labels.post.<slug>.*`; the row's columns hold the default language. Its
picture, library video and social image are files of the media library,
chosen there or uploaded into it from here; the library decides when a file
goes. Its custom fields are saved as a whole set, through a `delete-orphan`
relationship.
"""

import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.labels import category_label
from app.modules.categories.models.category import Category
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.posts.constants import (
    POST_LABEL_FIELDS,
    POST_SEARCH_FIELDS,
    POST_SLUG_MAX_LENGTH,
    POST_TEXT_FIELDS,
    PostOrder,
    PostStatus,
    post_label_key,
    post_label_prefix,
)
from app.modules.posts.labels import post_label, post_title
from app.modules.posts.models.post import Post
from app.modules.posts.models.post_custom_field import PostCustomField
from app.modules.posts.reading import estimate_reading_minutes
from app.modules.posts.repositories.post import PostRepository
from app.modules.posts.repositories.post_comment import PostCommentRepository
from app.modules.posts.repositories.post_reaction import PostReactionRepository
from app.modules.posts.schemas.post import PostCreate, PostUpdate
from app.modules.posts.services.taxonomy import PostTaxonomy
from app.modules.translations.services.labels import LabelWriter
from app.modules.users.repositories.user import UserRepository
from app.shared.custom_fields import CustomFieldInput, describe, resolve_custom_fields
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.seo.constants import DEFAULT_META_ROBOTS, SEO_TEXT_FIELDS
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import ensure_utc, utc_now
from app.shared.utils.slug import generate_unique_slug, requested_slug, slugify

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: What a post's picture and social image may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})
#: What a post's library video may be.
VIDEO_TYPES = frozenset({MediaType.VIDEO})

#: Media a post refers to by id, and the kind each must be.
MEDIA_COLUMNS: dict[str, frozenset[MediaType]] = {
    "image_media_id": IMAGE_TYPES,
    "featured_video_media_id": VIDEO_TYPES,
    "og_image_media_id": IMAGE_TYPES,
}

#: Fields an update cannot empty: an explicit null leaves them alone.
NOT_NULLABLE = (
    "title",
    "content",
    "slug",
    "post_category_id",
    "sort_order",
    "is_featured",
    "allow_comments",
)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _resolve_fields(
    existing: Sequence[PostCustomField], inputs: Sequence[CustomFieldInput]
) -> list[PostCustomField]:
    """The rows a post holds after being saved with `inputs`."""
    return resolve_custom_fields(list(existing), list(inputs), factory=PostCustomField)


class PostService:
    """Coordinates posts: their writing, publication and order.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = PostRepository(session)
        self.comments = PostCommentRepository(session)
        self.reactions = PostReactionRepository(session)
        self.users = UserRepository(session)
        self.taxonomy = PostTaxonomy(session)
        self.activity = ActivityLogService(session, ActivityModule.POSTS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, post_id: uuid.UUID) -> Post:
        post = await self.repository.get_or_raise(post_id)
        await self.attach_engagement([post])
        return post

    async def get_by_slug(self, slug: str) -> Post:
        post = await self.repository.get_by_slug(slug)
        if post is None:
            raise NotFoundException("post")
        await self.attach_engagement([post])
        return post

    async def list_posts(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        post_category_id: uuid.UUID | None = None,
        status: PostStatus | None = None,
        author_id: uuid.UUID | None = None,
        is_featured: bool | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Post], int]:
        """One page of posts, newest first; one category's in its order."""
        if sort_by is None and post_category_id is not None:
            # A category's posts read in the order they were arranged, and
            # `sort_order` counts upwards.
            sort_by, sort_order = "sort_order", SortOrder.ASC

        filters = []
        if post_category_id is not None:
            filters.append(Filter.eq("post_category_id", post_category_id))
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if author_id is not None:
            filters.append(Filter.eq("author_id", author_id))
        if is_featured is not None:
            filters.append(Filter.eq("is_featured", is_featured))

        posts, total = await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=POST_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        await self.attach_engagement(posts)
        return posts, total

    async def categories(self) -> list[Category]:
        """The categories a post can be filed under now: the active ones."""
        return await self.taxonomy.categories_of(active_only=True)

    async def attach_engagement(self, posts: Sequence[Post]) -> None:
        """Count each post's reactions and shown comments, for its response.

        Two grouped queries for a whole page, rather than two per post.
        """
        ids = [post.id for post in posts]
        reactions = await self.reactions.counts(ids)
        comments = await self.comments.count_shown(ids)
        for post in posts:
            post.reaction_counts = reactions.get(post.id, {})  # type: ignore[attr-defined]
            post.comment_count = comments.get(post.id, 0)  # type: ignore[attr-defined]

    # -- The website ----------------------------------------------------

    async def list_public(
        self,
        pagination: SupportsPagination,
        *,
        category_slug: str | None = None,
        search: str | None = None,
        author_id: uuid.UUID | None = None,
        featured_only: bool = False,
        order: PostOrder = PostOrder.LATEST,
    ) -> tuple[list[Post], int]:
        """Live posts of active categories; one category's with its
        subcategories'."""
        visible = await self.taxonomy.visible_category_ids()
        if category_slug is not None:
            category = await self.taxonomy.public_category(category_slug)
            if category is None:
                raise NotFoundException("category")
            levels = await self.taxonomy.categories.descendant_levels(category.id)
            branch = {category.id}.union(*levels)
            visible &= branch

        posts, total = await self.repository.list_public(
            pagination,
            category_ids=visible,
            search=search,
            author_id=author_id,
            featured_only=featured_only,
            order=order,
        )
        await self.attach_engagement(posts)
        return posts, total

    async def get_public(self, slug: str) -> Post:
        """A live post of an active category, by slug; a 404 otherwise."""
        post = await self.repository.get_live_by_slug(slug)
        if post is None or post.post_category_id not in (
            await self.taxonomy.visible_category_ids()
        ):
            raise NotFoundException("post")
        await self.attach_engagement([post])
        return post

    async def live_post(self, post_id: uuid.UUID) -> Post:
        """A post readers can see, and so comment on and react to."""
        post = await self.repository.get_live(post_id)
        if post is None or post.post_category_id not in (
            await self.taxonomy.visible_category_ids()
        ):
            raise NotFoundException("post")
        return post

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: PostCreate, *, actor: "User | None" = None) -> Post:
        category = await self.taxonomy.resolve(payload.post_category_id)
        seo = payload.seo.model_dump() if payload.seo is not None else {}

        chosen = {
            "image_media_id": payload.image_media_id,
            "featured_video_media_id": payload.featured_video_media_id,
            "og_image_media_id": seo.get("og_image_media_id"),
        }
        for column, media_id in chosen.items():
            if media_id is not None:
                await self.picker.pick_one(
                    media_id, actor=actor, accept=MEDIA_COLUMNS[column]
                )

        author_id = payload.author_id or _actor_id(actor)
        if payload.author_id is not None:
            await self._ensure_author(payload.author_id)

        slug = (
            await requested_slug(
                payload.slug,
                self.repository.slug_exists,
                resource="post",
                max_length=POST_SLUG_MAX_LENGTH,
            )
            if payload.slug
            else await generate_unique_slug(
                payload.title,
                self.repository.slug_exists,
                max_length=POST_SLUG_MAX_LENGTH,
            )
        )
        sort_order = payload.sort_order
        if sort_order is None:
            sort_order = await self.repository.next_sort_order(category.id)

        custom_fields = _resolve_fields([], payload.custom_fields or [])
        created = await self.repository.create(
            title=payload.title,
            slug=slug,
            excerpt=payload.excerpt,
            content=payload.content,
            image_media_id=payload.image_media_id,
            featured_video_url=payload.featured_video_url,
            featured_video_media_id=payload.featured_video_media_id,
            post_category_id=category.id,
            sort_order=sort_order,
            status=PostStatus.DRAFT.value,
            is_featured=payload.is_featured,
            allow_comments=payload.allow_comments,
            reading_minutes=estimate_reading_minutes(payload.content),
            author_id=author_id,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
            **{field: seo.get(field) for field in SEO_TEXT_FIELDS},
            canonical_url=seo.get("canonical_url"),
            meta_robots=seo.get("meta_robots") or DEFAULT_META_ROBOTS,
            og_image_media_id=seo.get("og_image_media_id"),
            # Built here rather than added after the insert: a flushed row's
            # collection is unloaded, and reading it would be lazy IO.
            custom_fields=custom_fields,
        )
        texts = {field: getattr(payload, field) for field in POST_TEXT_FIELDS}
        texts |= {field: seo.get(field) for field in SEO_TEXT_FIELDS}
        # A new post has no labels to clear: only what was filled in is written.
        await self.labels.write(
            get_current_language(),
            {
                post_label_key(slug, field): value
                for field, value in texts.items()
                if value
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.posts.created",
                post=post_label(created),
                category=category_label(category),
            ),
            new_values=snapshot(created)
            | ({"custom_fields": describe(custom_fields)} if custom_fields else {}),
        )
        await self.session.commit()
        self.labels.publish()

        logger.info("Created post %s in %s", created.slug, category.slug)
        return await self._fresh(created)

    async def update(
        self,
        post_id: uuid.UUID,
        payload: PostUpdate,
        *,
        actor: "User | None" = None,
    ) -> Post:
        post = await self.repository.get_or_raise(post_id)
        changes = payload.model_dump(
            exclude_unset=True, exclude={"custom_fields", "seo"}
        )
        seo = payload.seo.model_dump(exclude_unset=True) if payload.seo else {}
        fields_sent = payload.custom_fields is not None

        for name in NOT_NULLABLE:
            if name in changes and changes[name] is None:
                changes.pop(name)
        if changes.get("post_category_id") == post.post_category_id:
            changes.pop("post_category_id")
        changes.update(seo)
        if "meta_robots" in changes:
            changes["meta_robots"] = changes["meta_robots"] or DEFAULT_META_ROBOTS
        if not changes and not fields_sent:
            await self.attach_engagement([post])
            return post

        language = get_current_language()
        labels = {
            field: changes[field] for field in POST_LABEL_FIELDS if field in changes
        }

        if "post_category_id" in changes:
            category = await self.taxonomy.resolve(changes["post_category_id"])
            if "sort_order" not in changes:
                changes["sort_order"] = await self.repository.next_sort_order(
                    category.id
                )

        # One featured video at a time: giving one takes the other away.
        if changes.get("featured_video_url") is not None:
            changes["featured_video_media_id"] = None
        elif changes.get("featured_video_media_id") is not None:
            changes["featured_video_url"] = None

        for column, accept in MEDIA_COLUMNS.items():
            media_id = changes.get(column)
            if media_id is not None and media_id != getattr(post, column):
                await self.picker.pick_one(media_id, actor=actor, accept=accept)

        author_id = changes.get("author_id")
        if author_id is not None and author_id != post.author_id:
            await self._ensure_author(author_id)

        old_slug = post.slug
        if "slug" in changes:
            if slugify(changes["slug"]) == old_slug:
                changes.pop("slug")  # its own slug sent back unchanged
            else:
                changes["slug"] = await requested_slug(
                    changes["slug"],
                    self.repository.slug_exists,
                    current=old_slug,
                    resource="post",
                    max_length=POST_SLUG_MAX_LENGTH,
                )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only. The reading time is
        # estimated from the default language's content.
        if language is not DEFAULT_LANGUAGE:
            for field in POST_LABEL_FIELDS:
                changes.pop(field, None)
        if "content" in changes:
            changes["reading_minutes"] = estimate_reading_minutes(changes["content"])

        fields_before = describe(post.custom_fields)
        if fields_sent:
            # Assigned before the flush below, which writes the inserts,
            # updates and - through delete-orphan - removals in one go.
            post.custom_fields = _resolve_fields(
                post.custom_fields, payload.custom_fields or []
            )

        before = snapshot(post, fields=changes.keys())
        before.update({field: self._current_label(post, field) for field in labels})

        updated = await self.repository.update(
            post, **changes, updated_by=_actor_id(actor)
        )

        if "slug" in changes:
            await self.labels.move_prefix(
                post_label_prefix(old_slug), post_label_prefix(updated.slug)
            )
        if labels:
            await self.labels.write(
                language,
                {
                    post_label_key(updated.slug, field): value
                    for field, value in labels.items()
                },
            )

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)
        # Recorded whenever the set was sent: a changed value under the same
        # keys is still an edit. Keys only - values stay out of the log.
        if fields_sent:
            old_values["custom_fields"] = fields_before
            new_values["custom_fields"] = describe(updated.custom_fields)

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.posts.updated",
                    post=post_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return await self._fresh(updated)

    # -- Publication ----------------------------------------------------

    async def publish(
        self,
        post_id: uuid.UUID,
        published_at: datetime | None = None,
        *,
        actor: "User | None" = None,
    ) -> Post:
        """Take a post live now, or schedule it, or move its date.

        Without a date it goes live on the date it first went live, else
        now. A published post needs a date: publishing it again with none
        would change nothing.
        """
        post = await self.repository.get_or_raise(post_id)
        if post.is_published and published_at is None:
            raise ConflictException(
                Message("posts.already_published", post=post_title(post))
            )
        # A post the website could never show would be live in name only.
        await self.taxonomy.resolve(post.post_category_id)

        moment = (
            ensure_utc(published_at)
            if published_at is not None
            else post.published_at or utc_now()
        )
        description = (
            Message("activity.posts.scheduled", post=post_label(post))
            if moment > utc_now()
            else Message("activity.posts.published", post=post_label(post))
        )
        return await self._move(
            post,
            ActivityAction.PUBLISH,
            description,
            actor=actor,
            status=PostStatus.PUBLISHED.value,
            published_at=moment,
        )

    async def unpublish(
        self, post_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Post:
        """Take a live or scheduled post back to draft, keeping its date."""
        post = await self.repository.get_or_raise(post_id)
        if not post.is_published:
            raise ConflictException(
                Message("posts.not_published", post=post_title(post))
            )
        return await self._move(
            post,
            ActivityAction.UNPUBLISH,
            Message("activity.posts.unpublished", post=post_label(post)),
            actor=actor,
            status=PostStatus.DRAFT.value,
        )

    async def archive(self, post_id: uuid.UUID, *, actor: "User | None" = None) -> Post:
        """Retire a post: off the website, kept with its comments."""
        post = await self.repository.get_or_raise(post_id)
        if post.status == PostStatus.ARCHIVED:
            raise ConflictException(
                Message("posts.already_archived", post=post_title(post))
            )
        return await self._move(
            post,
            ActivityAction.ARCHIVE,
            Message("activity.posts.archived", post=post_label(post)),
            actor=actor,
            status=PostStatus.ARCHIVED.value,
        )

    async def _move(
        self,
        post: Post,
        action: ActivityAction,
        description: Message,
        *,
        actor: "User | None",
        **changes: Any,
    ) -> Post:
        before = snapshot(post, fields=("status", "published_at"))
        updated = await self.repository.update(
            post, **changes, updated_by=_actor_id(actor)
        )
        old_values, new_values = diff(
            before, snapshot(updated, fields=("status", "published_at"))
        )

        await self.activity.record(
            action,
            entity=updated,
            description=description,
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        logger.info("Post %s is now %s", updated.slug, updated.status)
        return await self._fresh(updated)

    # -- Order ----------------------------------------------------------

    async def reorder(
        self,
        post_id: uuid.UUID,
        ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> list[Post]:
        """Put a category's posts, this one included, in the order of `ids`.

        Returns the posts in their new order.
        """
        post = await self.repository.get_or_raise(post_id)
        siblings = await self.repository.siblings_of(post)
        by_id = {sibling.id: sibling for sibling in siblings}

        if len(ids) != len(by_id) or set(ids) != set(by_id):
            raise BadRequestException(Message("posts.reorder_mismatch"))

        previous = [sibling.id for sibling in siblings]
        ordered = [by_id[sibling_id] for sibling_id in ids]
        changed = [
            sibling
            for position, sibling in enumerate(ordered)
            if sibling.sort_order != position
        ]
        if not changed:
            return ordered

        for position, sibling in enumerate(ordered):
            if sibling.sort_order != position:
                sibling.sort_order = position
                sibling.updated_by = _actor_id(actor)
        await self.session.flush()

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=post,
            description=Message(
                "activity.posts.reordered",
                post=post_label(post),
                category=category_label(post.post_category),
            ),
            old_values={"post_order": [str(entry) for entry in previous]},
            new_values={"post_order": [str(entry) for entry in ids]},
        )
        await self.session.commit()

        # The flush expired each changed row's `updated_at`.
        for sibling in changed:
            await self.session.refresh(sibling)
        return ordered

    # -- Picture --------------------------------------------------------

    async def set_image(
        self,
        post_id: uuid.UUID,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> Post:
        """Upload a picture into the media library and make it the post's.

        The file and the post are saved together: if either fails, neither
        changes, and the stored file is removed again. The picture it
        replaces stays in the library.
        """
        post = await self.repository.get_or_raise(post_id)
        previous = post.image_media_id
        media = MediaService(self.session, storage)

        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            updated = await self.repository.update(
                post, image_media_id=image.id, updated_by=_actor_id(actor)
            )
            await self._record_image(updated, previous)
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return await self._fresh(updated)

    async def choose_image(
        self,
        post_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Post:
        """Make an image already in the library the post's picture.

        Choosing the one it already has changes nothing.
        """
        post = await self.repository.get_or_raise(post_id)
        if post.image_media_id == media_id:
            return await self._fresh(post)

        image = await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
        previous = post.image_media_id
        updated = await self.repository.update(
            post, image_media_id=image.id, updated_by=_actor_id(actor)
        )

        await self._record_image(updated, previous)
        await self.session.commit()
        return await self._fresh(updated)

    async def clear_image(
        self, post_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Post:
        """Take a post's picture away; the file stays in the library."""
        post = await self.repository.get_or_raise(post_id)
        if post.image_media_id is None:
            return await self._fresh(post)

        previous = post.image_media_id
        updated = await self.repository.update(
            post, image_media_id=None, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.posts.image_removed", post=post_label(updated)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": None},
        )
        await self.session.commit()
        return await self._fresh(updated)

    # -- Custom fields --------------------------------------------------

    async def custom_fields(self, post_id: uuid.UUID) -> list[PostCustomField]:
        """A post's custom fields, in form order."""
        post = await self.repository.get_or_raise(post_id)
        return list(post.custom_fields)

    async def replace_custom_fields(
        self,
        post_id: uuid.UUID,
        inputs: list[CustomFieldInput],
        *,
        actor: "User | None" = None,
    ) -> list[PostCustomField]:
        """Save a post's whole set of custom fields, and nothing else."""
        post = await self.repository.get_or_raise(post_id)

        fields_before = describe(post.custom_fields)
        post.custom_fields = _resolve_fields(post.custom_fields, inputs)
        updated = await self.repository.update(post, updated_by=_actor_id(actor))

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.posts.fields_updated", post=post_label(updated)
            ),
            old_values={"custom_fields": fields_before},
            new_values={"custom_fields": describe(updated.custom_fields)},
        )
        await self.session.commit()
        reloaded = await self.repository.reload(updated)
        return list(reloaded.custom_fields)

    # -- Delete and restore ---------------------------------------------

    async def delete(self, post_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete a post, keeping its labels, comments and reactions,
        which a restore brings back."""
        post = await self.repository.get_or_raise(post_id)

        before = snapshot(post)
        post.updated_by = _actor_id(actor)
        await self.repository.soft_delete(post)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=post,
            description=Message("activity.posts.deleted", post=post_label(post)),
            old_values=before,
        )
        await self.session.commit()
        logger.info("Deleted post %s", post.slug)

    async def restore(self, post_id: uuid.UUID, *, actor: "User | None" = None) -> Post:
        """Undo a delete, once the category it is filed under is back."""
        post = await self.repository.get_or_raise(post_id, include_deleted=True)
        await self.taxonomy.ensure_restorable(post.post_category_id)

        # While the post was deleted nothing kept its files in use, so any of
        # them may have gone to the trash; a live post must not show them.
        for column, relation in (
            ("image_media_id", post.image_media),
            ("featured_video_media_id", post.featured_video_media),
            ("og_image_media_id", post.og_image_media),
        ):
            if relation is not None and relation.deleted_at is not None:
                setattr(post, column, None)

        post.updated_by = _actor_id(actor)
        restored = await self.repository.restore(post)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message("activity.posts.restored", post=post_label(restored)),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return await self._fresh(restored)

    # -- Helpers --------------------------------------------------------

    async def _fresh(self, post: Post) -> Post:
        """The post loaded again with everything it renders, and its counts."""
        reloaded = await self.repository.reload(post)
        await self.attach_engagement([reloaded])
        return reloaded

    async def _ensure_author(self, user_id: uuid.UUID) -> None:
        if await self.users.get(user_id) is None:
            raise BadRequestException(Message("posts.unknown_author", id=str(user_id)))

    async def _record_image(self, post: Post, previous: uuid.UUID | None) -> None:
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=post,
            description=Message("activity.posts.image_set", post=post_label(post)),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": _str(post.image_media_id)},
        )

    @staticmethod
    def _current_label(post: Post, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(post_label_key(post.slug, field), getattr(post, field))
