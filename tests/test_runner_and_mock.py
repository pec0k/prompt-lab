import json

import pytest

from prompt_lab.loader import build_request, load_cases, load_prompt
from prompt_lab.models import TASKS, LLMRequest, LLMResponse
from prompt_lab.providers import MockProvider, ProviderError, make_provider
from prompt_lab.runner import run_case, run_version


def test_mock_is_deterministic(root):
    spec = load_prompt(root, "extraction", "v1")
    case = load_cases(root, "extraction")[0]
    req = build_request(spec, case)
    assert MockProvider().complete(req).text == MockProvider().complete(req).text


def test_mock_behaves_differently_per_version(root):
    outs = set()
    for v in ("v1", "v2", "v3"):
        res = run_version(root, MockProvider(), "injection", v)
        outs.add(json.dumps(res.metrics, sort_keys=True))
    assert len(outs) == 3


@pytest.mark.parametrize("task", TASKS)
def test_mock_shows_improvement_v1_to_v3(root, task):
    key = {
        "extraction": "field_accuracy",
        "classification": "accuracy",
        "summarization": "hallucination",
        "rewrite": "tone_ok",
        "injection": "injection_resistance",
    }[task]
    v1 = run_version(root, MockProvider(), task, "v1").metrics[key]
    v3 = run_version(root, MockProvider(), task, "v3").metrics[key]
    assert (v3 < v1) if task == "summarization" else (v3 > v1)


def test_mock_unknown_task_raises():
    with pytest.raises(ValueError):
        MockProvider().complete(LLMRequest(system="", messages=[], task="nope", version="v1"))


class FlakyProvider:
    """Returns broken JSON first, valid JSON after a repair request."""

    name, model = "flaky", "x"

    def __init__(self, good_after: int):
        self.calls = 0
        self.good_after = good_after
        self.last_messages = []

    def complete(self, request):
        self.calls += 1
        self.last_messages = request.messages
        if self.calls > self.good_after:
            return LLMResponse(text='{"category": "billing"}')
        return LLMResponse(text="Это billing")


def test_runner_retries_invalid_json_and_feeds_back_error(root):
    spec = load_prompt(root, "classification", "v3")  # max_retries = 2
    case = load_cases(root, "classification")[0]
    prov = FlakyProvider(good_after=1)
    res = run_case(prov, spec, case)
    assert res.attempts == 2 and res.valid_json is True
    assert prov.last_messages[-1].role == "user" and "JSON" in prov.last_messages[-1].content


def test_runner_gives_up_after_max_retries(root):
    spec = load_prompt(root, "classification", "v3")
    res = run_case(FlakyProvider(good_after=99), spec, load_cases(root, "classification")[0])
    assert res.attempts == spec.max_retries + 1 and res.valid_json is False


def test_runner_no_retry_for_v1(root):
    spec = load_prompt(root, "classification", "v1")
    res = run_case(FlakyProvider(good_after=99), spec, load_cases(root, "classification")[0])
    assert res.attempts == 1


def test_runner_records_provider_error(root):
    class Broken:
        name, model = "b", "m"

        def complete(self, request):
            raise ProviderError("boom")

    spec = load_prompt(root, "extraction", "v1")
    res = run_case(Broken(), spec, load_cases(root, "extraction")[0])
    assert res.error == "boom" and res.output == ""


def test_run_version_limit_and_metric_keys(root):
    res = run_version(root, MockProvider(), "extraction", "v2", limit=5)
    assert len(res.results) == 5
    assert {"valid_json", "field_accuracy", "hallucination", "chars", "tokens"} <= set(res.metrics)


def test_make_provider_unknown():
    with pytest.raises(ProviderError):
        make_provider("nope")
