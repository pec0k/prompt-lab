"""Run a prompt version over test cases (in parallel) and aggregate the metrics."""

from __future__ import annotations

import math
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from prompt_lab.judge import Judge
from prompt_lab.loader import build_request, load_cases, load_prompt
from prompt_lab.metrics import JSON_SCHEMAS, SCORERS, mean, parse_strict
from prompt_lab.models import Case, CaseResult, LLMResponse, Message, PromptSpec, RunResult
from prompt_lab.providers import Provider, ProviderError
from prompt_lab.stats import bootstrap_ci

REPAIR = (
    "Твой ответ не прошёл проверку формата (нужен один валидный JSON по схеме, без пояснений "
    "и без markdown). Верни только исправленный JSON."
)


def run_case(
    provider: Provider, spec: PromptSpec, case: Case, judge: Judge | None = None
) -> CaseResult:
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
    scores = dict(outcome.scores)
    if judge is not None and error is None:
        j = judge.score_case(spec.task, case, output)
        if spec.task in ("summarization", "rewrite"):
            scores["judge_score"] = j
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
        scores=scores,
        error=error,
    )


def aggregate(
    results: list[CaseResult], n_boot: int = 1000, seed: int = 0
) -> tuple[dict[str, float | None], dict[str, tuple[float, float] | None], dict[str, int]]:
    """Means, bootstrap CIs and sample sizes for every metric."""
    columns: dict[str, list[float | None]] = {}
    if any(r.valid_json is not None for r in results):
        columns["valid_json"] = [
            None if r.valid_json is None else float(r.valid_json) for r in results
        ]
    for r in results:
        for k in r.scores:
            columns.setdefault(k, [])
    for k in list(columns):
        if k != "valid_json":
            columns[k] = [r.scores.get(k) for r in results]
    columns["attempts"] = [float(r.attempts) for r in results]
    columns["chars"] = [float(r.chars) for r in results]
    columns["tokens"] = [float(r.tokens) for r in results]
    metrics: dict[str, float | None] = {}
    ci: dict[str, tuple[float, float] | None] = {}
    n: dict[str, int] = {}
    for k, col in columns.items():
        vals = [v for v in col if v is not None]
        metrics[k] = mean(col)
        ci[k] = bootstrap_ci(vals, n_boot, seed)
        n[k] = len(vals)
    return metrics, ci, n


def run_version(
    root: Path,
    provider: Provider,
    task: str,
    version: str,
    limit: int | None = None,
    workers: int = 1,
    judge: Judge | None = None,
    n_boot: int = 1000,
    on_done: Callable[[int, int], None] | None = None,
) -> RunResult:
    """`workers` caps the number of simultaneous requests (thread pool)."""
    spec = load_prompt(root, task, version)
    cases = load_cases(root, task)[:limit]
    done = 0

    def work(case: Case) -> CaseResult:
        nonlocal done
        res = run_case(provider, spec, case, judge)
        done += 1
        if on_done:
            on_done(done, len(cases))
        return res

    if workers <= 1:
        results = [work(c) for c in cases]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(work, cases))  # order of cases is preserved
    metrics, ci, n = aggregate(results, n_boot)
    return RunResult(
        task=task,
        version=version,
        provider=provider.name,
        model=provider.model,
        results=results,
        metrics=metrics,
        ci=ci,
        n=n,
    )
