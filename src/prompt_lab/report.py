"""Comparison report: Markdown and self-contained HTML (inline CSS, no scripts)."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from prompt_lab.metrics import METRIC_META
from prompt_lab.models import PromptSpec, RunResult

MOCK_NOTE = (
    "ВНИМАНИЕ: прогон на mock-провайдере. Это детерминированный симулятор, а не языковая модель. "
    "Цифры показывают работу механики (загрузка, метрики, ретраи, отчёт), а не качество "
    "реальной модели."
)

TaskRuns = dict[str, dict[str, RunResult]]  # task -> version -> result


def _fmt(name: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    if name in ("chars", "tokens"):
        return f"{value:.0f}"
    if name == "attempts":
        return f"{value:.2f}"
    return f"{value * 100:.0f}%"


def _best(name: str, values: dict[str, float | None]) -> set[str]:
    higher = METRIC_META.get(name, ("", None))[1]
    real = {v: x for v, x in values.items() if x is not None}
    if higher is None or len(real) < 2:
        return set()
    target = max(real.values()) if higher else min(real.values())
    if len(set(real.values())) == 1:
        return set()
    return {v for v, x in real.items() if x == target}


def _rows(runs: dict[str, RunResult]) -> list[tuple[str, dict[str, float | None]]]:
    versions = list(runs)
    names: list[str] = []
    for run in runs.values():
        for k in run.metrics:
            if k not in names:
                names.append(k)
    ordered = [n for n in METRIC_META if n in names]
    return [(n, {v: runs[v].metrics.get(n) for v in versions}) for n in ordered]


def _delta(name: str, values: dict[str, float | None]) -> str:
    vals = [x for x in values.values() if x is not None]
    if len(vals) < 2 or values[list(values)[0]] is None or values[list(values)[-1]] is None:
        return ""
    diff = values[list(values)[-1]] - values[list(values)[0]]  # type: ignore[operator]
    if name in ("chars", "tokens"):
        return f"{diff:+.0f}"
    if name == "attempts":
        return f"{diff:+.2f}"
    return f"{diff * 100:+.0f} п.п."


def _meta(runs: TaskRuns) -> tuple[str, str, int]:
    first = next(iter(next(iter(runs.values())).values()))
    n_cases = len(first.results)
    return first.provider, first.model, n_cases


def to_markdown(runs: TaskRuns, prompts: dict[str, dict[str, PromptSpec]]) -> str:
    provider, model, _ = _meta(runs)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Prompt Lab: сравнение версий промптов",
        "",
        f"Провайдер: `{provider}`, модель: `{model}`, дата: {stamp}",
        "",
    ]
    if provider == "mock":
        lines += [f"> **{MOCK_NOTE}**", ""]
    for task, by_version in runs.items():
        versions = list(by_version)
        n = len(next(iter(by_version.values())).results)
        lines += [f"## {task} (кейсов: {n})", ""]
        header = ["Метрика", *versions, f"Δ {versions[-1]} vs {versions[0]}"]
        lines += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        for name, values in _rows(by_version):
            best = _best(name, values)
            cells = [
                f"**{_fmt(name, values[v])}**" if v in best else _fmt(name, values[v])
                for v in versions
            ]
            lines.append(
                "| " + " | ".join([METRIC_META[name][0], *cells, _delta(name, values)]) + " |"
            )
        lines += ["", "Что менялось:", ""]
        for v in versions:
            spec = prompts[task][v]
            lines.append(f"- **{v}** ({spec.title}): " + " ".join(spec.changelog.split()))
        lines.append("")
    lines += ["Жирным выделено лучшее значение в строке. n/a: метрика неприменима к кейсам.", ""]
    return "\n".join(lines)


_CSS = """body{font-family:system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;
color:#1b1f24}table{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}
th,td{border:1px solid #d0d7de;padding:.4rem .6rem;text-align:right}
th:first-child,td:first-child{text-align:left}th{background:#f6f8fa}
td.best{background:#dafbe1;font-weight:600}.warn{background:#fff8c5;border:1px solid #d4a72c;
padding:.7rem 1rem;border-radius:6px}.meta{color:#57606a}li{margin:.3rem 0}"""


def to_html(runs: TaskRuns, prompts: dict[str, dict[str, PromptSpec]]) -> str:
    esc = html.escape
    provider, model, _ = _meta(runs)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>",
        "<title>Prompt Lab: отчёт</title>",
        f"<style>{_CSS}</style></head><body>",
        "<h1>Prompt Lab: сравнение версий промптов</h1>",
        f"<p class='meta'>Провайдер: <code>{esc(provider)}</code>, модель: "
        f"<code>{esc(model)}</code>, дата: {stamp}</p>",
    ]
    if provider == "mock":
        out.append(f"<p class='warn'><b>{esc(MOCK_NOTE)}</b></p>")
    for task, by_version in runs.items():
        versions = list(by_version)
        n = len(next(iter(by_version.values())).results)
        out.append(f"<h2>{esc(task)} <small>(кейсов: {n})</small></h2><table><tr><th>Метрика</th>")
        out += [f"<th>{esc(v)}</th>" for v in versions]
        out.append(f"<th>Δ {esc(versions[-1])} vs {esc(versions[0])}</th></tr>")
        for name, values in _rows(by_version):
            best = _best(name, values)
            out.append(f"<tr><td>{esc(METRIC_META[name][0])}</td>")
            for v in versions:
                cls = " class='best'" if v in best else ""
                out.append(f"<td{cls}>{_fmt(name, values[v])}</td>")
            out.append(f"<td>{esc(_delta(name, values))}</td></tr>")
        out.append("</table><ul>")
        for v in versions:
            spec = prompts[task][v]
            out.append(
                f"<li><b>{esc(v)}</b> ({esc(spec.title)}): "
                f"{esc(' '.join(spec.changelog.split()))}</li>"
            )
        out.append("</ul>")
    out.append("<p class='meta'>Зелёным выделено лучшее значение в строке.</p></body></html>")
    return "\n".join(out)
