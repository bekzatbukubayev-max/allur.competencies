from django.db import transaction
from django.utils import timezone

from apps.matrix import services as matrix_services

from .models import Answer, Attempt, Choice, Question, Test


class BuilderError(Exception):
    pass


def questions_to_json(test):
    return [
        {
            "text": q.text, "kind": q.kind, "points": q.points,
            "choices": [{"text": c.text, "is_correct": c.is_correct} for c in q.choices.all()],
        }
        for q in test.questions.prefetch_related("choices")
    ]


def validate_questions(data):
    if not isinstance(data, list) or not data:
        raise BuilderError("Добавьте хотя бы один вопрос.")
    clean = []
    for i, q in enumerate(data, 1):
        text = str(q.get("text", "")).strip()
        kind = q.get("kind", Question.Kind.SINGLE)
        if kind not in Question.Kind.values:
            raise BuilderError(f"Вопрос {i}: неизвестный тип.")
        if not text:
            raise BuilderError(f"Вопрос {i}: пустой текст.")
        try:
            points = max(1, min(int(q.get("points") or 1), 100))
        except (TypeError, ValueError):
            points = 1
        choices = [
            {"text": str(c.get("text", "")).strip(), "is_correct": bool(c.get("is_correct"))}
            for c in q.get("choices", []) if str(c.get("text", "")).strip()
        ]
        correct = sum(c["is_correct"] for c in choices)
        if kind == Question.Kind.TEXT:
            choices = []
        elif len(choices) < 2:
            raise BuilderError(f"Вопрос {i}: нужно минимум 2 варианта ответа.")
        elif kind == Question.Kind.SINGLE and correct != 1:
            raise BuilderError(f"Вопрос {i}: отметьте ровно один верный вариант.")
        elif kind == Question.Kind.MULTIPLE and correct < 1:
            raise BuilderError(f"Вопрос {i}: отметьте хотя бы один верный вариант.")
        clean.append({"text": text, "kind": kind, "points": points, "choices": choices})
    return clean


@transaction.atomic
def save_questions(test, data):
    if test.attempts.exists():
        raise BuilderError("По тесту уже есть попытки — вопросы менять нельзя. Создайте копию теста.")
    clean = validate_questions(data)
    test.questions.all().delete()
    for order, q in enumerate(clean):
        question = Question.objects.create(test=test, text=q["text"], kind=q["kind"], points=q["points"], order=order)
        Choice.objects.bulk_create([Choice(question=question, **c) for c in q["choices"]])


@transaction.atomic
def copy_test(test, author):
    data = questions_to_json(test)
    new = Test.objects.create(
        title=f"{test.title} (копия)", description=test.description, competency=test.competency, level=test.level,
        pass_percent=test.pass_percent, time_limit_minutes=test.time_limit_minutes, max_attempts=test.max_attempts,
        is_published=False, author=author,
    )
    if data:
        save_questions(new, data)
    return new


def start_attempt(test, user):
    if not test.is_published:
        raise BuilderError("Тест не опубликован.")
    current = Attempt.objects.filter(test=test, user=user, status=Attempt.Status.IN_PROGRESS).first()
    if current:
        return current
    if test.max_attempts:
        used = Attempt.objects.filter(test=test, user=user).count()
        if used >= test.max_attempts:
            raise BuilderError(f"Исчерпан лимит попыток ({test.max_attempts}).")
    return Attempt.objects.create(test=test, user=user, max_score=test.max_score)


@transaction.atomic
def submit_attempt(attempt, post):
    """Автопроверка закрытых вопросов; открытые уходят на проверку."""
    if attempt.status != Attempt.Status.IN_PROGRESS:
        raise BuilderError("Попытка уже завершена.")
    attempt.answers.all().delete()
    needs_review = False
    for q in attempt.test.questions.prefetch_related("choices"):
        ans = Answer.objects.create(attempt=attempt, question=q)
        if q.kind == Question.Kind.TEXT:
            ans.text = post.get(f"q_{q.id}", "").strip()
            ans.points_awarded = None if ans.text else 0
            needs_review = needs_review or bool(ans.text)
        else:
            ids = {int(x) for x in post.getlist(f"q_{q.id}") if x.isdigit()}
            valid = {c.id: c for c in q.choices.all()}
            chosen = [valid[i] for i in ids if i in valid]
            ans.selected.set(chosen)
            correct = {c.id for c in valid.values() if c.is_correct}
            ans.points_awarded = float(q.points) if {c.id for c in chosen} == correct else 0.0
        ans.save()
    attempt.finished_at = timezone.now()
    if needs_review:
        attempt.status = Attempt.Status.NEEDS_REVIEW
        _score(attempt)
        attempt.save()
        return "Ответы отправлены. Открытые вопросы проверит проверяющий, после чего результат будет окончательным."
    return finalize(attempt)


def _score(attempt):
    answers = list(attempt.answers.all())
    attempt.score = sum(a.points_awarded or 0 for a in answers)
    attempt.max_score = attempt.test.max_score
    attempt.percent = round(100 * attempt.score / attempt.max_score, 1) if attempt.max_score else 0


def finalize(attempt, reviewer=None):
    _score(attempt)
    attempt.passed = attempt.percent >= attempt.test.pass_percent
    attempt.status = Attempt.Status.FINISHED
    if reviewer:
        attempt.reviewed_by = reviewer
    attempt.save()
    msg = f"Результат: {attempt.percent:g}% — {'тест сдан' if attempt.passed else 'тест не сдан'}."
    if attempt.passed:
        msg += " " + promotion_hook(attempt)
    return msg.strip()


def promotion_hook(attempt):
    """Успешный тест на уровень (текущий+1) автоматически создаёт заявку OK/NOK."""
    test = attempt.test
    if not (test.competency_id and test.level):
        return ""
    current = matrix_services.current_level(attempt.user, test.competency)
    if test.level <= current:
        return "Уровень по компетенции уже подтверждён."
    if test.level > current + 1:
        return (f"Тест проверяет уровень {test.level}, а текущий — {current}. "
                f"Повышение возможно только на одну ступень, поэтому заявка не создана.")
    try:
        req = matrix_services.create_promotion(
            attempt.user, test.competency, attempt.user,
            f"Автоматически: тест «{test.title}» сдан на {attempt.percent:g}%.", attempt=attempt,
        )
        return f"Создана заявка на повышение до уровня {req.to_level}, согласующий: {req.approver.full_name}."
    except matrix_services.DomainError as e:
        return f"Заявка на повышение не создана: {e}"
