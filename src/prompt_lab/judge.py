"""LLM-as-judge: an extra metric next to the string metrics, plus calibration.

The judge is an independent prompt (prompts/judge/rubric.yaml) and may run on a different, stronger
model than the one under test. It is applied only to tasks where string metrics are weak
(summarization, rewrite). Calibration compares the judge with examples that have a known grade
(cases/judge_calibration.jsonl). The grades there were set by the author: a small, subjective set.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from pydantic import BaseModel

from prompt_lab.loader import render
from prompt_lab.metrics import mean
from prompt_lab.models import Case, CaseResult, LLMRequest, Message, RunResult
from prompt_lab.providers import Provider, ProviderError
from prompt_lab.stats import pearson, spearman

JUDGED_TASKS = ("summarization", "rewrite")


class JudgeSpec(BaseModel):
    version: str
    changelog: str
    system: str
    user: str
    rubrics: dict[str, str]


class CalibrationItem(BaseModel):
    id: str
    task: str
    source: str
    params: dict[str, object] = {}
    answer: str
    human_score: int


class CalibrationResult(BaseModel):
    n: int
    n_scored: int
    mae: float | None  # mean absolute error on the 1..5 scale
    within_one: float | None  # share of items where |judge - human| <= 1
    spearman: float | None
    items: list[dict[str, object]]


def load_judge_spec(root: Path) -> JudgeSpec:
    path = root / "prompts" / "judge" / "rubric.yaml"
    return JudgeSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_calibration(root: Path) -> list[CalibrationItem]:
    path = root / "cases" / "judge_calibration.jsonl"
    return [
        CalibrationItem.model_validate(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def parse_score(text: str) -> int | None:
    """Reads {"score": 1..5}. Tolerant to fences/prose: the judge is not the object under test."""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        value = json.loads(match.group(0)).get("score")
    except (ValueError, AttributeError):
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value) if 1 <= value <= 5 else None


def constraint_for(task: str, params: dict[str, object]) -> str:
    if task == "summarization":
        return f"не длиннее {params.get('max_words', 40)} слов, только факты из текста"
    return f"тон: {params.get('tone', 'formal')}; сохранить все числа, имена, сроки"


class Judge:
    def __init__(self, provider: Provider, spec: JudgeSpec) -> None:
        self.provider = provider
        self.spec = spec

    def grade(
        self, task: str, source: str, answer: str, params: dict[str, object], case_id: str
    ) -> int | None:
        values = {
            "rubric": self.spec.rubrics[task].strip(),
            "source": source,
            "answer": answer,
            "constraint": constraint_for(task, params),
        }
        req = LLMRequest(
            system=render(self.spec.system, **values),
            messages=[Message(role="user", content=render(self.spec.user, **values))],
            temperature=0.0,
            max_tokens=200,
            task="judge",
            version=self.spec.version,
            case_id=f"{task}:{case_id}",
            input_text=source,
            params={"judge_task": task, "answer": answer, **params},
        )
        try:
            return parse_score(self.provider.complete(req).text)
        except ProviderError:
            return None

    def score_case(self, task: str, case: Case, output: str) -> float | None:
        if task not in JUDGED_TASKS:
            return None
        grade = self.grade(task, case.input, output, case.params, case.id)
        return None if grade is None else (grade - 1) / 4


def calibrate(judge: Judge, items: list[CalibrationItem]) -> CalibrationResult:
    rows: list[dict[str, object]] = []
    judged: list[int] = []
    human: list[int] = []
    for it in items:
        g = judge.grade(it.task, it.source, it.answer, dict(it.params), it.id)
        rows.append({"id": it.id, "task": it.task, "human": it.human_score, "judge": g})
        if g is not None:
            judged.append(g)
            human.append(it.human_score)
    errs = [abs(a - b) for a, b in zip(judged, human, strict=True)]
    return CalibrationResult(
        n=len(items),
        n_scored=len(judged),
        mae=mean([float(e) for e in errs]),
        within_one=mean([float(e <= 1) for e in errs]),
        spearman=spearman([float(v) for v in judged], [float(v) for v in human]),
        items=rows,
    )


def string_score(task: str, scores: dict[str, float | None]) -> float | None:
    """One 0..1 number from the string metrics, to compare with the judge."""
    if task == "summarization":
        parts = [scores.get("fact_recall"), scores.get("length_ok")]
        h = scores.get("hallucination")
        parts.append(None if h is None else 1 - h)
    elif task == "rewrite":
        parts = [scores.get("tone_ok"), scores.get("facts_kept"), scores.get("clean_output")]
    else:
        return None
    return mean(parts)


def agreement(runs: list[RunResult]) -> float | None:
    """Pearson correlation between judge_score and the string composite over all cases."""
    xs: list[float] = []
    ys: list[float] = []
    for run in runs:
        for r in run.results:
            j = r.scores.get("judge_score")
            s = string_score(run.task, r.scores)
            if j is not None and s is not None:
                xs.append(j)
                ys.append(s)
    return pearson(xs, ys)


def has_judge(result: CaseResult) -> bool:
    return result.scores.get("judge_score") is not None
