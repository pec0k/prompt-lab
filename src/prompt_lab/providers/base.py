from __future__ import annotations

from typing import Protocol

from prompt_lab.models import LLMRequest, LLMResponse


class Provider(Protocol):
    name: str
    model: str

    def complete(self, request: LLMRequest) -> LLMResponse: ...
