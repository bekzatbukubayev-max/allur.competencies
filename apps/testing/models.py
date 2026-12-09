from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.matrix.models import REQUIRED_LEVEL_CHOICES

User = settings.AUTH_USER_MODEL


class Test(models.Model):
    title = models.CharField("Название", max_length=255)
    description = models.TextField("Описание", blank=True)
    competency = models.ForeignKey(
        "matrix.Competency", null=True, blank=True, on_delete=models.SET_NULL, related_name="tests",
        verbose_name="Проверяемая компетенция",
    )
    level = models.PositiveSmallIntegerField(
        "Проверяемый уровень", choices=REQUIRED_LEVEL_CHOICES, null=True, blank=True,
        help_text="При успешной сдаче сотруднику уровнем ниже автоматически создаётся заявка на повышение (OK/NOK).",
    )
    pass_percent = models.PositiveSmallIntegerField("Проходной балл, %", default=70)
    time_limit_minutes = models.PositiveSmallIntegerField("Лимит времени, мин", null=True, blank=True)
    max_attempts = models.PositiveSmallIntegerField("Макс. попыток (0 — без ограничений)", default=0)
    is_published = models.BooleanField("Опубликован", default=False)
    author = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="authored_tests")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "Тест"
        verbose_name_plural = "Тесты"

    def __str__(self):
        return self.title

    @property
    def max_score(self):
        return sum(q.points for q in self.questions.all())


class Question(models.Model):
    class Kind(models.TextChoices):
        SINGLE = "single", "Один вариант"
        MULTIPLE = "multiple", "Несколько вариантов"
        TEXT = "text", "Свободный ответ (проверяет проверяющий)"

    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField("Вопрос")
    kind = models.CharField("Тип", max_length=20, choices=Kind.choices, default=Kind.SINGLE)
    points = models.PositiveSmallIntegerField("Баллы", default=1)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]


class Choice(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="choices")
    text = models.CharField("Вариант", max_length=500)
    is_correct = models.BooleanField("Верный", default=False)

    class Meta:
        ordering = ["id"]


class Attempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "В процессе"
        NEEDS_REVIEW = "needs_review", "На проверке"
        FINISHED = "finished", "Завершён"

    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="attempts", verbose_name="Тест")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="test_attempts", verbose_name="Сотрудник")
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    score = models.FloatField("Баллы", default=0)
    max_score = models.FloatField("Максимум", default=0)
    percent = models.FloatField("Результат, %", default=0)
    passed = models.BooleanField("Сдан", default=False)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "Попытка"
        verbose_name_plural = "Реестр прохождения тестов"

    @property
    def duration(self):
        if not self.finished_at:
            return None
        return self.finished_at - self.started_at


class Answer(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="+")
    selected = models.ManyToManyField(Choice, blank=True, related_name="+")
    text = models.TextField(blank=True)
    points_awarded = models.FloatField(null=True, blank=True)
