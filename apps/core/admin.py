from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Department, Position, User


@admin.register(User)
class AppUserAdmin(UserAdmin):
    list_display = ("username", "last_name", "first_name", "role", "department", "position", "is_active")
    list_filter = ("role", "is_active", "department")
    fieldsets = UserAdmin.fieldsets + (
        ("Компетенции", {"fields": ("middle_name", "role", "department", "position", "manager", "hired_at")}),
    )


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "parent", "head", "order")
    list_filter = ("kind",)


@admin.register(Position)
class PositionAdmin(admin.ModelAdmin):
    list_display = ("name", "department")
