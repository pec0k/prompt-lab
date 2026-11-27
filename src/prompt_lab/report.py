"""Comparison report: Markdown and self-contained HTML (inline CSS, no scripts)."""

from __future__ import annotations

import html
from typing import Any

from prompt_lab.metrics import METRIC_META
from prompt_lab.models import Bundle, PromptSpec, RunResult

MOCK_NOTE = (
    "ВНИМАНИЕ: прогон на mock-провайдере. Это детерминированный симулятор, а не языковая модель. "
    "Цифры показывают работу механики (загрузка, метрики, ретраи, отчёт), а не качество "
    "реальной модели."
)
SAMPLE_NOTE = (
    "Выборка небольшая (десятки кейсов на задачу). В скобках 95% доверительный интервал "
    "(bootstrap по кейсам). Если интервалы двух версий пересекаются, различие может быть шумом; "
    "для строгого вывода смотри `prompt-lab diff` (парный bootstrap)."
)
JUDGE_NOTE = (
    "LLM-судья: дополнительная метрика, не истина. Судья может ошибаться и предпочитать "
    "длинные ответы; его качество видно по калибровке ниже."
)

Prompts = dict[str, dict[str, PromptSpec]]


def _fmt(name: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    if name in ("chars", "tokens"):
        return f"{value:.0f}"
    if name == "attempts":
        return f"{value:.2f}"
    return f"{value * 100:.0f}%"


def _cell(name: str, run: RunResult) -> str:
    value = run.metrics.get(name)
    ci = run.ci.get(name)
    text = _fmt(name, value)
    if value is not None and ci is not None and name not in ("chars", "tokens", "attempts"):
        text += f" ({ci[0] * 100:.0f}-{ci[1] * 100:.0f})"
    return text


def _best(name: str, values: dict[str, float | None]) -> set[str]:
    higher = METRIC_META.get(name, ("", None))[1]
    real = {v: x for v, x in values.items() if x is not None}
    if higher is None or len(real) < 2 or len(set(real.values())) == 1:
        return set()
    target = max(real.values()) if higher else min(real.values())
    return {v for v, x in real.items() if x == target}


def _rows(runs: dict[str, RunResult]) -> list[tuple[str, dict[str, float | None]]]:
    names: set[str] = set()
    for run in runs.values():
        names |= set(run.metrics)
    return [(n, {v: r.metrics.get(n) for v, r in runs.items()}) for n in METRIC_META if n in names]


def _delta(name: str, values: dict[str, float | None]) -> str:
    first, last = values[list(values)[0]], values[list(values)[-1]]
    if first is None or last is None:
        return ""
    diff = last - first
    if name in ("chars", "tokens"):
        return f"{diff:+.0f}"
    if name == "attempts":
        return f"{diff:+.2f}"
    return f"{diff * 100:+.0f} п.п."


def _worse(runs: dict[str, RunResult]) -> list[str]:
    """Metrics where the last version is clearly worse than the first (honest regressions)."""
    names = list(runs)
    first, last = runs[names[0]], runs[names[-1]]
    out = []
    for name, (label, higher) in METRIC_META.items():
        a, b = first.metrics.get(name), last.metrics.get(name)
        if higher is None or a is None or b is None or name == "attempts":
            continue
        diff = (b - a) if higher else (a - b)
        if diff < -0.02:
            out.append(f"{label}: {_fmt(name, a)} -> {_fmt(name, b)}")
    return out


def _header(bundle: Bundle) -> str:
    parts = [f"Провайдер: `{bundle.provider}`, модель: `{bundle.model}`", f"дата: {bundle.created}"]
    if bundle.judge_provider:
        parts.append(f"судья: `{bundle.judge_provider}` / `{bundle.judge_model}`")
    parts.append(f"параллельность: {bundle.workers}, bootstrap: {bundle.n_boot}")
    if bundle.cache_hits or bundle.cache_misses:
        parts.append(f"кэш: {bundle.cache_hits} из кэша, {bundle.cache_misses} запросов")
    return ", ".join(parts)


def _n_cases(by_version: dict[str, RunResult]) -> int:
    return len(next(iter(by_version.values())).results)


def _calibration_lines(cal: dict[str, Any]) -> list[str]:
    def f(x: object, pct: bool = False) -> str:
        if x is None:
            return "n/a"
        return f"{float(x) * 100:.0f}%" if pct else f"{float(x):.2f}"  # type: ignore[arg-type]

    return [
        f"Калибровка судьи на {cal['n']} примерах с известной оценкой автора "
        f"(оценено: {cal['n_scored']}): средняя абсолютная ошибка {f(cal['mae'])} балла "
        f"(шкала 1-5), "
        f"в пределах 1 балла: {f(cal['within_one'], True)}, ранговая корреляция Спирмена: "
        f"{f(cal['spearman'])}.",
        "Набор мал и субъективен: это проверка на здравый смысл, а не доказательство "
        "качества судьи.",
    ]


def to_markdown(bundle: Bundle, prompts: Prompts) -> str:
    lines = ["# Prompt Lab: сравнение версий промптов", "", _header(bundle), ""]
    if bundle.provider == "mock":
        lines += [f"> **{MOCK_NOTE}**", ""]
    lines += [f"> {SAMPLE_NOTE}", ""]
    for task, by_version in bundle.runs.items():
        versions = list(by_version)
        lines += [f"## {task} (кейсов: {_n_cases(by_version)})", ""]
        header = ["Метрика", *versions, f"Δ {versions[-1]} vs {versions[0]}"]
        lines += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        for name, values in _rows(by_version):
            best = _best(name, values)
            cells = []
            for v in versions:
                c = _cell(name, by_version[v])
                cells.append(f"**{c}**" if v in best else c)
            label = METRIC_META[name][0]
            lines.append("| " + " | ".join([label, *cells, _delta(name, values)]) + " |")
        worse = _worse(by_version)
        lines += [""]
        if worse:
            lines += [f"Где {versions[-1]} хуже {versions[0]}: " + "; ".join(worse) + ".", ""]
        else:
            lines += [f"Метрик, где {versions[-1]} заметно хуже {versions[0]}, нет.", ""]
        agr = bundle.judge_agreement.get(task)
        if task in bundle.judge_agreement:
            txt = "n/a" if agr is None else f"{agr:.2f}"
            lines += [f"Корреляция судьи со строковыми метриками (Пирсон по кейсам): {txt}.", ""]
        lines += ["Что менялось:", ""]
        for v in versions:
            spec = prompts[task][v]
            lines.append(f"- **{v}** ({spec.title}): " + " ".join(spec.changelog.split()))
        lines.append("")
    if bundle.calibration:
        lines += ["## LLM-судья", "", JUDGE_NOTE, "", *_calibration_lines(bundle.calibration), ""]
    lines += ["Жирным выделено лучшее значение в строке. n/a: метрика неприменима к кейсам.", ""]
    return "\n".join(lines)


_CSS = """body{font-family:system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;
color:#1b1f24}table{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}
th,td{border:1px solid #d0d7de;padding:.4rem .6rem;text-align:right}
th:first-child,td:first-child{text-align:left}th{background:#f6f8fa}
td.best{background:#dafbe1;font-weight:600}.warn{background:#fff8c5;border:1px solid #d4a72c;
padding:.7rem 1rem;border-radius:6px}.meta{color:#57606a}li{margin:.3rem 0}
.bad{color:#a40e26}"""


def to_html(bundle: Bundle, prompts: Prompts) -> str:
    esc = html.escape
    out = [
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>",
        "<title>Prompt Lab: отчёт</title>",
        f"<style>{_CSS}</style></head><body>",
        "<h1>Prompt Lab: сравнение версий промптов</h1>",
        f"<p class='meta'>{esc(_header(bundle).replace('`', ''))}</p>",
    ]
    if bundle.provider == "mock":
        out.append(f"<p class='warn'><b>{esc(MOCK_NOTE)}</b></p>")
    out.append(f"<p class='warn'>{esc(SAMPLE_NOTE.replace('`', ''))}</p>")
    for task, by_version in bundle.runs.items():
        versions = list(by_version)
        out.append(
            f"<h2>{esc(task)} <small>(кейсов: {_n_cases(by_version)})</small></h2>"
            "<table><tr><th>Метрика</th>"
        )
        out += [f"<th>{esc(v)}</th>" for v in versions]
        out.append(f"<th>Δ {esc(versions[-1])} vs {esc(versions[0])}</th></tr>")
        for name, values in _rows(by_version):
            best = _best(name, values)
            out.append(f"<tr><td>{esc(METRIC_META[name][0])}</td>")
            for v in versions:
                cls = " class='best'" if v in best else ""
                out.append(f"<td{cls}>{esc(_cell(name, by_version[v]))}</td>")
            out.append(f"<td>{esc(_delta(name, values))}</td></tr>")
        out.append("</table>")
        worse = _worse(by_version)
        if worse:
            out.append(
                f"<p class='bad'>Где {esc(versions[-1])} хуже {esc(versions[0])}: "
                f"{esc('; '.join(worse))}.</p>"
            )
        if task in bundle.judge_agreement:
            agr = bundle.judge_agreement[task]
            out.append(
                "<p class='meta'>Корреляция судьи со строковыми метриками (Пирсон): "
                f"{'n/a' if agr is None else f'{agr:.2f}'}.</p>"
            )
        out.append("<ul>")
        for v in versions:
            spec = prompts[task][v]
            out.append(
                f"<li><b>{esc(v)}</b> ({esc(spec.title)}): "
                f"{esc(' '.join(spec.changelog.split()))}</li>"
            )
        out.append("</ul>")
    if bundle.calibration:
        out.append(f"<h2>LLM-судья</h2><p class='warn'>{esc(JUDGE_NOTE)}</p>")
        out += [f"<p>{esc(line)}</p>" for line in _calibration_lines(bundle.calibration)]
    out.append("<p class='meta'>Зелёным выделено лучшее значение в строке.</p></body></html>")
    return "\n".join(out)
