import csv
import json
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.permissions import can_manage_user, role_required, subtree_ids, visible_users
from apps.matrix import services as matrix_services

from . import services
from .forms import TestForm
from .models import Attempt, Question, Test

author_required = role_required(lambda u: u.can_author_tests)


def _can_edit(user, test):
    return user.can_manage_catalog or test.author_id == user.pk


def _can_review(user, attempt):
    return (
        user.can_manage_catalog
        or attempt.test.author_id == user.pk
        or can_manage_user(user, attempt.user)
    )


def test_list(request):
    qs = Test.objects.select_related("competency", "author").annotate(
        q_count=Count("questions", distinct=True), a_count=Count("attempts", distinct=True)
    )
    if not request.user.can_manage_catalog:
        qs = qs.filter(Q(is_published=True) | Q(author=request.user))
    my = {
        a["test_id"]: a for a in Attempt.objects.filter(user=request.user)
        .values("test_id").annotate(best=Max("percent"), n=Count("id"))
    }
    passed = set(Attempt.objects.filter(user=request.user, passed=True).values_list("test_id", flat=True))
    tests = list(qs)
    for t in tests:
        t.my = my.get(t.id)
        t.my_passed = t.id in passed
        t.editable = _can_edit(request.user, t)
    return render(request, "testing/test_list.html", {"tests": tests})


@author_required
def test_builder(request, pk=None):
    test = get_object_or_404(Test, pk=pk) if pk else None
    if test and not _can_edit(request.user, test):
        raise PermissionDenied
    locked = bool(test and test.attempts.exists())
    initial = {}
    if not test:
        for key in ("competency", "level"):
            if request.GET.get(key):
                initial[key] = request.GET[key]
    form = TestForm(request.POST or None, instance=test, initial=initial)
    questions = services.questions_to_json(test) if test else []
    if request.method == "POST":
        if "delete" in request.POST and test:
            if locked:
                messages.error(request, "По тесту есть попытки — снимите публикацию вместо удаления.")
            else:
                test.delete()
                messages.success(request, "Тест удалён.")
                return redirect("test_list")
        elif form.is_valid():
            try:
                data = json.loads(request.POST.get("questions_json") or "[]")
            except json.JSONDecodeError:
                data = None
            try:
                if not locked:
                    clean = services.validate_questions(data)
                obj = form.save(commit=False)
                if not obj.pk:
                    obj.author = request.user
                obj.save()
                if not locked:
                    services.save_questions(obj, clean)
                messages.success(request, "Тест сохранён." + ("" if obj.is_published else " Он не опубликован — сотрудники его не видят."))
                return redirect("test_edit", pk=obj.pk)
            except services.BuilderError as e:
                messages.error(request, str(e))
                questions = data if isinstance(data, list) else questions
        else:
            try:
                questions = json.loads(request.POST.get("questions_json") or "[]")
            except json.JSONDecodeError:
                pass
    return render(request, "testing/test_builder.html", {
        "form": form, "test": test, "locked": locked,
        "questions_json": json.dumps(questions, ensure_ascii=False),
        "kinds": Question.Kind.choices,
    })


@require_POST
@author_required
def test_copy(request, pk):
    test = get_object_or_404(Test, pk=pk)
    new = services.copy_test(test, request.user)
    messages.success(request, "Создана копия теста (не опубликована).")
    return redirect("test_edit", pk=new.pk)


def test_take(request, pk):
    test = get_object_or_404(Test, pk=pk)
    try:
        attempt = services.start_attempt(test, request.user)
    except services.BuilderError as e:
        messages.error(request, str(e))
        return redirect("test_list")
    deadline = None
    if test.time_limit_minutes:
        deadline = attempt.started_at + timedelta(minutes=test.time_limit_minutes)
    return render(request, "testing/test_take.html", {
        "test": test, "attempt": attempt,
        "questions": test.questions.prefetch_related("choices"),
        "deadline_ts": int(deadline.timestamp() * 1000) if deadline else None,
    })


@require_POST
def attempt_submit(request, pk):
    attempt = get_object_or_404(Attempt, pk=pk, user=request.user)
    try:
        msg = services.submit_attempt(attempt, request.POST)
        messages.success(request, msg)
    except services.BuilderError as e:
        messages.error(request, str(e))
    return redirect("attempt_detail", pk=attempt.pk)


def attempt_detail(request, pk):
    attempt = get_object_or_404(Attempt.objects.select_related("test", "user", "reviewed_by"), pk=pk)
    reviewer = _can_review(request.user, attempt)
    if attempt.user_id != request.user.pk and not reviewer:
        raise PermissionDenied
    answers = {a.question_id: a for a in attempt.answers.prefetch_related("selected")}
    items = []
    for q in attempt.test.questions.prefetch_related("choices"):
        a = answers.get(q.id)
        items.append({
            "q": q, "a": a,
            "selected_ids": {c.id for c in a.selected.all()} if a else set(),
        })
    if request.method == "POST":
        if not reviewer or attempt.status != Attempt.Status.NEEDS_REVIEW:
            raise PermissionDenied
        for it in items:
            if it["q"].kind == Question.Kind.TEXT and it["a"]:
                try:
                    pts = float(request.POST.get(f"pts_{it['q'].id}", "0").replace(",", "."))
                except ValueError:
                    pts = 0
                it["a"].points_awarded = max(0, min(pts, it["q"].points))
                it["a"].save()
        msg = services.finalize(attempt, reviewer=request.user)
        messages.success(request, "Проверка завершена. " + msg)
        return redirect("attempt_detail", pk=attempt.pk)
    return render(request, "testing/attempt_detail.html", {
        "attempt": attempt, "items": items, "reviewer": reviewer,
        # Ключи видят только проверяющие: иначе повторная попытка теряет смысл
        "show_keys": reviewer and attempt.user_id != request.user.pk,
    })


def _registry_qs(request):
    qs = Attempt.objects.select_related("test", "user", "user__department", "test__competency")
    if not request.user.can_manage_catalog:
        qs = qs.filter(Q(user__in=visible_users(request.user)) | Q(test__author=request.user))
    f = request.GET
    if f.get("test"):
        qs = qs.filter(test_id=f["test"])
    if f.get("status"):
        qs = qs.filter(status=f["status"])
    if f.get("result") == "passed":
        qs = qs.filter(passed=True, status=Attempt.Status.FINISHED)
    elif f.get("result") == "failed":
        qs = qs.filter(passed=False, status=Attempt.Status.FINISHED)
    if f.get("department"):
        qs = qs.filter(user__department_id__in=subtree_ids([int(f["department"])]))
    if f.get("q"):
        qs = qs.filter(Q(user__last_name__icontains=f["q"]) | Q(user__first_name__icontains=f["q"]))
    if f.get("date_from"):
        qs = qs.filter(started_at__date__gte=f["date_from"])
    if f.get("date_to"):
        qs = qs.filter(started_at__date__lte=f["date_to"])
    return qs.distinct()


def registry(request):
    qs = _registry_qs(request)
    return render(request, "testing/registry.html", {
        "items": qs[:1000],
        "tests": Test.objects.order_by("title"),
        "departments": matrix_services.department_tree(),
        "statuses": Attempt.Status.choices,
        "f": request.GET,
    })


def registry_export(request):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="test_registry.csv"'
    resp.write("﻿")  # BOM, чтобы Excel открыл кириллицу
    w = csv.writer(resp, delimiter=";")
    w.writerow(["Дата", "Сотрудник", "Подразделение", "Тест", "Компетенция", "Уровень", "Статус", "Баллы", "Максимум", "%", "Сдан"])
    for a in _registry_qs(request):
        w.writerow([
            timezone.localtime(a.started_at).strftime("%d.%m.%Y %H:%M"), a.user.full_name,
            a.user.department.name if a.user.department else "", a.test.title,
            a.test.competency.name if a.test.competency else "", a.test.level or "",
            a.get_status_display(), a.score, a.max_score, a.percent, "да" if a.passed else "нет",
        ])
    return resp
