# Как внести вклад

1. `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`
2. Новая версия промпта: файл `prompts/<задача>/vN.yaml` с `changelog` (что изменили и почему).
3. Новые кейсы: добавьте в `scripts/gen_cases.py` (seed фиксирован) и запустите скрипт; ручные
   сложные кейсы лежат в списках `hard`/`ATTACKS` внутри генератора.
4. Перед PR должно быть зелёным:
   ```bash
   ruff check . && ruff format --check . && mypy && pytest -q
   ```
5. Не добавляйте ключи и реальные персональные данные. Цифры mock в отчётах не выдавайте за замеры модели.
