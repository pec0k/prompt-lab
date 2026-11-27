"""Loading prompts and test cases from disk, template rendering."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml

from prompt_lab.models import TASKS, Case, LLMRequest, Message, PromptSpec

_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def default_root() -> Path:
    env = os.environ.get("PROMPT_LAB_HOME")
    if env:
        return Path(env)
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "prompts").is_dir():
        return candidate
    return Path.cwd()


def render(template: str, **values: object) -> str:
    """Substitute {{ name }}. An unknown variable is an error, not silent text."""

    def sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise KeyError(f"template variable not provided: {name}")
        return str(values[name])

    return _VAR.sub(sub, template)


def load_prompt(root: Path, task: str, version: str) -> PromptSpec:
    path = root / "prompts" / task / f"{version}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"prompt not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec = PromptSpec.model_validate(data)
    if spec.task != task or spec.version != version:
        raise ValueError(f"{path}: task/version in file do not match its location")
    return spec


def list_versions(root: Path, task: str) -> list[str]:
    folder = root / "prompts" / task
    return sorted(p.stem for p in folder.glob("v*.yaml"))


def load_cases(root: Path, task: str) -> list[Case]:
    path = root / "cases" / f"{task}.jsonl"
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(Case.model_validate(json.loads(line)))
    return cases


def all_tasks(root: Path) -> list[str]:
    return [t for t in TASKS if (root / "prompts" / t).is_dir()]


def build_request(spec: PromptSpec, case: Case) -> LLMRequest:
    """Prompt + case -> request. Few-shot examples go in as past dialogue turns."""
    params = {"input": case.input, **case.params}
    messages: list[Message] = []
    for ex in spec.examples:
        messages.append(Message(role="user", content=render(spec.user, **{**params, **ex})))
        messages.append(Message(role="assistant", content=ex["output"]))
    messages.append(Message(role="user", content=render(spec.user, **params)))
    return LLMRequest(
        system=render(spec.system, **params),
        messages=messages,
        temperature=spec.temperature,
        max_tokens=spec.max_tokens,
        task=spec.task,
        version=spec.version,
        case_id=case.id,
        input_text=case.input,
        params=dict(case.params),
    )
