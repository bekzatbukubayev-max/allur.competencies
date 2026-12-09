"""ИИ-помощники на Claude API.

Каждый помощник — один запрос со структурированным ответом (JSON Schema), результат
сохраняется как черновик (AIDraft) и применяется только после просмотра человеком.
"""
import json
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

SCALE = (
    "Шкала уровней (единая для всех компетенций): "
    "1 — базовый (выполняет под контролем, знает основы); "
    "2 — опытный (самостоятельно решает типовые задачи); "
    "3 — продвинутый (решает нестандартные задачи, наставляет других); "
    "4 — эксперт (задаёт стандарты, развивает направление в компании)."
)

SYSTEM = (
    "Ты — HR-методолог, который помогает компании вести единую матрицу компетенций. "
    "Пиши на русском языке, кратко и конкретно, без канцелярита. Формулировки уровней — "
    "наблюдаемое поведение и результаты, которые руководитель может проверить. "
    + SCALE
)


class AssistantError(Exception):
    pass


def _call(prompt, schema, effort="medium"):
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover
        raise AssistantError("Не установлен пакет anthropic: pip install -r requirements.txt") from e

    try:
        client = anthropic.Anthropic()
        response = client.beta.messages.create(
            model=settings.ANTHROPIC_MODEL,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            # При отказе модели по политике безопасности запрос автоматически повторяется на резервной модели
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as e:
        raise AssistantError(
            "Нет доступа к Claude API. Выполните `ant auth login` на сервере или задайте ANTHROPIC_API_KEY в .env."
        ) from e
    except anthropic.PermissionDeniedError as e:
        raise AssistantError("У ключа API нет прав на эту модель.") from e
    except anthropic.RateLimitError as e:
        raise AssistantError("Превышен лимит запросов к Claude API, попробуйте через минуту.") from e
    except anthropic.BadRequestError as e:
        if "credit balance" in str(e.message).lower():
            raise AssistantError(
                "На балансе Claude API закончились средства. Пополните баланс в Claude Console (Billing)."
            ) from e
        logger.exception("Claude API error")
        raise AssistantError(f"Ошибка Claude API ({e.status_code}): {e.message}") from e
    except anthropic.APIStatusError as e:
        logger.exception("Claude API error")
        raise AssistantError(f"Ошибка Claude API ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AssistantError("Нет соединения с Claude API. Проверьте доступ в интернет / прокси.") from e
    except anthropic.AnthropicError as e:
        logger.exception("Claude SDK error")
        raise AssistantError(f"Ошибка Claude API: {e}") from e
    except TypeError as e:
        # Нет учётных данных вовсе (SDK не смог собрать заголовки авторизации)
        raise AssistantError(
            "Claude API не настроен. Выполните `ant auth login` или задайте ANTHROPIC_API_KEY в .env."
        ) from e

    if response.stop_reason == "refusal":
        raise AssistantError("Модель отказалась выполнять запрос. Переформулируйте описание.")
    if response.stop_reason == "max_tokens":
        raise AssistantError("Ответ получился слишком длинным и был обрезан. Сузьте запрос.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise AssistantError("Модель вернула некорректный JSON, попробуйте ещё раз.") from e


def _obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


LEVEL = {"type": "integer", "enum": [1, 2, 3, 4]}
STR = {"type": "string"}


# --------------------------------------------------------------------------- 1. модель компетенций
COMPETENCY_MODEL_SCHEMA = _obj({
    "summary": STR,
    "clusters": {"type": "array", "items": _obj({
        "name": STR,
        "description": STR,
        "competencies": {"type": "array", "items": _obj({
            "name": STR,
            "description": STR,
            "required_level": LEVEL,
            "reuse_existing": {"type": "boolean"},
            "levels": {"type": "array", "items": _obj({"level": LEVEL, "description": STR})},
        })},
    })},
})


def generate_competency_model(position, department, description, existing_catalog):
    catalog = "\n".join(f"- {name}" for name in existing_catalog) or "(справочник пока пуст)"
    prompt = f"""Сформируй профиль компетенций для должности.

Должность: {position}
Подразделение / направление: {department or "не указано"}
Описание роли, задачи, контекст: {description or "не указано"}

Компетенции, которые уже есть в единой матрице компании:
{catalog}

Требования:
- 2–4 блока (кластера), всего 6–12 компетенций, только действительно значимые для роли.
- Если подходящая компетенция уже есть в справочнике, используй её точное название и поставь reuse_existing=true — матрица единая, дубли не нужны.
- Для каждой компетенции: краткое описание, требуемый уровень для этой должности и описания всех четырёх уровней (1–4).
- В summary — 1–2 предложения о логике профиля."""
    return _call(prompt, COMPETENCY_MODEL_SCHEMA)


# --------------------------------------------------------------------------- 2. тест
TEST_SCHEMA = _obj({
    "title": STR,
    "description": STR,
    "questions": {"type": "array", "items": _obj({
        "text": STR,
        "kind": {"type": "string", "enum": ["single", "multiple", "text"]},
        "choices": {"type": "array", "items": _obj({"text": STR, "is_correct": {"type": "boolean"}})},
    })},
})


def generate_test(competency, level, level_descriptions, n_questions, with_open, extra):
    levels = "\n".join(f"{lv}: {txt}" for lv, txt in sorted(level_descriptions.items())) or "(описаний уровней нет)"
    prompt = f"""Составь внутренний тест для подтверждения уровня {level} по компетенции «{competency.name}».

Описание компетенции: {competency.description or "нет"}
Описания уровней:
{levels}

Дополнительно от автора: {extra or "нет"}

Требования:
- {n_questions} вопросов, проверяющих именно уровень {level}: практические ситуации и применение, а не определения.
- Типы: "single" (ровно один верный вариант, 4 варианта) и "multiple" (2–3 верных из 5).
{"- 1–2 вопроса типа \"text\" (открытый ответ, choices пустой) для разбора кейса." if with_open else "- Без открытых вопросов."}
- Неверные варианты правдоподобные, без подсказок формулировкой.
- В description — для кого тест и что он проверяет."""
    return _call(prompt, TEST_SCHEMA)


# --------------------------------------------------------------------------- 3. план развития
def dev_plan_schema(competency_names):
    return _obj({
        "summary": STR,
        "milestones": {"type": "array", "items": _obj({
            "title": STR,
            "description": STR,
            "competency": {"type": "string", "enum": competency_names},
            "target_level": LEVEL,
            "activity": {"type": "integer", "enum": [70, 20, 10]},
            "evidence": STR,
            "weeks": {"type": "integer", "enum": [2, 4, 6, 8, 12, 16, 24]},
        })},
    })


def generate_dev_plan(person, gaps, horizon_months, extra):
    lines = []
    for g in gaps:
        nxt = g["descriptions"].get(g["level"] + 1, "")
        lines.append(
            f"- {g['name']}: сейчас {g['level']}, требуется {g['required']}. "
            f"Следующий уровень ({g['level'] + 1}): {nxt or 'описание отсутствует'}"
        )
    prompt = f"""Составь индивидуальный план развития (ИПР) сотрудника по модели 70/20/10.

Должность: {person.position.name if person.position else "не указана"}
Горизонт планирования: {horizon_months} мес.
Разрывы по компетенциям:
{chr(10).join(lines)}

Пожелания руководителя: {extra or "нет"}

Требования:
- Не больше 3 фокусов (компетенций) — с наибольшим разрывом. Повышение строго на одну ступень: target_level = текущий + 1.
- На каждый фокус 2–3 действия: activity=70 — практика на рабочем месте (основная часть), 20 — обучение через других
  (наставник, разборы, обратная связь), 10 — формальное обучение (курс, тренинг).
- title — конкретное действие с измеримым результатом («Взять 3 сложных обращения и довести до решения»), а не «изучить тему».
- evidence — чем подтверждается выполнение (документ, метрика, отзыв, протокол), кратко.
- weeks — длительность действия в неделях, в пределах горизонта."""
    return _call(prompt, dev_plan_schema([g["name"] for g in gaps]))
