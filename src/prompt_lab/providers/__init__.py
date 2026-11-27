from __future__ import annotations

from prompt_lab.providers.anthropic_provider import AnthropicProvider, ProviderError
from prompt_lab.providers.base import Provider
from prompt_lab.providers.mock import MockProvider
from prompt_lab.providers.openai_provider import OpenAICompatProvider

PROVIDERS = ("mock", "anthropic", "openai")


def make_provider(name: str, model: str | None = None) -> Provider:
    if name == "mock":
        return MockProvider()
    if name == "anthropic":
        return AnthropicProvider(model=model)
    if name == "openai":
        return OpenAICompatProvider(model=model)
    raise ProviderError(f"unknown provider: {name}")


__all__ = [
    "PROVIDERS",
    "AnthropicProvider",
    "MockProvider",
    "OpenAICompatProvider",
    "Provider",
    "ProviderError",
    "make_provider",
]
