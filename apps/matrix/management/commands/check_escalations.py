"""Пересчёт эскалаций. Запускайте по расписанию (Планировщик заданий Windows / cron), например раз в час:

    python manage.py check_escalations
"""
from django.core.management.base import BaseCommand

from apps.matrix.models import Escalation
from apps.matrix.services import recalc_escalations


class Command(BaseCommand):
    help = "Пересчитать эскалации по просадкам компетенций и поднять просроченные на уровень выше"

    def handle(self, *args, **opts):
        recalc_escalations()
        active = Escalation.objects.exclude(status=Escalation.Status.RESOLVED).count()
        self.stdout.write(self.style.SUCCESS(f"Готово. Активных эскалаций: {active}"))
