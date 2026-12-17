"""The rules of comments and reactions, with the repositories faked.

A reader's comment waits for approval unless its author moderates comments;
replies go one level deep; an edit sends a comment back for review; and a
reaction is one per account and post.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.posts.constants import CommentStatus, ReactionType
from app.modules.posts.models.post_comment import PostComment
from app.modules.posts.schemas.comment import CommentCreate, CommentEdit
from app.modules.posts.services.comment import CommentService
from app.modules.posts.services.reaction import ReactionService
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message
from tests.unit.test_post_service import make_post

READER = make_user(make_role("customer", level=10))
MODERATOR = make_user(make_role("content-editor", grants=["post_comment.update"]))


def make_comment(**values) -> PostComment:
    post = values.pop("post", make_post())
    return PostComment(
        id=values.pop("id", uuid.uuid4()),
        post_id=values.pop("post_id", post.id),
        post=post,
        user_id=values.pop("user_id", READER.id),
        parent_id=values.pop("parent_id", None),
        body=values.pop("body", "Nice post"),
        status=values.pop("status", CommentStatus.PENDING.value),
        **values,
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def post():
    return make_post()


@pytest.fixture
def service(post) -> CommentService:
    service = CommentService(AsyncMock())
    service.repository = AsyncMock()
    service.posts = AsyncMock()
    service.activity = AsyncMock()
    service.posts.live_post.return_value = post
    service.repository.create.side_effect = lambda **values: make_comment(
        post=post, **values
    )
    service.repository.update.side_effect = _apply
    service.repository.restore.side_effect = lambda comment: comment
    service.repository.reload.side_effect = lambda comment: comment
    return service


# -- Writing ------------------------------------------------------------------


async def test_a_readers_comment_waits_for_approval(service, post) -> None:
    created = await service.create_mine(
        CommentCreate(post_id=post.id, body=" Nice! "), READER
    )

    assert (created.body, created.status) == ("Nice!", CommentStatus.PENDING.value)
    assert created.user_id == READER.id
    assert service.activity.record.await_args.args[0] is ActivityAction.CREATE


async def test_a_moderators_comment_needs_no_approval(service, post) -> None:
    created = await service.create_mine(
        CommentCreate(post_id=post.id, body="Thanks"), MODERATOR
    )

    assert created.status == CommentStatus.APPROVED.value


async def test_a_closed_post_takes_no_comments(service, post) -> None:
    post.allow_comments = False

    with raises_message(ConflictException, "posts.comments_closed"):
        await service.create_mine(CommentCreate(post_id=post.id, body="Hi"), READER)

    service.repository.create.assert_not_awaited()


@pytest.mark.parametrize(
    "parent",
    [
        None,
        "another post",
        "a reply",
        "someone else's pending comment",
    ],
)
async def test_a_reply_answers_a_visible_top_level_comment(
    service, post, parent
) -> None:
    found = {
        None: None,
        "another post": make_comment(status=CommentStatus.APPROVED.value),
        "a reply": make_comment(
            post=post, parent_id=uuid.uuid4(), status=CommentStatus.APPROVED.value
        ),
        "someone else's pending comment": make_comment(post=post, user_id=uuid.uuid4()),
    }[parent]
    service.repository.get.return_value = found

    with raises_message(BadRequestException, "posts.comment_parent_invalid"):
        await service.create_mine(
            CommentCreate(post_id=post.id, body="Re", parent_id=uuid.uuid4()), READER
        )


async def test_a_reader_replies_to_their_own_pending_comment(service, post) -> None:
    own = make_comment(post=post)
    service.repository.get.return_value = own

    reply = await service.create_mine(
        CommentCreate(post_id=post.id, body="And also", parent_id=own.id), READER
    )

    assert reply.parent_id == own.id


async def test_an_edit_goes_back_for_review(service, post) -> None:
    comment = make_comment(post=post, status=CommentStatus.APPROVED.value)
    service.repository.get.return_value = comment

    edited = await service.edit_mine(comment.id, CommentEdit(body="Changed"), READER)

    assert (edited.body, edited.status) == ("Changed", CommentStatus.PENDING.value)
    assert edited.edited_at is not None


async def test_a_moderators_edit_stays_approved(service, post) -> None:
    comment = make_comment(
        post=post, user_id=MODERATOR.id, status=CommentStatus.APPROVED.value
    )
    service.repository.get.return_value = comment

    edited = await service.edit_mine(comment.id, CommentEdit(body="Changed"), MODERATOR)

    assert edited.status == CommentStatus.APPROVED.value


async def test_the_same_words_change_nothing(service, post) -> None:
    comment = make_comment(post=post)
    service.repository.get.return_value = comment

    await service.edit_mine(comment.id, CommentEdit(body="Nice post"), READER)

    service.repository.update.assert_not_awaited()


async def test_someone_elses_comment_is_not_found(service) -> None:
    service.repository.get.return_value = make_comment(user_id=uuid.uuid4())

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.edit_mine(uuid.uuid4(), CommentEdit(body="Mine now"), READER)
    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.delete_mine(uuid.uuid4(), READER)


# -- Moderation ---------------------------------------------------------------


async def test_a_moderator_approves_a_comment(service) -> None:
    comment = make_comment()
    service.repository.get_or_raise.return_value = comment

    moderated = await service.moderate(
        comment.id, CommentStatus.APPROVED, actor=MODERATOR
    )

    assert (moderated.status, moderated.moderated_by) == (
        CommentStatus.APPROVED.value,
        MODERATOR.id,
    )
    assert moderated.moderated_at is not None
    assert service.activity.record.await_args.args[0] is ActivityAction.STATUS_CHANGE


async def test_the_same_status_again_changes_nothing(service) -> None:
    comment = make_comment()
    service.repository.get_or_raise.return_value = comment

    await service.moderate(comment.id, CommentStatus.PENDING, actor=MODERATOR)

    service.repository.update.assert_not_awaited()


async def test_a_deleted_comment_comes_back(service) -> None:
    comment = make_comment()
    service.repository.get_or_raise.return_value = comment

    await service.delete(comment.id, actor=MODERATOR)
    service.repository.soft_delete.assert_awaited_once_with(comment)

    restored = await service.restore(comment.id, actor=MODERATOR)
    assert restored is comment
    assert service.activity.record.await_args.args[0] is ActivityAction.RESTORE


async def test_the_moderation_queue_filters(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_comments(
        MagicMock(),
        post_id=uuid.uuid4(),
        status=CommentStatus.PENDING,
        user_id=uuid.uuid4(),
    )
    await service.list_mine(
        MagicMock(), READER, post_id=uuid.uuid4(), status=CommentStatus.APPROVED
    )

    first, second = service.repository.paginate.await_args_list
    assert len(first.kwargs["filters"]) == 3
    assert len(second.kwargs["filters"]) == 3


# -- The website --------------------------------------------------------------


async def test_a_thread_carries_its_replies(service, post) -> None:
    service.posts.get_public.return_value = post
    top = make_comment(post=post, status=CommentStatus.APPROVED.value)
    lonely = make_comment(post=post, status=CommentStatus.APPROVED.value)
    reply = make_comment(post=post, parent_id=top.id)
    service.repository.list_thread.return_value = ([top, lonely], 2)
    service.repository.shown_replies.return_value = [reply]

    comments, total = await service.public_thread(post.slug, MagicMock())

    assert total == 2
    assert comments[0].replies == [reply]
    assert comments[1].replies == []


# -- Reactions ----------------------------------------------------------------


@pytest.fixture
def reactions(post) -> ReactionService:
    service = ReactionService(AsyncMock())
    service.repository = AsyncMock()
    service.posts = AsyncMock()
    service.posts.live_post.return_value = post
    return service


async def test_a_reaction_returns_the_posts_counts(reactions, post) -> None:
    reactions.repository.counts.return_value = {post.id: {"love": 2}}

    summary = await reactions.react(post.id, ReactionType.LOVE, READER)

    reactions.repository.upsert.assert_awaited_once_with(post.id, READER.id, "love")
    assert summary["reaction"] == "love"
    assert summary["reactions"]["love"] == 2
    assert summary["reactions"]["like"] == 0
    assert summary["reaction_total"] == 2


async def test_withdrawing_no_reaction_is_not_found(reactions, post) -> None:
    reactions.repository.get_for.return_value = None

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await reactions.withdraw(post.id, READER)


async def test_a_reaction_is_withdrawn(reactions, post) -> None:
    existing = MagicMock()
    reactions.repository.get_for.return_value = existing

    await reactions.withdraw(post.id, READER)

    reactions.repository.delete.assert_awaited_once_with(existing)
    reactions.session.commit.assert_awaited_once()


async def test_reactions_are_listed_by_kind(reactions, post) -> None:
    reactions.posts.repository = AsyncMock()
    reactions.posts.repository.get_or_raise.return_value = post
    reactions.repository.paginate.return_value = ([], 0)

    await reactions.list_for_post(post.id, MagicMock(), reaction=ReactionType.WOW)
    await reactions.list_mine(MagicMock(), READER, reaction=ReactionType.SAD)

    first, second = reactions.repository.paginate.await_args_list
    assert len(first.kwargs["filters"]) == 2
    assert len(second.kwargs["filters"]) == 2
