"""OpenAI-compatible provider (chat/completions) over httpx.

Configuration from the environment: AI_COMPAT_API_KEY (or OPENAI_API_KEY), AI_COMPAT_BASE_URL,
PROMPT_LAB_MODEL. The key lives only in the HTTP client header; it is never logged, cached,
stored in reports or included in error messages.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

import httpx

from prompt_lab.models import LLMRequest, LLMResponse
from prompt_lab.providers.anthropic_provider import ProviderError

DEFAULT_BASE_URL = "https://api.openai.com/v1"
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class OpenAICompatProvider:
    name = "openai"

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        client: httpx.Client | None = None,
        max_api_retries: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 120.0,
    ) -> None:
        self.model = model or os.environ.get("PROMPT_LAB_MODEL") or ""
        self.base_url = (
            base_url or os.environ.get("AI_COMPAT_BASE_URL") or DEFAULT_BASE_URL
        ).rstrip("/")
        self.max_api_retries = max_api_retries
        self._sleep = sleep
        if client is not None:
            self._client = client
            return
        key = os.environ.get("AI_COMPAT_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("AI_COMPAT_API_KEY is not set (use --provider mock for the demo)")
        self._client = httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=timeout)

    def list_models(self) -> list[str]:
        resp = self._client.get(f"{self.base_url}/models")
        if resp.status_code != 200:
            raise ProviderError(f"GET /models: HTTP {resp.status_code}")
        return sorted(str(m.get("id")) for m in resp.json().get("data", []))

    def complete(self, request: LLMRequest) -> LLMResponse:
        if not self.model:
            raise ProviderError("model is not set (--model or PROMPT_LAB_MODEL)")
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": request.system}]
            + [m.model_dump() for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        last = "unknown"
        for attempt in range(self.max_api_retries + 1):
            try:
                resp = self._client.post(f"{self.base_url}/chat/completions", json=body)
            except httpx.TransportError as exc:
                last = type(exc).__name__
            else:
                if resp.status_code == 200:
                    return self._parse(resp)
                last = f"HTTP {resp.status_code}"
                if resp.status_code not in RETRY_STATUS:
                    raise ProviderError(last)
            if attempt < self.max_api_retries:
                self._sleep(min(2**attempt, 30))  # exponential backoff
        raise ProviderError(f"API error after retries: {last}")

    @staticmethod
    def _parse(resp: httpx.Response) -> LLMResponse:
        try:
            data = resp.json()
            text = data["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("unexpected response format") from exc
        usage = data.get("usage") or {}
        return LLMResponse(
            text=str(text),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )
