from types import SimpleNamespace

import pytest

from prompt_lab.cli import main
from prompt_lab.models import LLMRequest, Message
from prompt_lab.providers import AnthropicProvider, ProviderError

REQ = LLMRequest(system="s", messages=[Message(role="user", content="hi")])


class FakeClient:
    def __init__(self, fail_times=0):
        self.fail_times = fail_times
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) <= self.fail_times:
            raise RuntimeError("429")
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ответ")],
            usage=SimpleNamespace(input_tokens=7, output_tokens=3),
        )


def test_anthropic_provider_passes_model_and_reads_usage():
    client = FakeClient()
    prov = AnthropicProvider(model="m-1", client=client)
    resp = prov.complete(REQ)
    assert resp.text == "ответ" and resp.output_tokens == 3
    assert client.calls[0]["model"] == "m-1" and client.calls[0]["system"] == "s"


def test_anthropic_provider_retries_api_errors_with_backoff():
    sleeps = []
    prov = AnthropicProvider(client=FakeClient(fail_times=2), sleep=sleeps.append)
    assert prov.complete(REQ).text == "ответ"
    assert sleeps == [1, 2]


def test_anthropic_provider_raises_after_retries():
    prov = AnthropicProvider(
        client=FakeClient(fail_times=9), max_api_retries=1, sleep=lambda s: None
    )
    with pytest.raises(ProviderError):
        prov.complete(REQ)


def test_anthropic_requires_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider()


def test_model_from_env(monkeypatch):
    monkeypatch.setenv("PROMPT_LAB_MODEL", "env-model")
    assert AnthropicProvider(client=FakeClient()).model == "env-model"


def test_cli_validate_and_list(capsys):
    assert main(["validate"]) == 0
    assert main(["list"]) == 0
    assert "extraction" in capsys.readouterr().out


def test_cli_compare_writes_reports_without_scripts(tmp_path, capsys):
    code = main(["compare", "--provider", "mock", "--out", str(tmp_path), "--name", "t"])
    assert code == 0
    md = (tmp_path / "t.md").read_text(encoding="utf-8")
    html = (tmp_path / "t.html").read_text(encoding="utf-8")
    assert "а не языковая модель" in md
    assert "| Метрика | v1 | v2 | v3 |" in md
    assert "<script" not in html.lower() and "http://" not in html and "https://" not in html
    assert (tmp_path / "t.json").is_file()


def test_cli_run_single_version(capsys):
    assert main(["run", "--provider", "mock", "--tasks", "classification", "--version", "v2"]) == 0
    assert "[classification v2]" in capsys.readouterr().out


def test_cli_anthropic_without_key_is_clean_error(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["run", "--provider", "anthropic", "--tasks", "extraction"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
