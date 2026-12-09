"""Fixed value sets stored in database columns."""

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
