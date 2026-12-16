"""What `own` means for a media file: the one its holder uploaded.

Registered in `app/shared/access/registry.py`, so every query on the library
made after a `media.*` check is narrowed automatically. `MediaPicker` applies
the same rule by hand, for routes guarded by another module's permission.
"""

from app.modules.media.models.media_file import MediaFile
from app.shared.access.rules import OwnerScope

MEDIA_SCOPE = OwnerScope(MediaFile.created_by)
