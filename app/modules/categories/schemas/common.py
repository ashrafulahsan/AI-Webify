"""Validators shared by the category schemas."""

from pydantic_core import PydanticCustomError


def clean_name(value: str) -> str:
    """Collapse runs of whitespace; refuse a name that is only whitespace."""
    name = " ".join(value.split())
    if not name:
        # Translated through `validation.name_blank`.
        raise PydanticCustomError("name_blank", "The name cannot be blank.")
    return name
