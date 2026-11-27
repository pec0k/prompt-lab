"""Run a prompt version over test cases and aggregate the metrics."""

from __future__ import annotations

import math
from pathlib import Path

from prompt_lab.loader import build_request, load_cases, load_prompt
from prompt_lab.metrics import JSON_SCHEMAS, SCORERS, mean, parse_strict
from prompt_lab.models import Case, CaseResult, LLMResponse, Message, PromptSpec, RunResult
from prompt_lab.providers import Provider, ProviderError

REPAIR = (
    "Твой ответ не прошёл проверку формата (нужен один валидный JSON по схеме, без пояснений "
    "и без markdown). Верни только исправленный JSON."
)


def run_case(provider: Provider, spec: PromptSpec, case: Case) -> CaseResult:
    """One case. If the task needs JSON and the format is broken, retry up to max_retries."""
    request = build_request(spec, case)
    schema = JSON_SCHEMAS.get(spec.task)
    attempts = 0
    response: LLMResponse | None = None
    error: str | None = None
    try:
        for attempt in range(spec.max_retries + 1):
            attempts = attempt + 1
            request = request.model_copy(update={"attempt": attempt})
            response = provider.complete(request)
            if schema is None or parse_strict(response.text, schema) is not None:
                break
            if attempt < spec.max_retries:  # feed the bad answer back with a repair request
                request = request.model_copy(
                    update={
                        "messages": [
                            *request.messages,
                            Message(role="assistant", content=response.text or "(пусто)"),
                            Message(role="user", content=REPAIR),
                        ]
                    }
                )
    except ProviderError as exc:
        error = str(exc)
    output = response.text if response else ""
    outcome = SCORERS[spec.task](output, case)
    tokens = (
        response.output_tokens
        if response and response.output_tokens is not None
        else math.ceil(len(output) / 4)
    )
    return CaseResult(
        case_id=case.id,
        tags=case.tags,
        output=output,
        attempts=attempts,
        chars=len(output),
        tokens=tokens,
        valid_json=outcome.valid_json,
        scores=outcome.scores,
        error=error,
    )


def aggregate(results: list[CaseResult]) -> dict[str, float | None]:
    metrics: dict[str, float | None] = {}
    if any(r.valid_json is not None for r in results):
        metrics["valid_json"] = mean(
            [float(r.valid_json) for r in results if r.valid_json is not None]
        )
    names = [k for r in results[:1] for k in r.scores]
    for name in names:
        metrics[name] = mean([r.scores.get(name) for r in results])
    metrics["attempts"] = mean([float(r.attempts) for r in results])
    metrics["chars"] = mean([float(r.chars) for r in results])
    metrics["tokens"] = mean([float(r.tokens) for r in results])
    return metrics


def run_version(
    root: Path, provider: Provider, task: str, version: str, limit: int | None = None
) -> RunResult:
    spec = load_prompt(root, task, version)
    cases = load_cases(root, task)[:limit]
    results = [run_case(provider, spec, c) for c in cases]
    return RunResult(
        task=task,
        version=version,
        provider=provider.name,
        model=provider.model,
        results=results,
        metrics=aggregate(results),
    )
