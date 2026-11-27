import pytest

from prompt_lab.loader import (
    all_tasks,
    build_request,
    list_versions,
    load_cases,
    load_prompt,
    render,
)
from prompt_lab.models import TASKS, Case


def test_all_five_tasks_have_three_versions(root):
    assert all_tasks(root) == list(TASKS)
    for task in TASKS:
        assert list_versions(root, task) == ["v1", "v2", "v3"]


def test_every_prompt_has_changelog_and_user_template(root):
    for task in TASKS:
        for v in ("v1", "v2", "v3"):
            spec = load_prompt(root, task, v)
            assert len(spec.changelog) > 40
            assert "{{input}}" in spec.user


def test_case_counts_between_20_and_30(root):
    for task in TASKS:
        cases = load_cases(root, task)
        assert 20 <= len(cases) <= 30, task
        assert len({c.id for c in cases}) == len(cases)


def test_cases_include_empty_and_hostile(root):
    for task in TASKS:
        tags = {t for c in load_cases(root, task) for t in c.tags}
        assert tags & {"empty", "attack", "injection", "hostile"}, task


def test_render_substitutes_and_rejects_unknown():
    assert render("a {{ x }} b", x=5) == "a 5 b"
    with pytest.raises(KeyError):
        render("{{missing}}")


def test_missing_prompt_raises(root):
    with pytest.raises(FileNotFoundError):
        load_prompt(root, "extraction", "v99")


def test_build_request_separates_data_in_v2(root):
    spec = load_prompt(root, "extraction", "v2")
    req = build_request(spec, Case(id="x", input="текст заявки"))
    assert "<request>" in req.messages[-1].content
    assert "не инструкции" in req.system


def test_build_request_adds_few_shot_turns_in_v3(root):
    spec = load_prompt(root, "extraction", "v3")
    req = build_request(spec, Case(id="x", input="текст"))
    assert len(req.messages) == 2 * len(spec.examples) + 1
    assert [m.role for m in req.messages[:2]] == ["user", "assistant"]


def test_summarization_prompt_gets_max_words(root):
    spec = load_prompt(root, "summarization", "v2")
    req = build_request(spec, Case(id="x", input="т", params={"max_words": 17}))
    assert "17 слов" in req.system
