from django.contrib.auth.models import AbstractUser
from django.db import models


class Role(models.TextChoices):
    ADMIN = "admin", "Администратор"
    HR = "hr", "HR / методолог"
    TOP = "top", "Топ-менеджмент"
    HEAD = "head", "Руководитель"
    EMPLOYEE = "employee", "Сотрудник"


class Department(models.Model):
    class Kind(models.TextChoices):
        COMPANY = "company", "Компания / дирекция"
        DIRECTION = "direction", "Направление"
        DEPARTMENT = "department", "Отдел"
        GROUP = "group", "Группа"

    name = models.CharField("Название", max_length=200)
    kind = models.CharField("Тип", max_length=20, choices=Kind.choices, default=Kind.DEPARTMENT)
    parent = models.ForeignKey(
        "self", verbose_name="Вышестоящее подразделение", null=True, blank=True,
        on_delete=models.PROTECT, related_name="children",
    )
    head = models.ForeignKey(
        "core.User", verbose_name="Руководитель", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="headed_departments",
    )
    order = models.PositiveIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Подразделение"
        verbose_name_plural = "Подразделения"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def ancestors(self):
        """От ближайшего родителя к корню."""
        result, node, seen = [], self.parent, set()
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            result.append(node)
            node = node.parent
        return result

    @property
    def path(self):
        return " / ".join([a.name for a in reversed(self.ancestors())] + [self.name])

    def direction(self):
        chain = [self] + self.ancestors()
        return chain[-1]


class Position(models.Model):
    """Должность = ролевой профиль. Требования к компетенциям задаются в матрице."""

    name = models.CharField("Должность", max_length=200)
    department = models.ForeignKey(
        Department, verbose_name="Подразделение", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="positions",
    )
    grade = models.CharField("Грейд", max_length=120, blank=True, help_text="Например: G3 (Опытный исполнитель / специалист)")
    description = models.TextField("Описание", blank=True)
    next_positions = models.ManyToManyField(
        "self", verbose_name="Следующие роли", blank=True, symmetrical=False, related_name="previous_positions",
        help_text="Карьерный трек: на какие должности можно вырасти.",
    )

    class Meta:
        verbose_name = "Должность"
        verbose_name_plural = "Должности"
        ordering = ["name"]

    def __str__(self):
        return self.name


class User(AbstractUser):
    middle_name = models.CharField("Отчество", max_length=150, blank=True)
    role = models.CharField("Роль", max_length=20, choices=Role.choices, default=Role.EMPLOYEE)
    department = models.ForeignKey(
        Department, verbose_name="Подразделение", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="employees",
    )
    position = models.ForeignKey(
        Position, verbose_name="Должность", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="employees",
    )
    manager = models.ForeignKey(
        "self", verbose_name="Непосредственный руководитель", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="subordinates",
    )
    hired_at = models.DateField("Дата приёма", null=True, blank=True)

    class Meta:
        verbose_name = "Пользователь"
        verbose_name_plural = "Пользователи"
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        name = " ".join(p for p in [self.last_name, self.first_name, self.middle_name] if p)
        return name or self.username

    @property
    def short_name(self):
        if self.last_name and self.first_name:
            return f"{self.last_name} {self.first_name[0]}." + (f"{self.middle_name[0]}." if self.middle_name else "")
        return self.full_name

    # --- Ролевая модель ---
    @property
    def is_admin_role(self):
        return self.is_superuser or self.role == Role.ADMIN

    @property
    def can_manage_catalog(self):
        """Справочники: структура, компетенции, матрица, пользователи."""
        return self.is_admin_role or self.role == Role.HR

    @property
    def can_view_all(self):
        return self.is_admin_role or self.role in (Role.HR, Role.TOP)

    @property
    def is_head(self):
        return self.role == Role.HEAD or self.headed_departments.exists() or self.subordinates.exists()

    @property
    def can_author_tests(self):
        return self.can_manage_catalog or self.role == Role.HEAD

    @property
    def can_use_assistant(self):
        return self.can_manage_catalog or self.role == Role.HEAD

    @property
    def can_view_heatmap(self):
        return self.can_view_all or self.role == Role.HEAD
