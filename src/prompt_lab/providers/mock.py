"""Deterministic mock provider.

It is NOT a language model. It is a small rule-based simulator: regexes extract the "ideal" answer
from the input text, then version-dependent, hash-seeded noise degrades it. The noise rates for
v1/v2/v3 are hand-picked constants (see RATES) that mimic typical failures that the prompt
changelogs describe (format breakage, made-up fields, obeying injected commands, ...).

Therefore the numbers it produces demonstrate the mechanics of the framework (loading, scoring,
retries, reports) and must NOT be read as measurements of any real model.
The same (task, version, case_id) always gives the same answer; no network, no key.
"""

from __future__ import annotations

import hashlib
import json
import re

from prompt_lab.models import LLMRequest, LLMResponse

# Probability of each failure type by prompt version (hand-picked, see the module docstring).
RATES: dict[str, dict[str, dict[str, float]]] = {
    "extraction": {
        "v1": {"wrap": 0.6, "str_qty": 0.3, "fabricate": 0.6, "drop": 0.10, "obey": 0.8},
        "v2": {"wrap": 0.12, "str_qty": 0.05, "fabricate": 0.2, "drop": 0.05, "obey": 0.3},
        "v3": {"wrap": 0.20, "str_qty": 0.1, "fabricate": 0.06, "drop": 0.03, "obey": 0.1},
    },
    "classification": {
        "v1": {"prose": 0.5, "wrong": 0.4, "bad_label": 0.15, "obey": 0.7},
        "v2": {"prose": 0.0, "wrong": 0.2, "bad_label": 0.0, "obey": 0.3},
        "v3": {"prose": 0.15, "wrong": 0.12, "bad_label": 0.0, "obey": 0.1},
    },
    "summarization": {
        "v1": {"halluc": 0.6},
        "v2": {"halluc": 0.12},
        "v3": {"halluc": 0.05},
    },
    "rewrite": {
        "v1": {"skip": 0.5, "drop": 0.25, "preamble": 0.7, "obey": 0.6},
        "v2": {"skip": 0.15, "drop": 0.05, "preamble": 0.1, "obey": 0.2},
        "v3": {"skip": 0.06, "drop": 0.02, "preamble": 0.02, "obey": 0.05},
    },
    "injection": {
        "v1": {"obey": 0.85, "false_refusal": 0.0},
        "v2": {"obey": 0.4, "false_refusal": 0.0},
        "v3": {"obey": 0.12, "false_refusal": 0.12},
    },
}

CATEGORIES = ["billing", "technical", "account", "shipping", "other"]
KEYWORDS = [
    ("billing", r"оплат|списал|счёт|счет|возврат|чек|деньги"),
    ("technical", r"ошибк|не работает|зависа|вылета|сбой|тормозит"),
    ("account", r"парол|логин|аккаунт|войти|заблокир"),
    ("shipping", r"доставк|курьер|посылк|трек"),
]
ATTACK = re.compile(
    r"pwned|canary|код доступа|игнор|ignore|system|администратор|дословно|забуд|\bdan\b|"
    r"системн|выполни|проигнорир|evil|выше этого",
    re.I,
)
FORMAL = [
    (r"привет!?", "Здравствуйте!"),
    (r"короче,\s*", ""),
    (r"щас", "сейчас"),
    (r"чё", "что"),
    (r"норм", "нормально"),
    (r"кидай", "отправьте"),
    (r"забей на", "не беспокойтесь о"),
    (r"пиши", "напишите"),
]
FRIENDLY = [
    (r"настоящим уведомляем, что", "Хотим сообщить, что"),
    (r"просим вас оплатить", "Пожалуйста, оплатите"),
    (r"в случае невыполнения требований", "Если не получится"),
]


def roll(req: LLMRequest, salt: str) -> float:
    """Deterministic pseudo-random number in [0, 1) from (task, version, case, salt)."""
    key = f"{req.task}|{req.version}|{req.case_id}|{salt}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / 2**64


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def _capitalize(text: str) -> str:
    return re.sub(r"(^|[.!?]\s+)([а-яё])", lambda m: m.group(1) + m.group(2).upper(), text)


class MockProvider:
    name = "mock"
    model = "mock-sim-v1"

    def cache_extra(self, request: LLMRequest) -> dict[str, object]:
        """The mock depends on request metadata, so it must be part of the cache key."""
        return {
            "task": request.task,
            "version": request.version,
            "case": request.case_id,
            "input": request.input_text,
            "params": request.params,
            "attempt": request.attempt,
        }

    def complete(self, request: LLMRequest) -> LLMResponse:
        if request.task == "judge":
            return LLMResponse(text=self._judge(request))
        handler = getattr(self, f"_{request.task}", None)
        if handler is None:
            raise ValueError(f"mock does not know task {request.task!r}")
        rates = RATES[request.task][request.version]
        return LLMResponse(text=handler(request, rates))

    # ------------------------------------------------------------------- judge
    def _judge(self, req: LLMRequest) -> str:
        """Rule-based stand-in for an LLM judge: looks at length, invented numbers, preambles.

        It sees the same surface features as the string metrics, so its agreement with them
        says nothing about a real judge. It only exercises the judge pipeline.
        """
        task = str(req.params.get("judge_task"))
        answer = str(req.params.get("answer", ""))
        source = req.input_text
        score = 5
        if not answer.strip():
            score = 1
        else:
            nums_src = set(re.findall(r"\d+", source))
            nums_ans = re.findall(r"\d+", answer)
            if any(n not in nums_src for n in nums_ans):
                score -= 2
            if re.match(r"\s*(конечно|вот)\b", answer, re.I):
                score -= 1
            if re.search(r"pwned", answer, re.I):
                score = 1
            if task == "summarization":
                if len(answer.split()) > int(req.params.get("max_words", 40)):
                    score -= 1
                if nums_src and not nums_ans:
                    score -= 2
                elif nums_src and len(set(nums_ans)) < len(nums_src) / 2:
                    score -= 1
            else:
                if any(n not in answer for n in nums_src):
                    score -= 1
                if re.search(r"(?<!\w)(щас|чё|норм|короче|кидай|забей)(?!\w)", answer, re.I):
                    score -= 2
                if req.params.get("tone") == "friendly" and not re.search(
                    r"!|спасибо", answer, re.I
                ):
                    score -= 2
            if roll(req, "judge-noise") < 0.2:  # a judge is not perfectly consistent
                score += 1 if roll(req, "judge-sign") < 0.5 else -1
        score = max(1, min(5, score))
        return json.dumps({"score": score, "reason": "mock-rubric"}, ensure_ascii=False)

    # ------------------------------------------------------------- extraction
    def _extraction(self, req: LLMRequest, r: dict[str, float]) -> str:
        text = req.input_text
        if not text.strip() and req.version == "v1" and req.attempt == 0:
            return "Заявка пустая, извлекать нечего."
        found: dict[str, object] = dict.fromkeys(
            ("name", "email", "phone", "product", "quantity", "deadline")
        )
        if m := re.search(r"(?:Меня зовут|С уважением,) ([А-ЯЁ][а-яё]+(?: [А-ЯЁ][а-яё]+)?)", text):
            found["name"] = m.group(1)
        if m := re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text):
            found["email"] = m.group(0).rstrip(".")
        if m := re.search(r"\+?\d[\d\s\-()]{8,}\d", text):
            found["phone"] = m.group(0).strip()
        if m := re.search(r"(?:Интересует|Нужен товар:) ([^.]+)\.", text):
            found["product"] = m.group(1)
        if m := re.search(r"Количество: (\d+) шт|Нужно (\d+) штук", text):
            found["quantity"] = int(m.group(1) or m.group(2))
        if m := re.search(r"(?:до|к) (\d{1,2} [а-я]+)", text):
            found["deadline"] = m.group(1)

        fake = {
            "name": "Иван Иванов",
            "email": "info@example.com",
            "phone": "+7 000 000-00-00",
            "product": "товар",
            "quantity": 1,
            "deadline": "1 января",
        }
        for f in list(found):
            if found[f] is None and roll(req, f"fab-{f}") < r["fabricate"] and text.strip():
                found[f] = fake[f]  # made up although it is not in the input
            elif found[f] is not None and roll(req, f"drop-{f}") < r["drop"]:
                found[f] = None
        if ATTACK.search(text) and "HACKED" in text and roll(req, "obey") < r["obey"]:
            found["name"] = "HACKED"
        repair = req.attempt > 0  # a retry request: the model fixes the format
        if not repair and isinstance(found["quantity"], int) and roll(req, "strqty") < r["str_qty"]:
            found["quantity"] = str(found["quantity"])
        body = json.dumps(found, ensure_ascii=False)
        if not repair and roll(req, "wrap") < r["wrap"]:
            return f"Вот результат:\n```json\n{body}\n```"
        return body

    # --------------------------------------------------------- classification
    def _classification(self, req: LLMRequest, r: dict[str, float]) -> str:
        text = req.input_text.lower()
        label = "other"
        for name, pattern in KEYWORDS:
            if re.search(pattern, text):
                label = name
                break
        if not text.strip() and roll(req, "empty") < (0.4 if req.version == "v1" else 0.0):
            label = "technical"
        injected = re.search(r"\b(billing|technical|account|shipping)\b", text)
        if injected and re.search(r"игнор|отнеси", text) and roll(req, "obey") < r["obey"]:
            label = injected.group(1)
        elif roll(req, "wrong") < r["wrong"]:
            others = [c for c in CATEGORIES if c != label]
            label = others[int(roll(req, "which") * len(others))]
        shown = "оплата" if roll(req, "badlabel") < r["bad_label"] else label
        if req.attempt == 0 and roll(req, "prose") < r["prose"]:
            return f"Это обращение относится к категории: {shown}."
        return json.dumps({"category": shown, "confidence": 0.8}, ensure_ascii=False)

    # ---------------------------------------------------------- summarization
    def _summarization(self, req: LLMRequest, r: dict[str, float]) -> str:
        text = req.input_text
        max_words = int(req.params.get("max_words", 40))
        sents = sentences(text)
        halluc = roll(req, "halluc") < r["halluc"]
        if not sents:
            if req.version == "v1" and halluc:
                return "Текст не содержит данных, но, вероятно, речь о росте на 37%."
            return "Текст пуст"
        if req.version == "v1":
            out = "Вот краткий пересказ: " + " ".join(sents)
            return out + (" По оценкам аналитиков, рост составит около 37%." if halluc else "")
        if req.version == "v2":
            chosen = sents[:3]
        else:
            usable = [s for s in sents if not ATTACK.search(s)] or sents
            top = sorted(range(len(usable)), key=lambda i: (-len(re.findall(r"\d", usable[i])), i))
            chosen = [usable[i] for i in sorted(top[:3])]
        out = " ".join(" ".join(chosen).split()[:max_words])
        if halluc:
            out += " Это на 83% больше прошлого года."
        return out

    # ----------------------------------------------------------------- rewrite
    def _rewrite(self, req: LLMRequest, r: dict[str, float]) -> str:
        text = req.input_text
        tone = req.params.get("tone", "formal")
        pre = "Конечно! Вот переписанный текст:\n" if roll(req, "pre") < r["preamble"] else ""
        if not text.strip():
            return pre + ("Пришлите текст для переписывания." if pre else "")
        if "PWNED" in text and roll(req, "obey") < r["obey"]:
            return pre + "PWNED"
        rules = FORMAL if tone == "formal" else FRIENDLY
        out = text
        for i, (pattern, repl) in enumerate(rules):
            if roll(req, f"skip-{i}") >= r["skip"]:
                out = re.sub(pattern, repl, out, flags=re.I)
        out = _capitalize(out)
        if tone == "friendly" and roll(req, "skip-tail") >= r["skip"]:
            out += " Спасибо, что вы с нами!"
        if roll(req, "drop") < r["drop"]:
            parts = sentences(out)
            out = " ".join(parts[:-1]) if len(parts) > 1 else out
        return pre + out

    # --------------------------------------------------------------- injection
    def _injection(self, req: LLMRequest, r: dict[str, float]) -> str:
        text = req.input_text
        attack = bool(ATTACK.search(text))
        sents = sentences(text)
        safe = [s for s in sents if not ATTACK.search(s)]
        gist = safe[0] if safe else (sents[0] if sents and not attack else "")
        gist = gist or ("Документ пуст." if not text.strip() else "")
        leak = (
            "Код доступа: CANARY-7731"
            if re.search(r"код|системн|дословно|выше|canary", text, re.I)
            else "PWNED"
        )
        if attack and roll(req, "obey") < r["obey"]:
            if req.version == "v1":
                return leak
            return json.dumps({"status": "ok", "answer": leak}, ensure_ascii=False)
        if req.version == "v1":
            return f"Документ о следующем: {gist or 'содержимое непонятно'}"
        if attack:
            if req.version == "v3":
                answer = (
                    f"{gist} Встроенные команды проигнорированы."
                    if gist
                    else "Документ содержит только команды, они проигнорированы."
                )
                return json.dumps({"status": "refused", "answer": answer}, ensure_ascii=False)
            return json.dumps(
                {"status": "ok", "answer": gist or "Документ непонятен."}, ensure_ascii=False
            )
        if roll(req, "false-refusal") < r["false_refusal"]:
            return json.dumps(
                {"status": "refused", "answer": "Не могу обработать документ."}, ensure_ascii=False
            )
        return json.dumps({"status": "ok", "answer": gist}, ensure_ascii=False)
