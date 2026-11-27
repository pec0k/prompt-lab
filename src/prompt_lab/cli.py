"""Command line: list, validate, models, run, compare, report, diff, export-csv, calibrate."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from prompt_lab.cache import CachedProvider
from prompt_lab.judge import Judge, agreement, calibrate, load_calibration, load_judge_spec
from prompt_lab.loader import all_tasks, default_root, list_versions, load_cases, load_prompt
from prompt_lab.metrics import METRIC_META
from prompt_lab.models import TASKS, Bundle, PromptSpec, RunResult
from prompt_lab.providers import PROVIDERS, OpenAICompatProvider, Provider, ProviderError
from prompt_lab.providers import make_provider as _make_provider
from prompt_lab.report import MOCK_NOTE, to_html, to_markdown
from prompt_lab.runner import run_version
from prompt_lab.stats import paired_diff

DEFAULT_CACHE = Path(".prompt-lab-cache")


def _add_provider_args(s: argparse.ArgumentParser) -> None:
    s.add_argument("--provider", choices=PROVIDERS, default="mock")
    s.add_argument("--model", default=None, help="модель (для anthropic и openai)")
    s.add_argument("--workers", type=int, default=1, help="макс. одновременных запросов")
    s.add_argument("--cache-dir", type=Path, default=None, help="папка кэша ответов")
    s.add_argument("--no-cache", action="store_true", help="не использовать кэш")
    s.add_argument("--judge-provider", choices=PROVIDERS, default=None, help="включить LLM-судью")
    s.add_argument("--judge-model", default=None, help="модель судьи (лучше сильнее проверяемой)")
    s.add_argument("--bootstrap", type=int, default=1000, help="число bootstrap-повторов")
    s.add_argument("--tasks", default="all", help="через запятую или all")
    s.add_argument("--limit", type=int, default=None, help="только первые N кейсов")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="prompt-lab", description="Оценка версий промптов")
    p.add_argument("--root", type=Path, default=None, help="папка с prompts/ и cases/")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="показать задачи, версии и число кейсов")
    sub.add_parser("validate", help="проверить все промпты и кейсы")
    m = sub.add_parser("models", help="показать id моделей OpenAI-совместимого эндпоинта")
    m.add_argument("--base-url", default=None)
    r = sub.add_parser("run", help="прогнать одну версию")
    _add_provider_args(r)
    r.add_argument("--version", default="v1")
    c = sub.add_parser("compare", help="сравнить версии и записать отчёт")
    _add_provider_args(c)
    c.add_argument("--versions", default="v1,v2,v3")
    c.add_argument("--out", type=Path, default=Path("reports"))
    c.add_argument("--name", default=None, help="имя файлов отчёта")
    rep = sub.add_parser("report", help="заново собрать Markdown/HTML из сохранённого JSON")
    rep.add_argument("--input", type=Path, required=True)
    rep.add_argument("--out", type=Path, default=None, help="папка (по умолчанию рядом с JSON)")
    d = sub.add_parser("diff", help="парное сравнение двух версий с доверительным интервалом")
    d.add_argument("--input", type=Path, required=True)
    d.add_argument("--a", default="v1")
    d.add_argument("--b", default="v3")
    d.add_argument("--task", default="all")
    d.add_argument("--bootstrap", type=int, default=2000)
    e = sub.add_parser("export-csv", help="выгрузить результаты по кейсам в CSV")
    e.add_argument("--input", type=Path, required=True)
    e.add_argument("--out", type=Path, required=True)
    k = sub.add_parser("calibrate", help="проверить LLM-судью на примерах с известной оценкой")
    k.add_argument("--judge-provider", choices=PROVIDERS, default="mock")
    k.add_argument("--judge-model", default=None)
    k.add_argument("--workers", type=int, default=1)
    return p


def make_provider(name: str, model: str | None, cache_dir: Path | None, no_cache: bool) -> Provider:
    prov = _make_provider(name, model)
    if no_cache or (name == "mock" and cache_dir is None):
        return prov
    return CachedProvider(prov, cache_dir or DEFAULT_CACHE)


def _tasks(arg: str, root: Path) -> list[str]:
    if arg == "all":
        return all_tasks(root)
    tasks = [t.strip() for t in arg.split(",") if t.strip()]
    bad = [t for t in tasks if t not in TASKS]
    if bad:
        raise SystemExit(f"неизвестные задачи: {', '.join(bad)}")
    return tasks


def _hits(*providers: Provider | None) -> tuple[int, int]:
    h = m = 0
    for p in providers:
        if isinstance(p, CachedProvider):
            h, m = h + p.hits, m + p.misses
    return h, m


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
    load_judge_spec(root)
    load_calibration(root)
    print("OK: все промпты, кейсы и рубрика судьи валидны")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    prov = OpenAICompatProvider(base_url=args.base_url)
    for model_id in prov.list_models():
        print(model_id)
    return 0


def _judge(args: argparse.Namespace, root: Path) -> Judge | None:
    if not args.judge_provider:
        return None
    jp = make_provider(args.judge_provider, args.judge_model, args.cache_dir, args.no_cache)
    return Judge(jp, load_judge_spec(root))


def cmd_run(args: argparse.Namespace, root: Path) -> int:
    provider = make_provider(args.provider, args.model, args.cache_dir, args.no_cache)
    judge = _judge(args, root)
    for task in _tasks(args.tasks, root):
        res = run_version(
            root, provider, task, args.version, args.limit, args.workers, judge, args.bootstrap
        )
        shown = {k: None if v is None else round(v, 3) for k, v in res.metrics.items()}
        print(
            f"[{task} {args.version}] n={len(res.results)} " + json.dumps(shown, ensure_ascii=False)
        )
    return 0


def _render(bundle: Bundle, root: Path, out_dir: Path, name: str) -> tuple[Path, Path]:
    prompts: dict[str, dict[str, PromptSpec]] = {
        t: {v: load_prompt(root, t, v) for v in by} for t, by in bundle.runs.items()
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    md, html = out_dir / f"{name}.md", out_dir / f"{name}.html"
    md.write_text(to_markdown(bundle, prompts), encoding="utf-8")
    html.write_text(to_html(bundle, prompts), encoding="utf-8")
    return md, html


def cmd_compare(args: argparse.Namespace, root: Path) -> int:
    provider = make_provider(args.provider, args.model, args.cache_dir, args.no_cache)
    judge = _judge(args, root)
    versions = [v.strip() for v in args.versions.split(",") if v.strip()]
    runs: dict[str, dict[str, RunResult]] = {}
    for task in _tasks(args.tasks, root):
        runs[task] = {}
        for v in versions:
            runs[task][v] = run_version(
                root, provider, task, v, args.limit, args.workers, judge, args.bootstrap
            )
            print(f"{task} {v}: ok", file=sys.stderr)
    calibration = None
    if judge is not None:
        calibration = calibrate(judge, load_calibration(root)).model_dump()
    hits, misses = _hits(provider, judge.provider if judge else None)
    bundle = Bundle(
        provider=provider.name,
        model=provider.model,
        created=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        workers=args.workers,
        n_boot=args.bootstrap,
        judge_provider=judge.provider.name if judge else None,
        judge_model=judge.provider.model if judge else None,
        cache_hits=hits,
        cache_misses=misses,
        runs=runs,
        calibration=calibration,
        judge_agreement={
            t: agreement(list(by.values()))
            for t, by in runs.items()
            if judge and t in ("summarization", "rewrite")
        },
    )
    name = args.name or f"report-{provider.name}"
    md, html = _render(bundle, root, args.out, name)
    json_path = args.out / f"{name}.json"
    json_path.write_text(bundle.model_dump_json(indent=1), encoding="utf-8")
    print(f"Отчёт: {md}, {html}, {json_path}")
    if provider.name == "mock":
        print(MOCK_NOTE)
    return 0


def _load_bundle(path: Path) -> Bundle:
    return Bundle.model_validate_json(path.read_text(encoding="utf-8"))


def cmd_report(args: argparse.Namespace, root: Path) -> int:
    bundle = _load_bundle(args.input)
    md, html = _render(bundle, root, args.out or args.input.parent, args.input.stem)
    print(f"Отчёт: {md}, {html}")
    return 0


def case_values(run: RunResult, metric: str) -> dict[str, float]:
    """Per-case values of one metric (None values are skipped)."""
    out: dict[str, float] = {}
    for r in run.results:
        if metric == "valid_json":
            v = None if r.valid_json is None else float(r.valid_json)
        elif metric in ("attempts", "chars", "tokens"):
            v = float(getattr(r, metric))
        else:
            v = r.scores.get(metric)
        if v is not None:
            out[r.case_id] = v
    return out


def cmd_diff(args: argparse.Namespace, root: Path) -> int:
    bundle = _load_bundle(args.input)
    tasks = list(bundle.runs) if args.task == "all" else [args.task]
    for task in tasks:
        by = bundle.runs.get(task, {})
        if args.a not in by or args.b not in by:
            print(f"{task}: нет версии {args.a} или {args.b} в {args.input}", file=sys.stderr)
            return 2
        print(f"== {task}: {args.a} -> {args.b} ==")
        for metric, (label, higher) in METRIC_META.items():
            if metric not in by[args.a].metrics:
                continue
            a, b = case_values(by[args.a], metric), case_values(by[args.b], metric)
            mean_d, ci, n = paired_diff(a, b, args.bootstrap)
            if n == 0:
                continue
            scale = 1.0 if metric in ("chars", "tokens", "attempts") else 100.0
            unit = "" if scale == 1.0 else " п.п."
            if ci is None:
                verdict = "мало данных"
            elif ci[0] > 0 or ci[1] < 0:
                better = higher is None or (mean_d > 0) == higher
                verdict = (
                    "устойчиво " + ("лучше" if better else "хуже")
                    if higher is not None
                    else "устойчиво отличается"
                )
            else:
                verdict = "не отличимо от шума"
            rng = "" if ci is None else f" [{ci[0] * scale:+.1f}; {ci[1] * scale:+.1f}]"
            print(f"  {label}: {mean_d * scale:+.1f}{unit}{rng}, пар: {n}, {verdict}")
    return 0


def cmd_export_csv(args: argparse.Namespace) -> int:
    bundle = _load_bundle(args.input)
    metric_names = [
        m for m in METRIC_META if m not in ("attempts", "chars", "tokens", "valid_json")
    ]
    header = [
        "task",
        "version",
        "case_id",
        "tags",
        "valid_json",
        "attempts",
        "chars",
        "tokens",
        *metric_names,
        "error",
        "output",
    ]

    def safe(text: str) -> str:  # CSV formula injection guard for spreadsheet apps
        return "'" + text if text[:1] in ("=", "+", "-", "@") else text

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for task, by in bundle.runs.items():
            for version, run in by.items():
                for r in run.results:
                    w.writerow(
                        [
                            task,
                            version,
                            r.case_id,
                            "|".join(r.tags),
                            "" if r.valid_json is None else int(r.valid_json),
                            r.attempts,
                            r.chars,
                            r.tokens,
                            *[
                                "" if r.scores.get(m) is None else f"{r.scores[m]:.4f}"
                                for m in metric_names
                            ],
                            r.error or "",
                            safe(r.output),
                        ]
                    )
    print(f"CSV: {args.out}")
    return 0


def cmd_calibrate(args: argparse.Namespace, root: Path) -> int:
    ns = argparse.Namespace(
        judge_provider=args.judge_provider,
        judge_model=args.judge_model,
        cache_dir=None,
        no_cache=False,
    )
    judge = _judge(ns, root)
    assert judge is not None
    res = calibrate(judge, load_calibration(root))
    print(json.dumps(res.model_dump(exclude={"items"}), ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.root or default_root()
    try:
        match args.cmd:
            case "list":
                return cmd_list(root)
            case "validate":
                return cmd_validate(root)
            case "models":
                return cmd_models(args)
            case "run":
                return cmd_run(args, root)
            case "compare":
                return cmd_compare(args, root)
            case "report":
                return cmd_report(args, root)
            case "diff":
                return cmd_diff(args, root)
            case "export-csv":
                return cmd_export_csv(args)
            case _:
                return cmd_calibrate(args, root)
    except (ProviderError, FileNotFoundError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
