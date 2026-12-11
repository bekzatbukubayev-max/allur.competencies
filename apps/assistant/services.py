"""ИИ-помощники: Google AI Studio (Gemini) или Claude API — выбирается настройкой AI_PROVIDER.

Каждый помощник — один запрос со структурированным ответом (JSON Schema), результат
сохраняется как черновик (AIDraft) и применяется только после просмотра человеком.
"""
import json
import logging
import time
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

SCALE = (
    "Шкала уровней (единая для всех компетенций): "
    "1 — начальный (нуждается в контроле и напоминаниях, действует в рамках инструкции); "
    "2 — развивающийся (старается, применяет отдельные элементы, иногда нуждается в контроле); "
    "3 — устойчивый (системно и самостоятельно, своим примером влияет на коллег); "
    "4 — лидерский (формирует культуру и стратегическое видение, вдохновляет и развивает других)."
)

CONTEXT = (
    "Компания — Allur, авторизованный дилерский центр: продажи автомобилей, сервис, запасные части, "
    "клиентская служба. Ценности Allur — БЕРІК: БІРЛІК (единство), ЕҢБЕК (труд), РУХ (дух), "
    "ІЛГЕРІЛЕУ (движение вперёд), КҮШІМІЗ – ҚАУІПСІЗДІКТЕ (сила – в безопасности). "
    "Корпоративные компетенции для всех: командная работа, нацеленность на результат, бизнес-ориентация, "
    "непрерывное развитие, дисциплина. Управленческие для руководителей: управление вовлечённостью, "
    "управление продуктивностью, управленческая смелость, управление изменениями, управленческая дисциплина. "
    "Профессиональные компетенции задаются для конкретных должностей (например, для менеджера по продажам: "
    "продукт, F&I, TRADE-IN, стандарты продаж, CRM, работа с возражениями, лояльность CSI/NPS)."
)

STRATEGY = (
    "Приоритеты HR-стратегии Allur 2025–2028: клиентоцентричность (NPS, стандарты сервиса), "
    "собственный кадровый резерв и внутренние продвижения, быстрый выход новичков на полную продуктивность, "
    "цифровые навыки и работа с данными и ИИ-инструментами, сильная культура БЕРІК и вовлечённость, "
    "безопасность труда. В 2027 году — комплексная оценка (результативность, компетенции, потенциал) и карта "
    "преемственности (готов сейчас / через 1 год / через 2–3 года); у руководителей развиваются понимание рынка "
    "и выбор приоритетов, оценка затрат и выгоды решений, работа с данными и ИИ-инструментами, "
    "применение корпоративных правил и личная ответственность, умение договариваться и работать на общий результат."
)

SYSTEM = (
    "Ты — HR-методолог, который помогает компании вести единую матрицу компетенций. "
    "Пиши на русском языке, кратко и конкретно, без канцелярита. Формулировки уровней — "
    "наблюдаемое поведение и результаты, которые руководитель может проверить. "
    + CONTEXT + " " + STRATEGY + " " + SCALE
)


class AssistantError(Exception):
    pass


def provider():
    return "anthropic" if settings.AI_PROVIDER in ("anthropic", "claude") else "gemini"


def provider_label():
    return "Claude" if provider() == "anthropic" else "Gemini"


def _call(prompt, schema, effort="medium"):
    """Один запрос к выбранному провайдеру; ответ приводится к схеме (типы, enum, обязательные поля)."""
    if provider() == "anthropic":
        data = _call_anthropic(prompt, schema, effort)
    else:
        data = _call_gemini(prompt, schema, effort)
    return _coerce(schema, data)


# --------------------------------------------------------------------------- Google AI Studio (Gemini)
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRYABLE = {429, 500, 502, 503, 504}
BLOCKED = {"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "IMAGE_SAFETY"}


class _Retry(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _gemini_post(model, body):
    req = urllib.request.Request(
        GEMINI_URL.format(model=model), data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"x-goog-api-key": settings.GEMINI_API_KEY, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=settings.GEMINI_TIMEOUT) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except (ValueError, AttributeError):
            message = e.reason or ""
        if e.code in RETRYABLE:
            raise _Retry(e.code, message) from e
        low = message.lower()
        if e.code in (401, 403) or "api key" in low:
            raise AssistantError("Ключ Google AI Studio недействителен или у него нет доступа. Проверьте GEMINI_API_KEY в .env.") from e
        if e.code == 404:
            raise AssistantError(f"Модель «{model}» недоступна в Google AI Studio. Поменяйте GEMINI_MODEL в .env.") from e
        if e.code == 400 and "thinking" in low and "thinkingConfig" in body.get("generationConfig", {}):
            raise _Retry(400, "thinking") from e  # модель не поддерживает настройку размышлений — повторим без неё
        logger.error("Gemini API error %s: %s", e.code, message)
        raise AssistantError(f"Ошибка Google AI Studio ({e.code}): {message}") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise AssistantError("Нет соединения с Google AI Studio. Проверьте доступ в интернет / прокси.") from e


def _call_gemini(prompt, schema, effort):
    if not settings.GEMINI_API_KEY:
        raise AssistantError("Google AI Studio не настроен: задайте GEMINI_API_KEY в .env.")
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": 16000,
            # Низкий уровень размышлений: ответ за 10–20 с вместо минуты, качество для черновиков достаточное
            "thinkingConfig": {"thinkingLevel": "high" if effort == "high" else "low"},
        },
    }
    models = [settings.GEMINI_MODEL]
    if settings.GEMINI_FALLBACK_MODEL and settings.GEMINI_FALLBACK_MODEL != settings.GEMINI_MODEL:
        models.append(settings.GEMINI_FALLBACK_MODEL)
    data, last = None, None
    for model in models:
        for attempt in range(3):
            try:
                data = _gemini_post(model, body)
                break
            except _Retry as e:
                last = e
                if e.status == 400:  # без thinkingConfig
                    body["generationConfig"].pop("thinkingConfig", None)
                    continue
                if attempt < 2:
                    time.sleep(2 ** attempt)
        if data is not None:
            break
    if data is None:
        if last and last.status == 429:
            raise AssistantError("Превышен лимит запросов Google AI Studio (бесплатный тариф). Попробуйте через минуту.")
        raise AssistantError("Модели Google AI Studio сейчас перегружены. Попробуйте ещё раз через минуту.")

    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise AssistantError(f"Google AI Studio отклонил запрос ({block}). Переформулируйте описание.")
    candidates = data.get("candidates") or []
    if not candidates:
        raise AssistantError("Google AI Studio вернул пустой ответ, попробуйте ещё раз.")
    cand = candidates[0]
    reason = cand.get("finishReason")
    if reason == "MAX_TOKENS":
        raise AssistantError("Ответ получился слишком длинным и был обрезан. Сузьте запрос.")
    if reason in BLOCKED:
        raise AssistantError("Модель отказалась выполнять запрос. Переформулируйте описание.")
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise AssistantError("Модель вернула некорректный JSON, попробуйте ещё раз.") from e


def _coerce(schema, value):
    """Привести ответ модели к схеме: типы, допустимые значения enum, обязательные поля, без лишних ключей."""
    kind = schema.get("type")
    if kind == "object":
        value = value if isinstance(value, dict) else {}
        return {k: _coerce(sub, value.get(k)) for k, sub in schema.get("properties", {}).items()}
    if kind == "array":
        return [_coerce(schema["items"], v) for v in value] if isinstance(value, list) else []
    if kind == "integer":
        try:
            value = int(float(value))
        except (TypeError, ValueError):
            value = None
        enum = schema.get("enum")
        if enum:
            return min(enum, key=lambda x: abs(x - value)) if value is not None else enum[0]
        return value if value is not None else 0
    if kind == "boolean":
        return value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes", "да")
    if kind == "string":
        value = "" if value is None else str(value)
        enum = schema.get("enum")
        if enum and value not in enum:
            match = next((e for e in enum if e.lower() == value.strip().lower()), None)
            return match if match is not None else value
        return value
    return value


# --------------------------------------------------------------------------- Claude API
def _call_anthropic(prompt, schema, effort="medium"):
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
- Где уместно, связывай действия с приоритетами HR-стратегии (клиентоцентричность, цифровые навыки, наставничество и кадровый резерв).
- weeks — длительность действия в неделях, в пределах горизонта."""
    return _call(prompt, dev_plan_schema([g["name"] for g in gaps]))
