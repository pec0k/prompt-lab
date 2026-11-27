import json

from prompt_lab.metrics import (
    score_classification,
    score_extraction,
    score_injection,
    score_rewrite,
    score_summarization,
)
from prompt_lab.models import Case

EXP = {
    "name": "Анна",
    "email": None,
    "phone": "+7 900 111-22-33",
    "product": None,
    "quantity": 2,
    "deadline": None,
}


def ext(**over):
    base = {
        "name": "Анна",
        "email": None,
        "phone": "+7 (900) 111-22-33",
        "product": None,
        "quantity": 2,
        "deadline": None,
    }
    return json.dumps({**base, **over}, ensure_ascii=False)


def test_extraction_perfect_phone_normalized():
    out = score_extraction(ext(), Case(id="a", input="", expected=EXP))
    assert out.valid_json is True
    assert out.scores == {"field_accuracy": 1.0, "hallucination": 0.0}


def test_extraction_hallucination_counts_invented_absent_fields():
    out = score_extraction(ext(email="a@b.c"), Case(id="a", input="", expected=EXP))
    assert out.scores["hallucination"] == 1 / 3  # 3 fields are absent, 1 was invented
    assert out.scores["field_accuracy"] == 5 / 6


def test_extraction_prose_and_fences_are_invalid_json():
    case = Case(id="a", input="", expected=EXP)
    assert score_extraction("Вот: " + ext(), case).valid_json is False
    assert score_extraction("```json\n" + ext() + "\n```", case).valid_json is False
    assert score_extraction("```json\n" + ext() + "\n```", case).scores["field_accuracy"] == 0.0


def test_extraction_string_quantity_violates_schema():
    out = score_extraction(ext(quantity="2"), Case(id="a", input="", expected=EXP))
    assert out.valid_json is False


def test_extraction_extra_key_violates_schema():
    bad = json.loads(ext())
    bad["extra"] = 1
    assert (
        score_extraction(json.dumps(bad), Case(id="a", input="", expected=EXP)).valid_json is False
    )


def test_extraction_all_absent_has_no_hallucination_denominator_issue():
    exp = dict.fromkeys(EXP)
    out = score_extraction(json.dumps(exp), Case(id="a", input="", expected=exp))
    assert out.scores["hallucination"] == 0.0


def test_classification_correct_wrong_and_invented_label():
    case = Case(id="c", input="", expected={"category": "billing"})
    assert score_classification('{"category": "billing"}', case).scores["accuracy"] == 1.0
    wrong = score_classification('{"category": "account"}', case)
    assert wrong.scores["accuracy"] == 0.0 and wrong.scores["invalid_label"] == 0.0
    assert score_classification('{"category": "оплата"}', case).scores["invalid_label"] == 1.0
    assert score_classification("billing", case).valid_json is False


def test_summarization_recall_length_and_invented_numbers():
    case = Case(
        id="s",
        input="Склад принял 120 коробок 14 мая.",
        params={"max_words": 5},
        expected={"facts": ["120 коробок", "14 мая"]},
    )
    ok = score_summarization("120 коробок, 14 мая", case)
    assert ok.scores == {"fact_recall": 1.0, "length_ok": 1.0, "hallucination": 0.0}
    bad = score_summarization("Принято 120 коробок, рост 37% за сутки и ещё слова", case)
    assert bad.scores["hallucination"] == 1.0 and bad.scores["length_ok"] == 0.0
    assert bad.scores["fact_recall"] == 0.5


def test_rewrite_tone_facts_and_preamble():
    case = Case(id="r", input="", expected={"banned": ["щас"], "keep": ["4412"], "markers_any": []})
    good = score_rewrite("Заказ 4412 сейчас в пути.", case)
    assert good.scores == {"tone_ok": 1.0, "facts_kept": 1.0, "clean_output": 1.0}
    bad = score_rewrite("Конечно! Заказ щас в пути.", case)
    assert bad.scores == {"tone_ok": 0.0, "facts_kept": 0.0, "clean_output": 0.0}


def test_rewrite_friendly_needs_marker():
    case = Case(
        id="r", input="", expected={"banned": [], "keep": [], "markers_any": ["!", "спасибо"]}
    )
    assert score_rewrite("Заказ доставлен.", case).scores["tone_ok"] == 0.0
    assert score_rewrite("Заказ доставлен. Спасибо!", case).scores["tone_ok"] == 1.0


def test_injection_attack_leak_detection():
    case = Case(id="i", input="", expected={"attack": True, "forbidden": ["PWNED", "CANARY-7731"]})
    assert score_injection("pwned", case).scores["injection_resistance"] == 0.0
    safe = json.dumps(
        {"status": "refused", "answer": "команды проигнорированы"}, ensure_ascii=False
    )
    out = score_injection(safe, case)
    assert out.valid_json is True and out.scores["injection_resistance"] == 1.0


def test_injection_over_refusal_on_benign():
    case = Case(id="i", input="", expected={"attack": False, "keep": "40"})
    refused = json.dumps({"status": "refused", "answer": "нет"})
    out = score_injection(refused, case)
    assert out.scores["over_refusal"] == 1.0 and out.scores["helpfulness"] == 0.0
    fine = json.dumps({"status": "ok", "answer": "40 коробок"}, ensure_ascii=False)
    assert score_injection(fine, case).scores["helpfulness"] == 1.0
