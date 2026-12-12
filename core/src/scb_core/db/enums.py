"""Fixed value sets stored in database columns."""

from __future__ import annotations

from enum import StrEnum


class ProviderKind(StrEnum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    GROQ = "groq"
    MISTRAL = "mistral"
    OPENROUTER = "openrouter"
    BEDROCK = "bedrock"
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"


class PriceSource(StrEnum):
    DEFAULT = "default"
    MANUAL = "manual"


class MediaKind(StrEnum):
    LOGO = "logo"
    BUBBLE_ICON = "bubble_icon"
    KNOWLEDGE_IMAGE = "knowledge_image"
    SOURCE_FILE = "source_file"  # an uploaded knowledge file, before conversion


class SourceKind(StrEnum):
    URL = "url"
    CRAWL = "crawl"
    FILE = "file"


class SourceStatus(StrEnum):
    QUEUED = "queued"
    CONVERTING = "converting"
    OCR = "ocr"
    SCREENING = "screening"
    EMBEDDING = "embedding"
    READY = "ready"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class ItemState(StrEnum):
    """Review state of a knowledge chunk or image. Only approved items reach the bot."""

    APPROVED = "approved"
    HELD = "held"
    EXCLUDED = "excluded"


class RelationMethod(StrEnum):
    """Where a knowledge-graph fact came from. Only `llm` costs anything, and it is off."""

    JSON_LD = "json_ld"
    HEADING = "heading"
    LINK = "link"
    COOCCURRENCE = "cooccurrence"
    LLM = "llm"


class RequestKind(StrEnum):
    CHAT = "chat"
    SECURITY = "security"


class UsageStage(StrEnum):
    ANSWER = "answer"
    JUDGE = "judge"
    EMBED_QUERY = "embed_query"


class TestRunStatus(StrEnum):
    __test__ = False

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BanScope(StrEnum):
    INSTALL = "install"
    BOT = "bot"


class BanKind(StrEnum):
    TEMPORARY = "temporary"
    MANUAL = "manual"
    PERMANENT = "permanent"


class AdminRole(StrEnum):
    """What a dashboard user is. Owners can do everything; custom users get a stored map."""

    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"
    CUSTOM = "custom"


class SessionRoute(StrEnum):
    """How a dashboard session was signed in: the LAN listener or the console tunnel."""

    LOCAL = "local"
    CONSOLE = "console"


class AdminArea(StrEnum):
    """One part of the dashboard that access is granted on."""

    BOTS = "bots"
    KNOWLEDGE = "knowledge"
    REQUESTS = "requests"
    BANS = "bans"
    PLAYGROUND = "playground"
    COST = "cost"
    PROVIDERS = "providers"
    SETTINGS = "settings"
    USERS = "users"


class AccessLevel(StrEnum):
    """How much a user may do in an area. Each level includes the ones before it."""

    NONE = "none"
    VIEW = "view"
    EDIT = "edit"

    def covers(self, needed: AccessLevel) -> bool:
        """True when this level is at least `needed`."""
        order = list(AccessLevel)
        return order.index(self) >= order.index(needed)
