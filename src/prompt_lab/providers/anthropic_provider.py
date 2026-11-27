"""Anthropic API provider. The key is read from ANTHROPIC_API_KEY and is never printed."""

from __future__ import annotations

import os
import time
from typing import Any

from prompt_lab.models import LLMRequest, LLMResponse

DEFAULT_MODEL = "claude-haiku-4-5"


class ProviderError(RuntimeError):
    pass


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        model: str | None = None,
        client: Any | None = None,
        max_api_retries: int = 3,
        sleep=time.sleep,
    ) -> None:
        self.model = model or os.environ.get("PROMPT_LAB_MODEL") or DEFAULT_MODEL
        self.max_api_retries = max_api_retries
        self._sleep = sleep
        if client is not None:
            self._client = client
            return
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ProviderError("ANTHROPIC_API_KEY is not set (use --provider mock for the demo)")
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover
            raise ProviderError("install the SDK: pip install 'prompt-lab[anthropic]'") from exc
        self._client = anthropic.Anthropic()  # takes the key from the environment

    def complete(self, request: LLMRequest) -> LLMResponse:
        last: Exception | None = None
        for attempt in range(self.max_api_retries + 1):
            try:
                msg = self._client.messages.create(
                    model=self.model,
                    system=request.system,
                    messages=[m.model_dump() for m in request.messages],
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                )
            except Exception as exc:  # network / 429 / 5xx: exponential backoff
                last = exc
                if attempt < self.max_api_retries:
                    self._sleep(2**attempt)
                continue
            text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
            usage = getattr(msg, "usage", None)
            return LLMResponse(
                text=text,
                input_tokens=getattr(usage, "input_tokens", None),
                output_tokens=getattr(usage, "output_tokens", None),
            )
        raise ProviderError(f"API error after retries: {type(last).__name__}")
