"""The support desk's statistics."""

import uuid

from pydantic import BaseModel, Field


class CountByKey(BaseModel):
    """A labelled tally."""

    key: str = Field(description="The value counted, for code.")
    label: str = Field(description="Its name, in the reader's language.")
    count: int


class CategoryCount(CountByKey):
    category_id: uuid.UUID | None = Field(
        default=None, description="Null for tickets under no category."
    )


class TicketStatistics(BaseModel):
    """The desk's dashboard in one payload.

    Durations come in seconds, to compute with, and in hours rounded to two
    places, to show; each is null until there is something to average.
    """

    total_tickets: int
    open_tickets: int = Field(description="Everything not resolved or closed.")
    in_progress_tickets: int
    resolved_tickets: int
    closed_tickets: int
    escalated_tickets: int
    unassigned_tickets: int = Field(
        description="Unfinished tickets nobody owns: the backlog to triage."
    )
    reopened_tickets: int

    average_response_seconds: float | None = None
    average_response_hours: float | None = None
    average_resolution_seconds: float | None = None
    average_resolution_hours: float | None = None
    average_satisfaction: float | None = Field(
        default=None, description="Mean rating out of 5, over rated tickets."
    )

    by_status: list[CountByKey] = Field(default_factory=list)
    by_priority: list[CountByKey] = Field(default_factory=list)
    by_category: list[CategoryCount] = Field(default_factory=list)
