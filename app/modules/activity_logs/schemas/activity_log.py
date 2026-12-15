"""Response schemas for the activity log.

Read-only throughout. There is no create or update schema here, and that is
not an omission: entries are written by `ActivityLogService` from inside the
services that made the change, and an endpoint that accepted a hand-written
audit row would make the whole trail deniable.

The text an entry shows is translated on the way out: `description` is
rendered again from `description_key` in the reader's language, and the
action, module and status come with display labels from the `translations`
table. An entry written without a key keeps the sentence it was stored with.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from app.core.i18n import Message, key_segment


class _Localized(BaseModel):
    """The fields and translation step both read schemas share."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    user_name: str | None
    role_name: str | None
    action: str
    action_label: str = ""
    module: str
    module_label: str = ""
    entity_type: str | None
    entity_id: str | None
    description: str
    description_key: str | None = None
    description_params: dict[str, Any] | None = None
    status: str
    status_label: str = ""
    ip_address: str | None
    created_at: datetime

    @model_validator(mode="after")
    def _translate(self) -> "_Localized":
        if self.description_key:
            self.description = Message.from_stored(
                self.description_key, self.description_params
            ).render()
        self.action_label = Message(
            f"labels.activity_action.{key_segment(self.action)}"
        ).render()
        self.module_label = Message(
            f"labels.activity_module.{key_segment(self.module)}"
        ).render()
        self.status_label = Message(
            f"labels.activity_status.{key_segment(self.status)}"
        ).render()
        return self


class ActivityLogRead(_Localized):
    """One entry, in full."""

    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None

    user_agent: str | None
    request_method: str | None
    request_url: str | None


class ActivityLogSummary(_Localized):
    """An entry as it appears in a listing: who, what, when.

    The request metadata and the value diffs are left out - they are what the
    detail view is for, and a page of fifty entries carrying two JSONB blobs
    each is a slow response nobody reads.
    """
