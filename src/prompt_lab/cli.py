"""Command line: prompt-lab list | validate | run | compare."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from prompt_lab.loader import all_tasks, default_root, list_versions, load_cases, load_prompt
from prompt_lab.models import TASKS, PromptSpec
from prompt_lab.providers import ProviderError, make_provider
from prompt_lab.report import MOCK_NOTE, TaskRuns, to_html, to_markdown
from prompt_lab.runner import run_version


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="prompt-lab", description="Оценка версий промптов")
    p.add_argument("--root", type=Path, default=None, help="папка с prompts/ и cases/")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="показать задачи, версии и число кейсов")
    sub.add_parser("validate", help="проверить все промпты и кейсы")
    for name in ("run", "compare"):
        s = sub.add_parser(
            name,
            help="прогнать одну версию" if name == "run" else "сравнить версии и записать отчёт",
        )
        s.add_argument("--provider", choices=["mock", "anthropic"], default="mock")
        s.add_argument("--model", default=None, help="модель (для anthropic)")
        s.add_argument("--tasks", default="all", help="через запятую или all")
        s.add_argument("--limit", type=int, default=None, help="только первые N кейсов")
    sub.choices["run"].add_argument("--version", default="v1")
    sub.choices["compare"].add_argument("--versions", default="v1,v2,v3")
    sub.choices["compare"].add_argument("--out", type=Path, default=Path("reports"))
    sub.choices["compare"].add_argument("--name", default=None, help="имя файлов отчёта")
    return p


def _tasks(arg: str, root: Path) -> list[str]:
    if arg == "all":
        return all_tasks(root)
    tasks = [t.strip() for t in arg.split(",") if t.strip()]
    bad = [t for t in tasks if t not in TASKS]
    if bad:
        raise SystemExit(f"неизвестные задачи: {', '.join(bad)}")
    return tasks


def cmd_list(root: Path) -> int:
    for task in all_tasks(root):
        print(
            f"{task}: версии {', '.join(list_versions(root, task))}, "
            f"кейсов {len(load_cases(root, task))}"
        )
    return 0


def cmd_validate(root: Path) -> int:
    for task in all_tasks(root):
        for v in list_versions(root, task):
            load_prompt(root, task, v)
        load_cases(root, task)
    print("OK: все промпты и кейсы валидны")
    return 0


def cmd_run(args: argparse.Namespace, root: Path) -> int:
    provider = make_provider(args.provider, args.model)
    for task in _tasks(args.tasks, root):
        res = run_version(root, provider, task, args.version, args.limit)
        print(
            f"[{task} {args.version}] "
            + json.dumps(
                {k: None if v is None else round(v, 3) for k, v in res.metrics.items()},
                ensure_ascii=False,
            )
        )
    return 0


def cmd_compare(args: argparse.Namespace, root: Path) -> int:
    provider = make_provider(args.provider, args.model)
    versions = [v.strip() for v in args.versions.split(",") if v.strip()]
    runs: TaskRuns = {}
    prompts: dict[str, dict[str, PromptSpec]] = {}
    for task in _tasks(args.tasks, root):
        runs[task], prompts[task] = {}, {}
        for v in versions:
            prompts[task][v] = load_prompt(root, task, v)
            runs[task][v] = run_version(root, provider, task, v, args.limit)
            print(f"{task} {v}: ok", file=sys.stderr)
    name = args.name or f"report-{provider.name}"
    args.out.mkdir(parents=True, exist_ok=True)
    md_path, html_path = args.out / f"{name}.md", args.out / f"{name}.html"
    md_path.write_text(to_markdown(runs, prompts), encoding="utf-8")
    html_path.write_text(to_html(runs, prompts), encoding="utf-8")
    raw = {t: {v: r.model_dump() for v, r in by.items()} for t, by in runs.items()}
    (args.out / f"{name}.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"Отчёт: {md_path}, {html_path}")
    if provider.name == "mock":
        print(MOCK_NOTE)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.root or default_root()
    try:
        if args.cmd == "list":
            return cmd_list(root)
        if args.cmd == "validate":
            return cmd_validate(root)
        if args.cmd == "run":
            return cmd_run(args, root)
        return cmd_compare(args, root)
    except (ProviderError, FileNotFoundError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
