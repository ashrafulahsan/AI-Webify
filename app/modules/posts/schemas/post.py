"""Request and response schemas for posts."""

import uuid
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.categories.labels import category_name
from app.modules.categories.schemas.category import CategorySummary
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.modules.posts.constants import (
    MAX_POST_CUSTOM_FIELDS,
    POST_EXCERPT_MAX_LENGTH,
    POST_LABEL_FIELDS,
    POST_SLUG_MAX_LENGTH,
    POST_TITLE_MAX_LENGTH,
    POST_VIDEO_URL_MAX_LENGTH,
    ReactionType,
    status_label,
)
from app.modules.posts.labels import post_text
from app.modules.posts.models.post import Post
from app.modules.posts.reading import plain_text
from app.modules.posts.video import embed_url, thumbnail_url, watch_url, youtube_id
from app.shared.custom_fields.schemas import (
    CustomFieldInput,
    CustomFieldRead,
    public_custom_fields,
)
from app.shared.seo.schemas import SEOInput, SEORead, SEOValues, seo_values

CATEGORY_DESCRIPTION = (
    "The category the post is filed under: an active category of the Post "
    "Category type, from `GET /posts/categories`."
)
IMAGE_DESCRIPTION = (
    "The featured image: an image from the media library, by id - one you "
    "can see there with `media.view`. To upload a new picture in one step "
    "instead, use `POST /posts/{post_id}/image`."
)
VIDEO_URL_DESCRIPTION = (
    "A YouTube video: a watch page, `youtu.be`, embed, Shorts or live link. "
    "Stored as its watch address. Not together with "
    "`featured_video_media_id`."
)
VIDEO_MEDIA_DESCRIPTION = (
    "Or a video from the media library, by id. Not together with "
    "`featured_video_url`."
)
CUSTOM_FIELDS_DESCRIPTION = (
    "The post's custom fields, in form order. Replaces the set: fields left "
    "out are removed, fields with an `id` are updated, the rest are added."
)
SEO_DESCRIPTION = (
    "Search and social metadata. On an update only the fields sent change, "
    "and `null` clears one; the text is the request language's wording."
)


def clean_title(value: str) -> str:
    """Collapse runs of whitespace; refuse a title that is only whitespace."""
    title = " ".join(value.split())
    if not title:
        # Translated through `validation.title_blank`.
        raise PydanticCustomError("title_blank", "The title cannot be blank.")
    return title


def clean_content(value: str) -> str:
    """Keep the editor's HTML as sent; refuse content with no words in it."""
    if not plain_text(value) and "<img" not in value.lower():
        # Translated through `validation.content_blank`.
        raise PydanticCustomError("content_blank", "The content cannot be blank.")
    return value


def clean_excerpt(value: str | None) -> str | None:
    """Trim an excerpt, and treat a blank one as none."""
    if value is None:
        return None
    return value.strip() or None


def clean_video_url(value: str | None) -> str | None:
    """Reduce a YouTube link to its canonical watch address.

    A blank value means no video; anything that does not name a YouTube
    video is refused, since the website turns it into an `<iframe>`.
    """
    if value is None or not value.strip():
        return None
    video_id = youtube_id(value)
    if video_id is None:
        # Translated through `validation.youtube_link_invalid`.
        raise PydanticCustomError(
            "youtube_link_invalid", "Give a link to a YouTube video."
        )
    return watch_url(video_id)


def _one_video(url: str | None, media_id: uuid.UUID | None) -> None:
    if url is not None and media_id is not None:
        # Translated through `validation.featured_video_twice`.
        raise PydanticCustomError(
            "featured_video_twice",
            "Give a YouTube link or a library video, not both.",
        )


class _PostFields(BaseModel):
    """Validators shared by the create and update payloads."""

    @field_validator("excerpt", check_fields=False)
    @classmethod
    def _check_excerpt(cls, value: str | None) -> str | None:
        return clean_excerpt(value)

    @field_validator("featured_video_url", check_fields=False)
    @classmethod
    def _check_video_url(cls, value: str | None) -> str | None:
        return clean_video_url(value)


class PostCreate(_PostFields):
    """A new post, saved as a draft.

    It goes live through `POST /posts/{post_id}/publish`. It goes last in
    its category unless `sort_order` says otherwise. `slug` is optional:
    left out, it is derived from the title. The text is stored as the
    request language's wording.
    """

    title: str = Field(
        min_length=1,
        max_length=POST_TITLE_MAX_LENGTH,
        examples=["Five things we learned this year"],
    )
    excerpt: str | None = Field(default=None, max_length=POST_EXCERPT_MAX_LENGTH)
    content: str = Field(min_length=1, description="HTML from the editor.")
    post_category_id: uuid.UUID = Field(description=CATEGORY_DESCRIPTION)
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    featured_video_url: str | None = Field(
        default=None,
        max_length=POST_VIDEO_URL_MAX_LENGTH,
        description=VIDEO_URL_DESCRIPTION,
        examples=["https://youtu.be/dQw4w9WgXcQ"],
    )
    featured_video_media_id: uuid.UUID | None = Field(
        default=None, description=VIDEO_MEDIA_DESCRIPTION
    )
    sort_order: int | None = Field(
        default=None,
        ge=0,
        description="Position in its category; after the last post when left out.",
    )
    is_featured: bool = False
    allow_comments: bool = True
    author_id: uuid.UUID | None = Field(
        default=None,
        description="Whose byline the post carries; you, when left out.",
    )
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=POST_SLUG_MAX_LENGTH,
        description="Optional; generated from the title when left out.",
    )
    seo: SEOInput | None = Field(default=None, description=SEO_DESCRIPTION)
    custom_fields: list[CustomFieldInput] | None = Field(
        default=None,
        max_length=MAX_POST_CUSTOM_FIELDS,
        description=CUSTOM_FIELDS_DESCRIPTION,
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        return clean_title(value)

    @field_validator("content")
    @classmethod
    def _check_content(cls, value: str) -> str:
        return clean_content(value)

    @model_validator(mode="after")
    def _check_video(self) -> "PostCreate":
        _one_video(self.featured_video_url, self.featured_video_media_id)
        return self


class PostUpdate(_PostFields):
    """Partial update; omitted fields are left alone.

    The status is not here: it changes through the publish, unpublish and
    archive endpoints, which need `post.publish`. Giving one featured video
    takes the other away, and `null` removes it; `image_media_id: null`
    removes the picture and `author_id: null` the byline. The text changes
    the wording in the request language only.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=POST_TITLE_MAX_LENGTH
    )
    excerpt: str | None = Field(default=None, max_length=POST_EXCERPT_MAX_LENGTH)
    content: str | None = Field(default=None, min_length=1)
    post_category_id: uuid.UUID | None = Field(
        default=None,
        description="Move the post to another category, where it goes last.",
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    featured_video_url: str | None = Field(
        default=None,
        max_length=POST_VIDEO_URL_MAX_LENGTH,
        description=VIDEO_URL_DESCRIPTION,
    )
    featured_video_media_id: uuid.UUID | None = Field(
        default=None, description=VIDEO_MEDIA_DESCRIPTION
    )
    sort_order: int | None = Field(default=None, ge=0)
    is_featured: bool | None = None
    allow_comments: bool | None = None
    author_id: uuid.UUID | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=POST_SLUG_MAX_LENGTH,
        description="A new address. Anything linking to the old one stops "
        "finding it.",
    )
    seo: SEOInput | None = Field(default=None, description=SEO_DESCRIPTION)
    custom_fields: list[CustomFieldInput] | None = Field(
        default=None,
        max_length=MAX_POST_CUSTOM_FIELDS,
        description=CUSTOM_FIELDS_DESCRIPTION,
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None

    @field_validator("content")
    @classmethod
    def _check_content(cls, value: str | None) -> str | None:
        return clean_content(value) if value is not None else None

    @model_validator(mode="after")
    def _check_video(self) -> "PostUpdate":
        _one_video(self.featured_video_url, self.featured_video_media_id)
        return self


class PostPublish(BaseModel):
    """When a post goes live."""

    published_at: datetime | None = Field(
        default=None,
        description="A later moment schedules the post; an earlier one "
        "backdates it. Left out: the date it was first published, else now. "
        "Required to reschedule a post that is published already.",
    )


class PostReorder(BaseModel):
    """Every post of the category, in the order they should appear."""

    ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Every live post's id of the same category, this one "
        "included, in the desired order.",
    )

    @field_validator("ids")
    @classmethod
    def _no_duplicates(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(ids)) != len(ids):
            # Translated through `validation.ids_repeated`.
            raise PydanticCustomError("ids_repeated", "An id is listed twice.")
        return ids


class PostImageChoice(BaseModel):
    """An image already in the media library, to be a post's picture."""

    media_id: uuid.UUID = Field(
        description="A live library image within the reach of your "
        "`media.view` grant: from `GET /media/picker?accept=image`."
    )


class PostCustomFieldsReplace(BaseModel):
    """The whole set of a post's custom fields, in form order."""

    custom_fields: list[CustomFieldInput] = Field(
        max_length=MAX_POST_CUSTOM_FIELDS,
        description="Replaces the set: fields left out are removed, fields "
        "with an `id` are updated, the rest are added. `[]` removes them all.",
    )


# -- Responses ------------------------------------------------------------


class PostAuthor(BaseModel):
    """Whose name a post or comment carries: nothing that reaches them."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    avatar_url: str | None


class PostCategoryBrief(BaseModel):
    """The category a post is filed under, as the website names it."""

    id: uuid.UUID
    name: str
    slug: str

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if isinstance(data, dict) or not hasattr(data, "category_type_id"):
            return data
        return {"id": data.id, "name": category_name(data), "slug": data.slug}


class FeaturedVideo(BaseModel):
    """A post's featured video, ready to embed.

    A YouTube video comes with its privacy-enhanced player address and a
    still; a library video with its file.
    """

    source: Literal["youtube", "library"]
    url: str = Field(description="The watch page, or the library file's URL.")
    embed_url: str | None = Field(description="What an `<iframe>` loads.")
    youtube_id: str | None
    thumbnail: str | None = Field(description="A still from the video.")
    media: MediaPublicRead | None = Field(description="The library file.")


def featured_video(post: Post) -> FeaturedVideo | None:
    """The post's featured video, from whichever source it has."""
    video_id = youtube_id(post.featured_video_url or "")
    if video_id is not None:
        return FeaturedVideo(
            source="youtube",
            url=watch_url(video_id),
            embed_url=embed_url(video_id),
            youtube_id=video_id,
            thumbnail=thumbnail_url(video_id),
            media=None,
        )
    media = post.featured_video_media
    if media is not None:
        return FeaturedVideo(
            source="library",
            url=media.url,
            embed_url=None,
            youtube_id=None,
            thumbnail=None,
            media=MediaPublicRead.model_validate(media),
        )
    return None


def reaction_totals(counts: dict[str, int] | None) -> dict[str, int]:
    """Every reaction type with its count, none left out."""
    counts = counts or {}
    return {reaction.value: counts.get(reaction.value, 0) for reaction in ReactionType}


def _derived(post: Post, *, resolved_seo: bool) -> dict[str, Any]:
    """What a response shows of `post` that no column holds as it is.

    The text in the reader's language, the status's name, the video ready
    to embed, the metadata, and the counts the services attach.
    """
    texts = {field: post_text(post, field) for field in POST_LABEL_FIELDS}
    title = texts["title"] or post.title
    values = seo_values(post, texts)
    resolved = SEORead.resolve(
        values,
        title=title,
        summary=texts["excerpt"] or plain_text(texts["content"]),
        image_url=post.image,
    )
    counts = reaction_totals(getattr(post, "reaction_counts", None))
    return {
        "title": title,
        "excerpt": texts["excerpt"],
        "content": texts["content"] or post.content,
        "status_label": status_label(post.status).render(),
        "featured_video": featured_video(post),
        "seo": resolved if resolved_seo else values,
        "seo_resolved": resolved,
        "reactions": counts,
        "reaction_total": sum(counts.values()),
        "comment_count": getattr(post, "comment_count", None) or 0,
    }


class _PostView(BaseModel):
    """Builds a response from a `Post` row, in the reader's language.

    Precedence for the text: the `translations` table in the request
    language, then in the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    #: Whether `seo` is the metadata a page renders, every gap filled, or
    #: what is stored.
    RESOLVED_SEO: ClassVar[bool] = False

    @model_validator(mode="before")
    @classmethod
    def _from_post(cls, data: Any) -> Any:
        if not isinstance(data, Post):
            return data
        derived = _derived(data, resolved_seo=cls.RESOLVED_SEO)
        values: dict[str, Any] = {}
        for name in cls.model_fields:
            if name in derived:
                values[name] = derived[name]
            elif hasattr(data, name):
                values[name] = getattr(data, name)
        return values


class _EngagementFields(BaseModel):
    reactions: dict[str, int] = Field(
        default_factory=dict,
        description="How many of each reaction the post has, every type listed.",
    )
    reaction_total: int = 0
    comment_count: int = Field(
        default=0, description="The comments the website shows, replies included."
    )


class PostSummary(_PostView, _EngagementFields):
    """A post in the admin list: everything but its content and metadata."""

    id: uuid.UUID
    title: str
    slug: str
    excerpt: str | None
    image: str | None = Field(description="The featured image's URL, if any.")
    featured_video: FeaturedVideo | None
    post_category_id: uuid.UUID
    post_category: CategorySummary
    sort_order: int
    status: str
    status_label: str = ""
    published_at: datetime | None
    is_live: bool
    is_scheduled: bool
    is_featured: bool
    allow_comments: bool
    reading_minutes: int
    author_id: uuid.UUID | None
    author: PostAuthor | None
    created_at: datetime
    updated_at: datetime


class PostRead(PostSummary):
    """A post as the admin panel edits it.

    `seo` is what is stored, as the edit form shows it; `seo_resolved` is
    what the website renders, every gap filled from the post itself.
    """

    content: str
    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The featured image's library file."
    )
    featured_video_url: str | None
    featured_video_media_id: uuid.UUID | None
    seo: SEOValues
    seo_resolved: SEORead
    custom_fields: list[CustomFieldRead] = Field(default_factory=list)
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None


class PostReorderedItem(_PostView):
    """Compact form, for a reorder's answer."""

    id: uuid.UUID
    title: str
    slug: str
    post_category_id: uuid.UUID
    sort_order: int
    status: str
    status_label: str = ""


class PostPublicSummary(_PostView, _EngagementFields):
    """A post in a website listing: no content, no status, no audit trail."""

    RESOLVED_SEO: ClassVar[bool] = True

    id: uuid.UUID
    title: str
    slug: str
    excerpt: str | None
    image: str | None
    image_media: MediaPublicRead | None
    featured_video: FeaturedVideo | None
    post_category: PostCategoryBrief
    published_at: datetime | None
    is_featured: bool
    reading_minutes: int
    author: PostAuthor | None


class PostPublicRead(PostPublicSummary):
    """A post as its page on the website shows it.

    `seo` is complete, ready for the page's `<head>`. `custom_fields` is
    `{field_key: value}` in form order, each value typed.
    """

    content: str
    allow_comments: bool
    seo: SEORead
    custom_fields: dict[str, Any] = Field(default_factory=dict)

    @field_validator("custom_fields", mode="before")
    @classmethod
    def _typed_fields(cls, value: Any) -> Any:
        return public_custom_fields(value)
