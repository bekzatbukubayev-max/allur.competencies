from django.contrib import admin

from .models import Answer, Attempt, Choice, Question, Test


class QuestionInline(admin.StackedInline):
    model = Question
    extra = 0


@admin.register(Test)
class TestAdmin(admin.ModelAdmin):
    list_display = ("title", "competency", "level", "is_published", "author", "updated_at")
    list_filter = ("is_published",)
    inlines = [QuestionInline]


class ChoiceInline(admin.TabularInline):
    model = Choice
    extra = 0


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("text", "test", "kind", "points")
    inlines = [ChoiceInline]


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    list_display = ("started_at", "user", "test", "status", "percent", "passed")
    list_filter = ("status", "passed", "test")


admin.site.register(Answer)
