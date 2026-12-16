"""Validators shared by the category schemas."""

from pydantic_core import PydanticCustomError

from app.shared.custom_fields.constants import URL_PREFIXES


def clean_name(value: str) -> str:
    """Collapse runs of whitespace; refuse a name that is only whitespace."""
    name = " ".join(value.split())
    if not name:
        # Translated through `validation.name_blank`.
        raise PydanticCustomError("name_blank", "The name cannot be blank.")
    return name


def clean_image_url(value: str | None) -> str | None:
    """An image URL that is safe to render into an `src` attribute.

    Blank means no image. Anything else must be an upload's `/media/...`
    path or an http(s) link: a `javascript:` URL would run on the website.
    """
    if value is None:
        return None
    url = value.strip()
    if not url:
        return None
    if not url.startswith(URL_PREFIXES):
        # Translated through `validation.image_url_invalid`.
        raise PydanticCustomError(
            "image_url_invalid",
            "An image must be a link starting with http://, https:// or /.",
        )
    return url
