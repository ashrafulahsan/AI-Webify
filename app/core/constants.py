"""Application-wide constants shared across every module."""

from enum import StrEnum

# API
API_V1_PREFIX = "/api/v1"

# Pagination
DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

# Slugs
SLUG_MAX_LENGTH = 255

# Uploads
BYTES_PER_MB = 1024 * 1024

#: Image types an upload may be, by extension. SVG is left out on purpose:
#: it is a document that can carry script, and uploads are served from the
#: API's own origin.
ALLOWED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".gif"}
)

# Internationalization
LANGUAGE_QUERY_PARAM = "lang"
ACCEPT_LANGUAGE_HEADER = "accept-language"
CONTENT_LANGUAGE_HEADER = "content-language"


class Language(StrEnum):
    """Languages the platform serves content in."""

    EN = "en"
    BN = "bn"


DEFAULT_LANGUAGE = Language.EN
SUPPORTED_LANGUAGES: frozenset[Language] = frozenset(Language)

#: Endonyms - each language named in itself, for language switchers. Not
#: translated on purpose: a language is always offered under its own name.
LANGUAGE_NAMES: dict[Language, str] = {
    Language.EN: "English",
    Language.BN: "বাংলা",
}


class Environment(StrEnum):
    """Deployment environments the application can run in."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TESTING = "testing"


class TokenType(StrEnum):
    """JWT token flavours issued by the auth module."""

    ACCESS = "access"
    REFRESH = "refresh"


class SortOrder(StrEnum):
    """Sort direction accepted by list endpoints."""

    ASC = "asc"
    DESC = "desc"


class ErrorCode(StrEnum):
    """Machine readable error identifiers returned to clients.

    These stay English on purpose: they are for code to branch on, and the
    human-readable `message` next to them is the translated part.
    """

    BAD_REQUEST = "BAD_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT = "CONFLICT"
    #: Sign-in refused: the account is already in use on another device.
    SIGNED_IN_ELSEWHERE = "SIGNED_IN_ELSEWHERE"
    #: Sign-in refused: the account has used up its devices.
    DEVICE_LIMIT_REACHED = "DEVICE_LIMIT_REACHED"
    #: Sign-in refused: the account belongs on the other sign-in page - a
    #: customer on the admin panel, or staff on the customer dashboard.
    WRONG_PORTAL = "WRONG_PORTAL"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
