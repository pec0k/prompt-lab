import json
import threading

import httpx
import pytest

from prompt_lab.cache import CachedProvider, request_key
from prompt_lab.models import LLMRequest, LLMResponse, Message
from prompt_lab.providers import OpenAICompatProvider, ProviderError
from prompt_lab.stats import bootstrap_ci, paired_diff, pearson, spearman

REQ = LLMRequest(system="s", messages=[Message(role="user", content="hi")])


def test_bootstrap_ci_contains_mean_and_is_deterministic():
    vals = [0.0, 1.0] * 20
    lo, hi = bootstrap_ci(vals, seed=1)
    assert lo < 0.5 < hi
    assert bootstrap_ci(vals, seed=1) == (lo, hi)


def test_bootstrap_ci_narrower_with_more_data():
    small = bootstrap_ci([0.0, 1.0] * 5, seed=2)
    big = bootstrap_ci([0.0, 1.0] * 100, seed=2)
    assert big[1] - big[0] < small[1] - small[0]


def test_bootstrap_ci_degenerate():
    assert bootstrap_ci([1.0]) is None
    assert bootstrap_ci([1.0, 1.0, 1.0]) == (1.0, 1.0)


def test_paired_diff_uses_common_ids_only():
    mean_diff, ci, n = paired_diff({"a": 0.0, "b": 0.0, "c": 1.0}, {"a": 1.0, "b": 1.0, "d": 0.0})
    assert n == 2 and mean_diff == 1.0 and ci == (1.0, 1.0)
    assert paired_diff({}, {"a": 1.0}) == (0.0, None, 0)


def test_pearson_and_spearman():
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2, 3, 4], [1, 4, 9, 100]) == pytest.approx(1.0)
    assert pearson([1, 1, 1], [1, 2, 3]) is None
    assert spearman([1, 2], [1, 2]) is None


def test_spearman_handles_ties():
    assert spearman([1, 1, 2, 3], [1, 1, 2, 3]) == pytest.approx(1.0)


class Counting:
    name = "fake"
    model = "m"

    def __init__(self):
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        return LLMResponse(text=f"ответ {self.calls}")


def test_cache_serves_repeat_request_from_disk(tmp_path):
    inner = Counting()
    cached = CachedProvider(inner, tmp_path)
    first = cached.complete(REQ)
    second = cached.complete(REQ)
    assert first.text == second.text and inner.calls == 1
    assert (cached.hits, cached.misses) == (1, 1)


def test_cache_persists_between_instances(tmp_path):
    CachedProvider(Counting(), tmp_path).complete(REQ)
    inner = Counting()
    assert CachedProvider(inner, tmp_path).complete(REQ).text == "ответ 1"
    assert inner.calls == 0


def test_cache_key_depends_on_request_and_model():
    p = Counting()
    other = REQ.model_copy(update={"temperature": 0.7})
    assert request_key(p, REQ) != request_key(p, other)
    p2 = Counting()
    p2.model = "other"
    assert request_key(p, REQ) != request_key(p2, REQ)


def test_corrupt_cache_entry_is_a_miss(tmp_path):
    inner = Counting()
    cached = CachedProvider(inner, tmp_path)
    cached.complete(REQ)
    for f in tmp_path.rglob("*.json"):
        f.write_text("{broken", encoding="utf-8")
    cached.complete(REQ)
    assert inner.calls == 2


def test_cache_thread_safe_counters(tmp_path):
    cached = CachedProvider(Counting(), tmp_path)
    threads = [threading.Thread(target=cached.complete, args=(REQ,)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert cached.hits + cached.misses == 8


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok(request):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "привет"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
    )


def test_openai_provider_request_shape_and_usage():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return _ok(request)

    prov = OpenAICompatProvider(model="m", base_url="http://x/v1/", client=_client(handler))
    resp = prov.complete(REQ)
    assert seen["url"] == "http://x/v1/chat/completions"
    assert seen["body"]["model"] == "m"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "s"}
    assert resp.text == "привет" and resp.input_tokens == 5 and resp.output_tokens == 2


def test_openai_provider_retries_429_with_backoff():
    calls = []
    sleeps = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429) if len(calls) < 3 else _ok(request)

    prov = OpenAICompatProvider(model="m", client=_client(handler), sleep=sleeps.append)
    assert prov.complete(REQ).text == "привет"
    assert sleeps == [1, 2]


def test_openai_provider_does_not_retry_client_errors():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401)

    prov = OpenAICompatProvider(model="m", client=_client(handler), sleep=lambda s: None)
    with pytest.raises(ProviderError, match="401"):
        prov.complete(REQ)
    assert len(calls) == 1


def test_openai_provider_gives_up_after_retries():
    prov = OpenAICompatProvider(
        model="m",
        client=_client(lambda r: httpx.Response(503)),
        max_api_retries=2,
        sleep=lambda s: None,
    )
    with pytest.raises(ProviderError, match="503"):
        prov.complete(REQ)


def test_openai_provider_bad_format_and_missing_model():
    prov = OpenAICompatProvider(model="m", client=_client(lambda r: httpx.Response(200, json={})))
    with pytest.raises(ProviderError, match="format"):
        prov.complete(REQ)
    with pytest.raises(ProviderError, match="model"):
        OpenAICompatProvider(model="", client=_client(_ok)).complete(REQ)


def test_openai_provider_requires_key_and_never_leaks_it(monkeypatch):
    monkeypatch.delenv("AI_COMPAT_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="AI_COMPAT_API_KEY"):
        OpenAICompatProvider(model="m")


def test_openai_list_models():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    assert OpenAICompatProvider(model="m", client=_client(handler)).list_models() == ["a", "b"]


def test_secret_not_written_to_cache(tmp_path, monkeypatch):
    secret = "sk-test-SECRET-123"
    monkeypatch.setenv("AI_COMPAT_API_KEY", secret)
    prov = OpenAICompatProvider(model="m")
    prov._client = _client(_ok)
    CachedProvider(prov, tmp_path).complete(REQ)
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert secret not in f.read_text(encoding="utf-8")
