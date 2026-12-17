"""The website's contact forms: what visitors send, and what the form offers.

Both routes are open to anyone, marked `public()`: a visitor without an
account is who they are for. They live in their own routers rather than as
exceptions carved into the guarded inbox, so a route that must stay public
never sits one line away from routes that must not.

The submission is the platform's one public write outside sign-in, so it is
not under `/public/`, which only ever reads. It is rate limited by address
instead of guarded by a permission.
"""

from fastapi import APIRouter, status

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.auth.dependencies import SessionContextDep
from app.modules.inquiries.constants import InterestedIn
from app.modules.inquiries.schemas.contact_inquiry import (
    ContactFormRead,
    InquiryCreate,
    interest_options,
)
from app.modules.inquiries.services.contact_inquiry import ContactInquiryService
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/contact-form", tags=["Public - Contact Form"], dependencies=[public()]
)

public_router = APIRouter(
    prefix="/public/contact-form",
    tags=["Public - Contact Form"],
    dependencies=[public()],
)


@router.post(
    "",
    response_model=APIResponse[None],
    status_code=status.HTTP_201_CREATED,
    summary="Submit a contact form",
    description=(
        "Open to anonymous callers.\n\n"
        "**Fields.** Name, email, phone and `interested_in` are required; the "
        "message is not. `interested_in` is one or more of the options "
        "`GET /public/contact-form` lists (a single value is taken as a list "
        "of one). `type` names the form - the last segment of its page's URL, "
        "e.g. `contact-us` - and defaults to `contact-us`; a path or full URL "
        "is reduced to that segment. Text is trimmed, a name of only spaces "
        "is refused, and the phone number is stored as E.164.\n\n"
        "**The reply never varies.** The same sentence comes back whether the "
        "inquiry was stored or taken as a repeat of one sent moments before, "
        "so the form cannot be used to test which addresses are known.\n\n"
        "**Rate limited** per address, by the `contact_form` settings: too "
        "many submissions in the window return `429`."
    ),
    responses={
        201: {"description": "The inquiry was received."},
        422: {"description": "A field is missing, blank or badly formed."},
        429: {"description": "Too many submissions from this address."},
    },
)
async def submit_contact_form(
    db: DbSession, payload: InquiryCreate, context: SessionContextDep
) -> APIResponse[None]:
    await ContactInquiryService(db).submit(
        payload, ip_address=context.ip_address, user_agent=context.user_agent
    )

    return success_response(message=Message("inquiries.submitted"))


@public_router.get(
    "",
    response_model=APIResponse[ContactFormRead],
    summary="Get the contact form's options",
    description=(
        "Open to anonymous callers. The options a visitor picks "
        "`interested_in` from, named in the request language, and the form "
        "a submission without `type` is filed under."
    ),
)
async def get_contact_form() -> APIResponse[ContactFormRead]:
    form = ContactFormRead(interests=interest_options(list(InterestedIn)))

    return success_response(data=form, message=Message("inquiries.form_fetched"))
