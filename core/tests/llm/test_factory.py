"""ModelFactory: native classes, thinking off, limits, fallback, caching."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.bedrock import BedrockConverseModel
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.models.mistral import MistralModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from scb_core.bots import ModelRef
from scb_core.db.enums import ProviderKind
from scb_core.llm.factory import (
    ModelCallLimits,
    ModelFactory,
    ModelNotSinglePassCapable,
    ModelUnavailable,
)
from scb_core.llm.providers import ProviderConfig, ProviderCredentials

from .conftest import InMemoryProviders


def _config(kind: ProviderKind, **extra: Any) -> ProviderConfig:
    creds = extra.pop("credentials", ProviderCredentials(api_key=SecretStr("test-key")))
    return ProviderConfig(id=uuid4(), kind=kind, credentials=creds, **extra)


def _factory(*configs: ProviderConfig) -> tuple[ModelFactory, InMemoryProviders]:
    source = InMemoryProviders(*configs)
    return ModelFactory(source), source


def _ref(config: ProviderConfig, name: str) -> ModelRef:
    return ModelRef(provider_id=config.id, model_name=name)


@pytest.mark.parametrize(
    ("kind", "model_name", "extra", "expected"),
    [
        (ProviderKind.OPENAI, "gpt-4.1-mini", {}, OpenAIResponsesModel),
        (ProviderKind.ANTHROPIC, "claude-haiku-4-5", {}, AnthropicModel),
        (ProviderKind.GOOGLE, "gemini-2.5-flash-lite", {}, GoogleModel),
        (ProviderKind.GROQ, "llama-3.3-70b-versatile", {}, GroqModel),
        (ProviderKind.MISTRAL, "mistral-small-latest", {}, MistralModel),
        (ProviderKind.OPENROUTER, "openai/gpt-4o-mini", {}, OpenRouterModel),
        (
            ProviderKind.BEDROCK,
            "anthropic.claude-3-haiku-20240307-v1:0",
            {
                "credentials": ProviderCredentials(
                    aws_access_key_id="AKIDTEST",
                    aws_secret_access_key=SecretStr("secret"),
                    region="us-east-1",
                )
            },
            BedrockConverseModel,
        ),
        (ProviderKind.OLLAMA, "llama3.2", {"base_url": "http://ollama:11434/v1"}, OllamaModel),
        (
            ProviderKind.OPENAI_COMPATIBLE,
            "my-model",
            {"base_url": "http://vllm:8000/v1"},
            OpenAIChatModel,
        ),
    ],
)
async def test_each_kind_uses_its_native_model_class(
    kind: ProviderKind, model_name: str, extra: dict[str, Any], expected: type
) -> None:
    config = _config(kind, **extra)
    factory, _ = _factory(config)
    built = await factory.build(_ref(config, model_name), ModelCallLimits())
    assert type(built.model) is expected
    assert built.primary.provider_kind is kind
    assert built.primary.model_name == model_name


async def test_settings_turn_thinking_off_and_cap_output() -> None:
    config = _config(ProviderKind.OPENAI)
    factory, _ = _factory(config)
    limits = ModelCallLimits(max_output_tokens=123, timeout_s=9)
    built = await factory.build(_ref(config, "gpt-5.1-mini"), limits)
    settings = dict(built.model.settings or {})
    assert settings["thinking"] is False
    assert settings["max_tokens"] == 123
    assert settings["timeout"] == 9
    assert settings["request_timeout"] == 9
    assert "max_retries" not in settings


async def test_anthropic_gets_explicit_thinking_disabled() -> None:
    config = _config(ProviderKind.ANTHROPIC)
    factory, _ = _factory(config)
    built = await factory.build(_ref(config, "claude-haiku-4-5"), ModelCallLimits())
    settings = dict(built.model.settings or {})
    assert settings["anthropic_thinking"] == {"type": "disabled"}
    assert settings["thinking"] is False


async def test_gemini_flash_lite_gets_zero_thinking_budget() -> None:
    config = _config(ProviderKind.GOOGLE)
    factory, _ = _factory(config)
    built = await factory.build(_ref(config, "gemini-2.5-flash-lite"), ModelCallLimits())
    settings = dict(built.model.settings or {})
    assert settings["google_thinking_config"] == {"thinking_budget": 0}
    assert built.primary.single_pass_capable


@pytest.mark.parametrize(
    ("kind", "model_name"),
    [
        (ProviderKind.OPENAI, "o4-mini"),
        (ProviderKind.OPENAI, "gpt-5-mini"),
        (ProviderKind.GOOGLE, "gemini-2.5-pro"),
        (ProviderKind.GOOGLE, "gemini-3-flash-preview"),
        (ProviderKind.GROQ, "openai/gpt-oss-20b"),
    ],
)
async def test_always_thinking_models_are_refused_in_single_pass(
    kind: ProviderKind, model_name: str
) -> None:
    config = _config(kind)
    factory, _ = _factory(config)
    with pytest.raises(ModelNotSinglePassCapable):
        await factory.build(_ref(config, model_name), ModelCallLimits())
    choice = await factory.describe(_ref(config, model_name))
    assert choice.single_pass_capable is False
    built = await factory.build(
        _ref(config, model_name), ModelCallLimits(), require_single_pass=False
    )
    assert built.primary.single_pass_capable is False


@pytest.mark.parametrize(
    ("kind", "model_name"),
    [
        (ProviderKind.OPENAI, "gpt-4.1-mini"),
        (ProviderKind.OPENAI, "gpt-5.1-mini"),
        (ProviderKind.ANTHROPIC, "claude-haiku-4-5"),
        (ProviderKind.GROQ, "llama-3.3-70b-versatile"),
        (ProviderKind.MISTRAL, "mistral-small-latest"),
    ],
)
async def test_models_that_can_stop_thinking_are_capable(
    kind: ProviderKind, model_name: str
) -> None:
    config = _config(kind)
    factory, _ = _factory(config)
    assert (await factory.describe(_ref(config, model_name))).single_pass_capable


async def test_fallback_wraps_both_and_turns_sdk_retries_off() -> None:
    main = _config(ProviderKind.OPENAI)
    backup = _config(ProviderKind.ANTHROPIC)
    factory, _ = _factory(main, backup)
    built = await factory.build(
        _ref(main, "gpt-4.1-mini"), ModelCallLimits(), fallback=_ref(backup, "claude-haiku-4-5")
    )
    assert isinstance(built.model, FallbackModel)
    assert [c.provider_kind for c in built.choices] == [ProviderKind.OPENAI, ProviderKind.ANTHROPIC]
    for inner in built.model.models:
        assert dict(inner.settings or {})["max_retries"] == 0


async def test_choice_for_matches_dated_response_names() -> None:
    main = _config(ProviderKind.OPENAI)
    backup = _config(ProviderKind.ANTHROPIC)
    factory, _ = _factory(main, backup)
    built = await factory.build(
        _ref(main, "gpt-4.1-mini"), ModelCallLimits(), fallback=_ref(backup, "claude-haiku-4-5")
    )
    assert built.choice_for("claude-haiku-4-5-20251001").provider_kind is ProviderKind.ANTHROPIC
    assert built.choice_for("gpt-4.1-mini-2025-04-14").provider_kind is ProviderKind.OPENAI
    assert built.choice_for("something-else") == built.primary
    assert built.choice_for(None) == built.primary


async def test_built_models_are_cached_until_the_provider_changes() -> None:
    config = _config(ProviderKind.OPENAI, revision="1")
    factory, source = _factory(config)
    first = await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())
    second = await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())
    assert first is second
    source.configs[config.id] = config.model_copy(update={"revision": "2"})
    third = await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())
    assert third is not first
    other_limits = await factory.build(
        _ref(config, "gpt-4.1-mini"), ModelCallLimits(max_output_tokens=50)
    )
    assert other_limits is not third


async def test_cache_is_bounded() -> None:
    config = _config(ProviderKind.OPENAI)
    factory = ModelFactory(InMemoryProviders(config), cache_size=2)
    first = await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())
    await factory.build(_ref(config, "gpt-4.1-nano"), ModelCallLimits())
    await factory.build(_ref(config, "gpt-4o-mini"), ModelCallLimits())
    again = await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())
    assert again is not first


async def test_unknown_provider_is_unavailable() -> None:
    factory, _ = _factory()
    with pytest.raises(ModelUnavailable):
        await factory.build(ModelRef(provider_id=uuid4(), model_name="x"), ModelCallLimits())


async def test_disabled_provider_is_unavailable() -> None:
    config = _config(ProviderKind.OPENAI, enabled=False)
    factory, _ = _factory(config)
    with pytest.raises(ModelUnavailable):
        await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())


@pytest.mark.parametrize("name", ["   ", "\t"])
async def test_blank_model_name_is_unavailable(name: str) -> None:
    config = _config(ProviderKind.OPENAI)
    factory, _ = _factory(config)
    with pytest.raises(ModelUnavailable):
        await factory.build(_ref(config, name), ModelCallLimits())


@pytest.mark.parametrize("kind", [ProviderKind.OLLAMA, ProviderKind.OPENAI_COMPATIBLE])
async def test_self_hosted_kinds_need_a_base_url(kind: ProviderKind) -> None:
    config = _config(kind)
    factory, _ = _factory(config)
    with pytest.raises(ModelUnavailable):
        await factory.build(_ref(config, "m"), ModelCallLimits())


async def test_missing_fallback_provider_is_unavailable() -> None:
    config = _config(ProviderKind.OPENAI)
    factory, _ = _factory(config)
    with pytest.raises(ModelUnavailable):
        await factory.build(
            _ref(config, "gpt-4.1-mini"),
            ModelCallLimits(),
            fallback=ModelRef(provider_id=UUID(int=0), model_name="x"),
        )


async def test_sdk_constructor_errors_become_unavailable() -> None:
    config = _config(ProviderKind.OPENAI, credentials=ProviderCredentials())
    factory, _ = _factory(config)
    # No key and no OPENAI_API_KEY: the SDK refuses, we report unavailable.
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("OPENAI_API_KEY", raising=False)
        with pytest.raises(ModelUnavailable):
            await factory.build(_ref(config, "gpt-4.1-mini"), ModelCallLimits())


@pytest.mark.parametrize(
    "limits", [{"max_output_tokens": 0}, {"max_output_tokens": -5}, {"timeout_s": 0}]
)
def test_limits_reject_nonsense(limits: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ModelCallLimits(**limits)


def test_secret_never_shows_in_config_repr() -> None:
    config = _config(ProviderKind.OPENAI)
    assert "test-key" not in repr(config)
    assert "test-key" not in config.model_dump_json()


async def test_catalog_pricing_decides_whether_cost_limits_apply() -> None:
    priced = _config(ProviderKind.ANTHROPIC)
    local = _config(ProviderKind.OLLAMA, base_url="http://ollama:11434/v1")
    factory, _ = _factory(priced, local)
    built = await factory.build(_ref(priced, "claude-haiku-4-5"), ModelCallLimits())
    assert built.cost_limit_enforceable
    mixed = await factory.build(
        _ref(priced, "claude-haiku-4-5"), ModelCallLimits(), fallback=_ref(local, "llama3.2")
    )
    assert not mixed.cost_limit_enforceable
