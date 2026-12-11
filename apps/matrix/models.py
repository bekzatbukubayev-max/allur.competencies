from django.conf import settings
from django.db import models
from django.utils import timezone

MAX_LEVEL = 4
LEVEL_CHOICES = [
    (0, "0 — нет"),
    (1, "1 — начальный"),
    (2, "2 — развивающийся"),
    (3, "3 — устойчивый"),
    (4, "4 — лидерский"),
]
LEVEL_NAMES = dict(LEVEL_CHOICES)
REQUIRED_LEVEL_CHOICES = LEVEL_CHOICES[1:]

User = settings.AUTH_USER_MODEL


class Value(models.Model):
    """Корпоративная ценность (БЕРІК) с поведенческими индикаторами."""

    letter = models.CharField("Буква", max_length=4, blank=True)
    name = models.CharField("Название", max_length=120, help_text="Например: БІРЛІК")
    translation = models.CharField("Перевод", max_length=120, blank=True, help_text="Например: Единство")
    indicators = models.TextField("Индикаторы", blank=True, help_text="По одному на строку.")
    order = models.PositiveIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Ценность"
        verbose_name_plural = "Ценности"
        ordering = ["order", "name"]

    def __str__(self):
        return f"{self.name} — {self.translation}" if self.translation else self.name

    @property
    def indicator_list(self):
        return [line.strip() for line in self.indicators.splitlines() if line.strip()]


class Competency(models.Model):
    """Узел иерархии компетенций (структурная карта): блок/кластер или компетенция."""

    class Kind(models.TextChoices):
        CLUSTER = "cluster", "Блок компетенций"
        COMPETENCY = "competency", "Компетенция"

    parent = models.ForeignKey(
        "self", verbose_name="Родительский блок", null=True, blank=True,
        on_delete=models.CASCADE, related_name="children",
    )
    kind = models.CharField("Тип", max_length=20, choices=Kind.choices, default=Kind.COMPETENCY)
    name = models.CharField("Название", max_length=255)
    code = models.CharField("Код", max_length=50, blank=True)
    description = models.TextField("Описание", blank=True)
    why = models.TextField("Зачем Allur", blank=True, help_text="Как компетенция связана с целями компании.")
    indicators = models.TextField("Показатели", blank=True, help_text="Бизнес-метрики, на которые влияет компетенция.")
    decisions = models.TextField("Решения", blank=True, help_text="Какие HR-решения опираются на оценку.")
    value = models.ForeignKey(
        Value, verbose_name="Ценность", null=True, blank=True, on_delete=models.SET_NULL, related_name="competencies",
        help_text="Какую корпоративную ценность выражает компетенция.",
    )
    order = models.PositiveIntegerField("Порядок", default=0)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "Компетенция"
        verbose_name_plural = "Компетенции"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    @property
    def is_cluster(self):
        return self.kind == self.Kind.CLUSTER

    def ancestors(self):
        result, node, seen = [], self.parent, set()
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            result.append(node)
            node = node.parent
        return result

    @property
    def path(self):
        return " / ".join([a.name for a in reversed(self.ancestors())] + [self.name])

    def level_descriptions(self):
        return {lv.level: lv.description for lv in self.levels.all()}

    @property
    def group_name(self):
        """Название блока верхнего уровня (например, «Корпоративные компетенции»)."""
        chain = self.ancestors()
        return chain[-1].name if chain else ""


class CompetencyLevel(models.Model):
    """Поведенческий индикатор уровня компетенции."""

    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="levels")
    level = models.PositiveSmallIntegerField("Уровень", choices=REQUIRED_LEVEL_CHOICES)
    description = models.TextField("Описание уровня")
    evidence = models.TextField("Подтверждающий факт", blank=True, help_text="Чем подтверждается уровень на практике.")

    class Meta:
        verbose_name = "Описание уровня"
        verbose_name_plural = "Описания уровней"
        ordering = ["competency", "level"]
        constraints = [models.UniqueConstraint(fields=["competency", "level"], name="uniq_competency_level")]


class Requirement(models.Model):
    """Ячейка матрицы: требуемый уровень компетенции для должности (ролевой профиль)."""

    position = models.ForeignKey("core.Position", on_delete=models.CASCADE, related_name="requirements")
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="requirements")
    required_level = models.PositiveSmallIntegerField("Требуемый уровень", choices=REQUIRED_LEVEL_CHOICES)
    weight = models.PositiveSmallIntegerField("Вес", default=1)

    class Meta:
        verbose_name = "Требование матрицы"
        verbose_name_plural = "Матрица: требования должностей"
        constraints = [models.UniqueConstraint(fields=["position", "competency"], name="uniq_position_competency")]


class Source(models.TextChoices):
    SELF = "self", "Самооценка"
    MANAGER = "manager", "Подтверждено руководителем"
    PROMOTION = "promotion", "Повышение (OK)"
    TEST = "test", "По результатам теста"
    CALIBRATION = "calibration", "Калибровка HR"
    IMPORT = "import", "Импорт"


class EmployeeCompetency(models.Model):
    """Фактический (подтверждённый) уровень сотрудника + его самооценка."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="competency_levels")
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="employee_levels")
    level = models.PositiveSmallIntegerField("Подтверждённый уровень", choices=LEVEL_CHOICES, default=0)
    self_level = models.PositiveSmallIntegerField("Самооценка", choices=LEVEL_CHOICES, null=True, blank=True)
    source = models.CharField("Источник", max_length=20, choices=Source.choices, default=Source.MANAGER)
    confirmed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Подтвердил",
    )
    confirmed_at = models.DateTimeField("Дата подтверждения", null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Уровень сотрудника"
        verbose_name_plural = "Уровни сотрудников"
        constraints = [models.UniqueConstraint(fields=["user", "competency"], name="uniq_user_competency")]


class LevelChange(models.Model):
    """История изменения уровней (аудит)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="level_changes")
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="+")
    old_level = models.PositiveSmallIntegerField(null=True)
    new_level = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=20, choices=Source.choices)
    changed_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Изменение уровня"
        verbose_name_plural = "История уровней"


class PromotionRequest(models.Model):
    """Заявка на повышение уровня компетенции строго на +1. Решение OK / NOK принимает
    руководитель на уровень выше."""

    class Status(models.TextChoices):
        PENDING = "pending", "На рассмотрении"
        OK = "ok", "OK"
        NOK = "nok", "NOK"
        CANCELLED = "cancelled", "Отозвана"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="promotion_requests", verbose_name="Сотрудник")
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="+", verbose_name="Компетенция")
    from_level = models.PositiveSmallIntegerField("С уровня", choices=LEVEL_CHOICES)
    to_level = models.PositiveSmallIntegerField("На уровень", choices=LEVEL_CHOICES)
    justification = models.TextField("Обоснование")
    evidence_attempt = models.ForeignKey(
        "testing.Attempt", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Подтверждающий тест",
    )
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    approver = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="approvals", verbose_name="Согласующий",
    )
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.PENDING)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decision_comment = models.TextField("Комментарий решения", blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Заявка на повышение"
        verbose_name_plural = "Заявки на повышение (OK/NOK)"


class MaterialProgress(models.Model):
    """Отметка «обучающий материал по компетенции изучен»."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="materials")
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="+")
    studied_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Изученный материал"
        verbose_name_plural = "Изученные материалы"
        constraints = [models.UniqueConstraint(fields=["user", "competency"], name="uniq_material_user")]


class Milestone(models.Model):
    """Веха развития сотрудника = действие плана развития по модели 70/20/10."""

    class Activity(models.IntegerChoices):
        PRACTICE = 70, "70 — практика на рабочем месте"
        SOCIAL = 20, "20 — обучение через других"
        FORMAL = 10, "10 — формальное обучение"

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланирована"
        IN_PROGRESS = "in_progress", "В работе"
        DONE = "done", "Выполнена"
        CANCELLED = "cancelled", "Отменена"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="milestones", verbose_name="Сотрудник")
    title = models.CharField("Веха", max_length=255)
    description = models.TextField("Описание / критерий выполнения", blank=True)
    competency = models.ForeignKey(
        Competency, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Компетенция",
    )
    target_level = models.PositiveSmallIntegerField("Целевой уровень", choices=REQUIRED_LEVEL_CHOICES, null=True, blank=True)
    activity = models.PositiveSmallIntegerField("Тип действия (70/20/10)", choices=Activity.choices, default=Activity.PRACTICE)
    weeks = models.PositiveSmallIntegerField("Длительность, нед.", null=True, blank=True)
    evidence = models.CharField("Подтверждение", max_length=255, blank=True, help_text="Чем подтверждается выполнение.")
    due_date = models.DateField("Срок")
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.PLANNED)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["due_date"]
        verbose_name = "Веха"
        verbose_name_plural = "Вехи"

    def __str__(self):
        return self.title

    @property
    def is_overdue(self):
        return self.status in (self.Status.PLANNED, self.Status.IN_PROGRESS) and self.due_date < timezone.localdate()


class Escalation(models.Model):
    """Эскалация по направлению при просадке компетенций."""

    class Kind(models.TextChoices):
        COVERAGE = "coverage", "Низкое покрытие в подразделении"
        GAP = "gap", "Критичный разрыв у сотрудника"
        DROP = "drop", "Снижение уровня"

    class Severity(models.TextChoices):
        WARNING = "warning", "Предупреждение"
        CRITICAL = "critical", "Критично"

    class Status(models.TextChoices):
        OPEN = "open", "Открыта"
        IN_WORK = "in_work", "В работе"
        RESOLVED = "resolved", "Закрыта"

    kind = models.CharField("Тип", max_length=20, choices=Kind.choices)
    severity = models.CharField("Критичность", max_length=20, choices=Severity.choices, default=Severity.WARNING)
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.OPEN)
    department = models.ForeignKey(
        "core.Department", on_delete=models.CASCADE, related_name="escalations", verbose_name="Подразделение",
    )
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="+", verbose_name="Компетенция")
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="Сотрудник",
    )
    metric = models.FloatField("Показатель", default=0)
    threshold = models.FloatField("Порог", default=0)
    message = models.TextField("Описание")
    assigned_to = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="escalations", verbose_name="Ответственный",
    )
    level = models.PositiveSmallIntegerField("Уровень эскалации", default=0)
    created_at = models.DateTimeField(default=timezone.now)
    raised_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_comment = models.TextField("Комментарий", blank=True)

    class Meta:
        ordering = ["status", "severity", "-created_at"]  # critical < warning по алфавиту
        verbose_name = "Эскалация"
        verbose_name_plural = "Эскалации"
