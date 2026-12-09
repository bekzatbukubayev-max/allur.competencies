from django.contrib import admin

from .models import AIDraft


@admin.register(AIDraft)
class AIDraftAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "created_by", "applied_at")
    list_filter = ("kind",)
