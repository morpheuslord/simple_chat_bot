"""Turns stored provider config into native Pydantic AI model objects."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.bedrock import BedrockConverseModel
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.models.mistral import MistralModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.bedrock import BedrockProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.groq import GroqProvider
from pydantic_ai.providers.mistral import MistralProvider
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.settings import ModelSettings

from scb_core.bots import ModelRef
from scb_core.db.enums import ProviderKind
from scb_core.llm.prices import PriceBook
from scb_core.llm.providers import ProviderConfig, ProviderSource


class ModelUnavailable(Exception):
    """The model can't be built: unknown or disabled provider, or bad config."""


class ModelNotSinglePassCapable(ModelUnavailable):
    """The model always thinks, so it can't be used in single-pass mode."""


class ModelCallLimits(BaseModel):
    """Per-call caps applied to every model the factory builds."""

    model_config = ConfigDict(frozen=True)

    max_output_tokens: int = Field(default=400, ge=1, le=32_000)
    timeout_s: float = Field(default=15, gt=0, le=300)


@dataclass(frozen=True)
class ModelChoice:
    """One concrete provider + model, and whether it can run with thinking off.

    `catalog_priced` says whether Pydantic AI can price it (genai-prices),
    which is what a run's `cost_limit` needs to be enforceable.
    """

    provider_kind: ProviderKind
    model_name: str
    single_pass_capable: bool
    catalog_priced: bool = False


@dataclass(frozen=True)
class BuiltModel:
    """A ready Pydantic AI model plus what it was built from (primary first)."""

    model: Model
    choices: tuple[ModelChoice, ...]

    @property
    def primary(self) -> ModelChoice:
        return self.choices[0]

    @property
    def cost_limit_enforceable(self) -> bool:
        return all(c.catalog_priced for c in self.choices)

    def choice_for(self, response_model_name: str | None) -> ModelChoice:
        """Which configured model produced a response, so it is priced right.

        Providers often answer with a dated name ("gpt-x-2026-01-01"), so a
        prefix match is enough. Unknown names fall back to the primary.
        """
        if response_model_name:
            for choice in self.choices:
                if response_model_name.startswith(choice.model_name):
                    return choice
        return self.primary


class ModelFactory:
    """Builds native Pydantic AI models with thinking off and tight limits.

    Each provider kind maps to its native model class (OpenAI Responses API,
    Anthropic Messages API, Gemini API, ...). The generic OpenAI-compatible
    class is used only for custom endpoints. Built models are cached because
    each one owns an HTTP connection pool.
    """

    def __init__(
        self, providers: ProviderSource, prices: PriceBook | None = None, cache_size: int = 64
    ) -> None:
        self._providers = providers
        self._prices = prices or PriceBook()
        self._cache_size = cache_size
        self._cache: OrderedDict[tuple[Any, ...], BuiltModel] = OrderedDict()

    async def build(
        self,
        ref: ModelRef,
        limits: ModelCallLimits,
        fallback: ModelRef | None = None,
        require_single_pass: bool = True,
    ) -> BuiltModel:
        """Build the model for `ref`, wrapped in a FallbackModel when one is given.

        Raises `ModelUnavailable` for missing providers and
        `ModelNotSinglePassCapable` when a model can't turn thinking off.
        """
        refs = [ref] if fallback is None else [ref, fallback]
        configs = [await self._config(r) for r in refs]
        key = (
            tuple((c.id, c.revision, r.model_name) for c, r in zip(configs, refs, strict=True)),
            limits,
            require_single_pass,
        )
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        has_fallback = fallback is not None
        models: list[Model] = []
        choices: list[ModelChoice] = []
        for config, model_ref in zip(configs, refs, strict=True):
            model, choice = self._configured_model(
                config, model_ref.model_name, limits, has_fallback
            )
            if require_single_pass and not choice.single_pass_capable:
                raise ModelNotSinglePassCapable(f"{config.kind}:{model_ref.model_name}")
            models.append(model)
            choices.append(choice)

        built = BuiltModel(
            model=FallbackModel(*models) if has_fallback else models[0],
            choices=tuple(choices),
        )
        self._cache[key] = built
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return built

    async def describe(self, ref: ModelRef) -> ModelChoice:
        """Report a model's capabilities without caching it (for the dashboard)."""
        config = await self._config(ref)
        _, choice = self._configured_model(config, ref.model_name, ModelCallLimits(), False)
        return choice

    def native_model(
        self, config: ProviderConfig, model_name: str, settings: ModelSettings | None = None
    ) -> Model:
        """The native Pydantic AI model class for this provider kind."""
        creds = config.credentials
        api_key = creds.api_key.get_secret_value() if creds.api_key else None
        base_url = config.base_url or None
        match config.kind:
            case ProviderKind.OPENAI:
                return OpenAIResponsesModel(
                    model_name,
                    provider=OpenAIProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.ANTHROPIC:
                return AnthropicModel(
                    model_name,
                    provider=AnthropicProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.GOOGLE:
                return GoogleModel(
                    model_name,
                    provider=GoogleProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.GROQ:
                return GroqModel(
                    model_name,
                    provider=GroqProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.MISTRAL:
                return MistralModel(
                    model_name,
                    provider=MistralProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.OPENROUTER:
                return OpenRouterModel(
                    model_name,
                    provider=OpenRouterProvider(api_key=api_key, base_url=base_url),
                    settings=settings,
                )
            case ProviderKind.BEDROCK:
                return BedrockConverseModel(
                    model_name, provider=self._bedrock_provider(config), settings=settings
                )
            case ProviderKind.OLLAMA:
                if not base_url:
                    raise ModelUnavailable("ollama needs a base_url")
                return OllamaModel(
                    model_name,
                    provider=OllamaProvider(base_url=base_url, api_key=api_key),
                    settings=settings,
                )
            case ProviderKind.OPENAI_COMPATIBLE:
                if not base_url:
                    raise ModelUnavailable("openai_compatible needs a base_url")
                return OpenAIChatModel(
                    model_name,
                    provider=OpenAICompatibleProvider(
                        config.name or "custom", base_url=base_url, api_key=api_key
                    ),
                    settings=settings,
                )
        raise ModelUnavailable(f"unknown provider kind {config.kind!r}")  # pragma: no cover

    def call_settings(
        self, kind: ProviderKind, model: Model, limits: ModelCallLimits, has_fallback: bool
    ) -> ModelSettings:
        """Settings for one quick call: thinking off, output cap, timeouts.

        The unified `thinking=False` lets Pydantic AI pick the right wire value
        per model (OpenAI `reasoning.effort='none'`, Groq/Mistral/Bedrock/
        OpenRouter equivalents). Anthropic and Gemini also get their explicit
        native "off" switch. SDK retries are 0 when a fallback model exists so
        the fallback takes over at once.
        """
        settings: dict[str, Any] = {
            "thinking": False,
            "max_tokens": limits.max_output_tokens,
            "timeout": limits.timeout_s,
            "request_timeout": limits.timeout_s,
        }
        if has_fallback:
            settings["max_retries"] = 0
        if kind is ProviderKind.ANTHROPIC:
            anthropic: AnthropicModelSettings = {"anthropic_thinking": {"type": "disabled"}}
            settings.update(anthropic)
        elif kind is ProviderKind.GOOGLE and self.can_disable_thinking(kind, model):
            google: GoogleModelSettings = {"google_thinking_config": {"thinking_budget": 0}}
            settings.update(google)
        return cast(ModelSettings, settings)

    @staticmethod
    def can_disable_thinking(kind: ProviderKind, model: Model) -> bool:
        """Whether this model can run with no thinking at all.

        Models whose profile says thinking is always on (OpenAI o-series and
        gpt-5, gpt-oss, Gemini 2.5 Pro/Flash) can only lower the effort. Gemini
        3+ models express "off" as their lowest thinking level, so they still
        think unless their profile says a zero budget turns it off.
        """
        profile: dict[str, Any] = dict(model.profile)
        if profile.get("thinking_always_enabled", False):
            return False
        if kind is ProviderKind.GOOGLE:
            uses_levels = profile.get("google_supports_thinking_level", True)
            zero_budget_off = profile.get("google_disables_thinking_with_zero_budget", False)
            if uses_levels and not zero_budget_off and profile.get("supports_thinking", False):
                return False
        return True

    @staticmethod
    def _bedrock_provider(config: ProviderConfig) -> BedrockProvider:
        """Bedrock takes either a Bedrock API key or AWS access keys."""
        creds = config.credentials
        base_url = config.base_url or None
        if creds.api_key is not None:
            return BedrockProvider(
                api_key=creds.api_key.get_secret_value(),
                region_name=creds.region,
                base_url=base_url,
            )
        secret = creds.secret_access_key
        token = creds.session_token
        return BedrockProvider(
            aws_access_key_id=creds.access_key_id,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            aws_session_token=token.get_secret_value() if token else None,
            region_name=creds.region,
            base_url=base_url,
        )

    async def _config(self, ref: ModelRef) -> ProviderConfig:
        config = await self._providers.get(ref.provider_id)
        if config is None or not config.enabled:
            raise ModelUnavailable("provider missing or disabled")
        if not ref.model_name.strip():
            raise ModelUnavailable("empty model name")
        return config

    def _configured_model(
        self, config: ProviderConfig, model_name: str, limits: ModelCallLimits, has_fallback: bool
    ) -> tuple[Model, ModelChoice]:
        try:
            probe = self.native_model(config, model_name)
            capable = self.can_disable_thinking(config.kind, probe)
            settings = self.call_settings(config.kind, probe, limits, has_fallback)
            model = self.native_model(config, model_name, settings)
        except ModelUnavailable:
            raise
        except Exception as exc:  # SDK constructors raise many types on bad config
            raise ModelUnavailable(f"cannot build {config.kind} model") from exc
        priced = self._prices.default_price(config.kind, model_name) is not None
        return model, ModelChoice(config.kind, model_name, capable, priced)
