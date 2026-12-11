from django.contrib import admin

from .models import (
    Competency,
    CompetencyLevel,
    EmployeeCompetency,
    Escalation,
    LevelChange,
    Milestone,
    PromotionRequest,
    Requirement,
    Value,
)


class LevelInline(admin.TabularInline):
    model = CompetencyLevel
    extra = 0


@admin.register(Value)
class ValueAdmin(admin.ModelAdmin):
    list_display = ("letter", "name", "translation", "order")


@admin.register(Competency)
class CompetencyAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "kind", "parent", "value", "order", "is_active")
    list_filter = ("kind", "is_active", "value")
    search_fields = ("name", "code")
    inlines = [LevelInline]


@admin.register(Requirement)
class RequirementAdmin(admin.ModelAdmin):
    list_display = ("position", "competency", "required_level", "weight")
    list_filter = ("position",)


@admin.register(EmployeeCompetency)
class EmployeeCompetencyAdmin(admin.ModelAdmin):
    list_display = ("user", "competency", "level", "self_level", "source", "confirmed_by", "confirmed_at")
    list_filter = ("source",)


@admin.register(LevelChange)
class LevelChangeAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "competency", "old_level", "new_level", "source", "changed_by")


@admin.register(PromotionRequest)
class PromotionRequestAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "competency", "from_level", "to_level", "approver", "status")
    list_filter = ("status",)


@admin.register(Milestone)
class MilestoneAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "due_date", "status")
    list_filter = ("status",)


@admin.register(Escalation)
class EscalationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "severity", "status", "department", "competency", "user", "assigned_to", "level")
    list_filter = ("kind", "severity", "status")
