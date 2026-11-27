import csv
import json

import pytest

from prompt_lab.cache import CachedProvider
from prompt_lab.cli import main
from prompt_lab.judge import (
    Judge,
    agreement,
    calibrate,
    load_calibration,
    load_judge_spec,
    parse_score,
    string_score,
)
from prompt_lab.loader import load_cases
from prompt_lab.providers import MockProvider
from prompt_lab.runner import run_version


def test_parse_score_variants():
    assert parse_score('{"score": 4, "reason": "ok"}') == 4
    assert parse_score('текст {"score": 2} ещё') == 2
    assert parse_score("нет json") is None
    assert parse_score('{"score": 9}') is None


def test_calibration_set_is_graded_and_covers_tasks(root):
    items = load_calibration(root)
    assert len(items) >= 12
    assert {i.task for i in items} == {"summarization", "rewrite"}
    assert {i.human_score for i in items} >= {1, 5}


def test_judge_calibration_on_mock(root):
    judge = Judge(MockProvider(), load_judge_spec(root))
    res = calibrate(judge, load_calibration(root))
    assert res.n_scored == res.n and res.mae is not None
    assert res.spearman is not None and res.spearman > 0.5


def test_judge_only_for_summarization_and_rewrite(root):
    judge = Judge(MockProvider(), load_judge_spec(root))
    case = load_cases(root, "classification")[0]
    assert judge.score_case("classification", case, "billing") is None


def test_run_with_judge_adds_metric(root):
    judge = Judge(MockProvider(), load_judge_spec(root))
    run = run_version(root, MockProvider(), "summarization", "v2", limit=8, judge=judge)
    assert run.metrics["judge_score"] is not None
    assert all(0 <= r.scores["judge_score"] <= 1 for r in run.results)


def test_string_score_and_agreement(root):
    assert string_score("extraction", {}) is None
    assert string_score("rewrite", {"tone_ok": 1.0, "facts_kept": 1.0, "clean_output": 0.0}) == (
        pytest.approx(2 / 3)
    )
    judge = Judge(MockProvider(), load_judge_spec(root))
    runs = [
        run_version(root, MockProvider(), "rewrite", v, limit=20, judge=judge)
        for v in ("v1", "v2", "v3")
    ]
    corr = agreement(runs)
    assert corr is None or -1 <= corr <= 1


def test_parallel_run_equals_sequential(root):
    seq = run_version(root, MockProvider(), "extraction", "v1", limit=20, workers=1)
    par = run_version(root, MockProvider(), "extraction", "v1", limit=20, workers=6)
    assert [r.case_id for r in seq.results] == [r.case_id for r in par.results]
    assert seq.metrics == par.metrics


def test_parallel_workers_limit_concurrency(root):
    import threading
    import time

    active = 0
    peak = 0
    lock = threading.Lock()
    inner = MockProvider()

    class Slow:
        name = "mock"
        model = inner.model

        def complete(self, request):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return inner.complete(request)

    run_version(root, Slow(), "classification", "v1", limit=16, workers=3)
    assert 1 < peak <= 3


def test_second_run_is_served_from_cache(root, tmp_path):
    prov = CachedProvider(MockProvider(), tmp_path)
    run_version(root, prov, "classification", "v1", limit=10)
    misses = prov.misses
    run_version(root, prov, "classification", "v1", limit=10)
    assert prov.misses == misses and prov.hits >= 10


def test_run_result_has_ci_and_n(root):
    run = run_version(root, MockProvider(), "classification", "v1", limit=30)
    lo, hi = run.ci["accuracy"]
    assert lo <= run.metrics["accuracy"] <= hi
    assert run.n["accuracy"] == 30


@pytest.fixture(scope="module")
def compare_out(tmp_path_factory):
    out = tmp_path_factory.mktemp("rep")
    assert main(["compare", "--provider", "mock", "--out", str(out), "--name", "t",
                 "--judge-provider", "mock", "--workers", "4"]) == 0  # fmt: skip
    return out


def test_compare_report_has_ci_judge_and_honest_notes(compare_out):
    md = (compare_out / "t.md").read_text(encoding="utf-8")
    assert "95%" in md and "судь" in md.lower()
    assert "а не языковая модель" in md


def test_report_command_rebuilds_from_json(compare_out, tmp_path):
    assert main(["report", "--input", str(compare_out / "t.json"), "--out", str(tmp_path)]) == 0
    assert (tmp_path / "t.md").is_file() and (tmp_path / "t.html").is_file()
    html = (tmp_path / "t.html").read_text(encoding="utf-8").lower()
    assert "<script" not in html


def test_diff_command(compare_out, capsys):
    assert main(["diff", "--input", str(compare_out / "t.json"), "--a", "v1", "--b", "v3"]) == 0
    out = capsys.readouterr().out
    assert "v1" in out and "v3" in out and "[" in out


def test_diff_unknown_version_is_clean_error(compare_out, capsys):
    assert main(["diff", "--input", str(compare_out / "t.json"), "--a", "v1", "--b", "v9"]) != 0


def test_export_csv(compare_out, tmp_path):
    target = tmp_path / "x.csv"
    assert main(["export-csv", "--input", str(compare_out / "t.json"), "--out", str(target)]) == 0
    rows = list(csv.DictReader(target.open(encoding="utf-8")))
    assert len(rows) > 500
    assert {"task", "version", "case_id"} <= set(rows[0])


def test_bundle_json_contains_no_secrets(compare_out):
    data = json.loads((compare_out / "t.json").read_text(encoding="utf-8"))
    blob = json.dumps(data).lower()
    assert "authorization" not in blob and "bearer" not in blob and "api_key" not in blob


def test_cli_calibrate(capsys):
    assert main(["calibrate", "--judge-provider", "mock"]) == 0
    assert '"mae"' in capsys.readouterr().out


def test_cli_openai_without_key_is_clean_error(monkeypatch, capsys):
    monkeypatch.delenv("AI_COMPAT_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main(["run", "--provider", "openai", "--tasks", "extraction"]) == 2
    assert "AI_COMPAT_API_KEY" in capsys.readouterr().err
