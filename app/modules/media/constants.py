"""Constants for the media module."""

#: Where `app/main.py` mounts the local upload directory for HTTP access.
#: `LocalStorageBackend` builds its URLs from the same constant, so the two
#: cannot drift apart.
MEDIA_MOUNT_PATH = "/media"

#: Key prefix of category images: a category's own image and the images of
#: its `image` custom fields. Named after the owning records, not the file
#: type, so each module's uploads stay in a folder of their own.
CATEGORY_SUBDIRECTORY = "categories"

#: Read size while checking an upload against the size limit.
UPLOAD_CHUNK_SIZE = 64 * 1024

#: The first bytes of each accepted image type. An upload must start with the
#: signature of the type its name claims, so a page renamed `photo.png` is
#: refused instead of being served from this origin.
IMAGE_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".gif": (b"GIF87a", b"GIF89a"),
    # RIFF, then four bytes of length, then WEBP: checked in two parts.
    ".webp": (b"RIFF",),
}
WEBP_MARKER = b"WEBP"
WEBP_MARKER_OFFSET = 8
