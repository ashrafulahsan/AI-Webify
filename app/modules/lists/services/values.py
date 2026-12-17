"""Checking an item's answers against its list's fields.

The heart of the module, as `_resolve_values` is of bwin's master CRUD. An
answer is a row in `list_item_values`, and a foreign key can only say "some
field", never "a field of this item's list". That, together with "every
required field was answered" and "the answer parses as its type", is what
keeps a list from becoming a bag of unchecked strings, so it is checked on
every write. The per-type checks are the shared custom-field rules, so a list
answer and a category's custom field accept and store values the same way.
"""

from collections.abc import Iterable, Sequence

from app.core.exceptions import BadRequestException
from app.core.i18n import Message
from app.modules.lists.labels import list_field_name
from app.modules.lists.models.list_field import ListField
from app.modules.lists.repositories.list_item import ResolvedValue
from app.modules.lists.schemas.list_item import ListItemValueInput
from app.shared.custom_fields import FieldType, clean_value


def resolve_values(
    fields: Sequence[ListField],
    submitted: Sequence[ListItemValueInput],
    *,
    list_name: str,
) -> list[ResolvedValue]:
    """The answers to store for `submitted`, checked against `fields`.

    `fields` is every live field of the item's list. Four things are wrong
    with a submission and all four are caught here: naming a field the list
    does not have, answering a field twice, answering an inactive field, and
    leaving a required one blank. Each answer is then checked and normalized
    against its field's type and options.

    A blank answer is left out: it is stored as no answer at all, so a row
    always holds a value, and an emptied answer does not keep its field
    "answered" - which would block deleting the field or changing its type.
    """
    by_id = {field.id: field for field in fields}
    by_key = {field.field_key: field for field in fields}
    seen: set = set()
    resolved: list[ResolvedValue] = []

    for answer in submitted:
        field = (
            by_id.get(answer.field_id)
            if answer.field_id is not None
            else by_key.get(answer.field_key or "")
        )
        if field is None:
            named = str(answer.field_id) if answer.field_id else answer.field_key
            raise BadRequestException(
                Message("lists.field_not_in_list", field=named, list=list_name)
            )

        name = list_field_name(field)
        if field.id in seen:
            raise BadRequestException(Message("lists.field_repeated", field=name))
        seen.add(field.id)

        if not field.is_active:
            raise BadRequestException(Message("lists.field_inactive", field=name))

        value = clean_value(
            FieldType(field.field_type), name, answer.value, field.options
        )
        if value is not None:
            resolved.append((field, value))

    answered = {field.id for field, _ in resolved}
    missing = [
        list_field_name(field)
        for field in fields
        if field.is_active and field.field_requiredness and field.id not in answered
    ]
    if missing:
        raise BadRequestException(
            Message("lists.field_required", fields=missing, list=list_name)
        )
    return resolved


def describe_answers(values: Iterable[ResolvedValue]) -> dict[str, str]:
    """Answers keyed by field key, for the activity log.

    Keys rather than ids: an audit entry must stay readable after the field
    is long gone.
    """
    return {field.field_key: value for field, value in values}
