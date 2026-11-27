"""Data models shared by the whole framework."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

TASKS = ("extraction", "classification", "summarization", "rewrite", "injection")


class PromptSpec(BaseModel):
    """One version of a prompt, loaded from prompts/<task>/<version>.yaml."""

    task: str
    version: str
    title: str
    changelog: str = Field(min_length=10)
    system: str
    user: str
    examples: list[dict[str, str]] = Field(default_factory=list)  # few-shot pairs
    temperature: float = 0.0
    max_tokens: int = 600
    max_retries: int = 0  # retries on invalid output format


class Case(BaseModel):
    """A single test case. `expected` depends on the task."""

    id: str
    tags: list[str] = Field(default_factory=list)
    input: str
    params: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    system: str
    messages: list[Message]
    temperature: float = 0.0
    max_tokens: int = 600
    # Metadata. Real providers ignore it, the mock uses it to emulate a model.
    task: str = ""
    version: str = ""
    case_id: str = ""
    input_text: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    attempt: int = 0


class LLMResponse(BaseModel):
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class CaseResult(BaseModel):
    case_id: str
    tags: list[str]
    output: str
    attempts: int
    chars: int
    tokens: int
    valid_json: bool | None  # None: the task has no JSON output
    scores: dict[str, float | None]
    error: str | None = None


class RunResult(BaseModel):
    task: str
    version: str
    provider: str
    model: str
    results: list[CaseResult]
    metrics: dict[str, float | None]
    # 95% bootstrap CI of each metric (over cases) and the number of cases behind each metric
    ci: dict[str, tuple[float, float] | None] = Field(default_factory=dict)
    n: dict[str, int] = Field(default_factory=dict)


class Bundle(BaseModel):
    """Everything one `compare` run produces; stored as JSON, the report is rendered from it."""

    provider: str
    model: str
    created: str
    workers: int = 1
    n_boot: int = 1000
    judge_provider: str | None = None
    judge_model: str | None = None
    cache_hits: int = 0
    cache_misses: int = 0
    runs: dict[str, dict[str, RunResult]]
    calibration: dict[str, Any] | None = None
    judge_agreement: dict[str, float | None] = Field(default_factory=dict)
