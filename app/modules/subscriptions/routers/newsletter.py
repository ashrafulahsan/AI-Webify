"""The website's newsletter: sign up, confirm, unsubscribe.

Open to anyone, marked `public()`: a visitor without an account is who
these are for. They live in their own router, as in bwin, rather than as
exceptions carved into the guarded `/subscriptions` routes.

They are public writes, so they are not under `/public/`, which only ever
reads. The signup is rate limited per connection; confirming and
unsubscribing need a link's token, which cannot be guessed.

The three are the process end to end: a form posts to `/subscribe`, the
link in the resulting email opens the website's confirmation page, which
posts its token to `/confirm`, and the link in every later message's
footer does the same with `/unsubscribe`.
"""

from fastapi import APIRouter

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.auth.dependencies import SessionContextDep
from app.modules.subscriptions.schemas.subscription import (
    ConfirmRequest,
    NewsletterSubscription,
    SubscribeRequest,
    UnsubscribeRequest,
)
from app.modules.subscriptions.services.subscription import SubscriptionService
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/newsletter", tags=["Public - Newsletter"], dependencies=[public()]
)


@router.post(
    "/subscribe",
    response_model=APIResponse[None],
    summary="Sign up for the newsletter",
    description=(
        "Open to anonymous callers. Records the request and sends a "
        "confirmation link; the address is **not** on the list until that "
        "link is followed. `language` is the language to write to the "
        "address in, the request's when left out.\n\n"
        "**The reply never varies.** The same sentence comes back whether "
        "the address is new, already subscribed, still pending, or asking "
        "again within a minute of its last link, so the form cannot be used "
        "to test which addresses are on the list.\n\n"
        "**Rate limited** per address, by the `newsletter` settings: too "
        "many signups in the window return `429`."
    ),
    responses={
        200: {"description": "The request was received."},
        422: {"description": "The address is missing or badly formed."},
        429: {"description": "Too many signups from this address."},
    },
)
async def subscribe(
    db: DbSession, payload: SubscribeRequest, context: SessionContextDep
) -> APIResponse[None]:
    await SubscriptionService(db).subscribe(payload, ip_address=context.ip_address)

    return success_response(message=Message("subscriptions.subscribe_requested"))


@router.post(
    "/confirm",
    response_model=APIResponse[NewsletterSubscription],
    summary="Confirm a subscription",
    description=(
        "Open to anonymous callers. Spends the token from a confirmation "
        "link and puts the address on the list. A link works once and "
        "expires after seven days: an unknown or spent token is `404`, an "
        "expired one `400`."
    ),
)
async def confirm(
    db: DbSession, payload: ConfirmRequest
) -> APIResponse[NewsletterSubscription]:
    subscription = await SubscriptionService(db).confirm(payload.token)

    return success_response(
        data=NewsletterSubscription.model_validate(subscription),
        message=Message("subscriptions.confirmed"),
    )


@router.post(
    "/unsubscribe",
    response_model=APIResponse[NewsletterSubscription],
    summary="Unsubscribe from the newsletter",
    description=(
        "Open to anonymous callers. Honours the token from a message's "
        "footer, with an optional `reason`. The token does not expire, and "
        "unsubscribing twice succeeds quietly: being off the list is the "
        "right answer to a second click. A token that is not genuine is "
        "`404`."
    ),
)
async def unsubscribe(
    db: DbSession, payload: UnsubscribeRequest
) -> APIResponse[NewsletterSubscription]:
    subscription = await SubscriptionService(db).unsubscribe(
        payload.token, reason=payload.reason
    )

    return success_response(
        data=NewsletterSubscription.model_validate(subscription),
        message=Message("subscriptions.unsubscribed"),
    )
