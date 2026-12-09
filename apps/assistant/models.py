from django.conf import settings
from django.db import models
from django.utils import timezone


class AIDraft(models.Model):
    """Черновик, сгенерированный ИИ-помощником. Ничего не попадает в справочники,
    пока человек не просмотрит и не применит черновик."""

    class Kind(models.TextChoices):
        COMPETENCY_MODEL = "competency_model", "Модель компетенций для должности"
        TEST = "test", "Тест по компетенции"
        DEV_PLAN = "dev_plan", "План развития (вехи)"

    kind = models.CharField("Тип", max_length=30, choices=Kind.choices)
    params = models.JSONField("Параметры запроса", default=dict)
    payload = models.JSONField("Результат", default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Черновик ИИ"
        verbose_name_plural = "Черновики ИИ"
