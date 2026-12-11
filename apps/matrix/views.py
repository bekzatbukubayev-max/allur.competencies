from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Department, Position, User
from apps.core.permissions import (
    can_manage_user,
    can_view_user,
    catalog_required,
    manageable_user_ids,
    managed_department_ids,
    role_required,
    subtree_ids,
    visible_departments,
    visible_users,
)

from . import services
from .forms import CompetencyForm, MilestoneForm, PromotionForm
from .models import (
    REQUIRED_LEVEL_CHOICES,
    Competency,
    CompetencyLevel,
    EmployeeCompetency,
    Escalation,
    MaterialProgress,
    Milestone,
    PromotionRequest,
    Requirement,
    Source,
    Value,
)


def _back(request, default="/"):
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(default)


# --------------------------------------------------------------------------- структурная карта
def competency_map(request):
    tree = services.competency_tree(include_inactive=request.user.can_manage_catalog)
    req_counts = dict(Requirement.objects.values_list("competency_id").annotate(n=Count("id")))
    levels = {}
    for lv in CompetencyLevel.objects.all():
        levels.setdefault(lv.competency_id, []).append(lv)
    nodes = [{"c": c, "depth": d, "req_count": req_counts.get(c.id, 0), "levels": levels.get(c.id, [])} for c, d in tree]
    values = Value.objects.prefetch_related(
        Prefetch("competencies", queryset=Competency.objects.filter(is_active=True).order_by("code", "order"))
    )
    return render(request, "matrix/competency_map.html", {"nodes": nodes, "values": values})


@catalog_required
def competency_form(request, pk=None):
    instance = get_object_or_404(Competency, pk=pk) if pk else None
    initial = {}
    if not instance and request.GET.get("parent"):
        initial = {"parent": request.GET["parent"], "kind": request.GET.get("kind", Competency.Kind.COMPETENCY)}
    form = CompetencyForm(request.POST or None, instance=instance, initial=initial)
    if request.method == "POST":
        if "delete" in request.POST and instance:
            if instance.requirements.exists() or instance.employee_levels.filter(level__gt=0).exists():
                messages.error(request, "Компетенция используется в матрице или оценках — вместо удаления снимите флаг «Активна».")
            else:
                instance.delete()
                messages.success(request, "Удалено.")
                return redirect("competency_map")
        elif form.is_valid():
            with transaction.atomic():
                comp = form.save()
                for level, _ in REQUIRED_LEVEL_CHOICES:
                    text = form.cleaned_data.get(f"level_{level}", "").strip()
                    evidence = form.cleaned_data.get(f"evidence_{level}", "").strip()
                    if text:
                        CompetencyLevel.objects.update_or_create(
                            competency=comp, level=level, defaults={"description": text, "evidence": evidence},
                        )
                    else:
                        CompetencyLevel.objects.filter(competency=comp, level=level).delete()
            messages.success(request, "Сохранено.")
            return redirect("competency_map")
    return render(request, "matrix/competency_form.html", {"form": form, "instance": instance})


def competency_material(request, pk):
    """Обучающий материал по компетенции: смысл, уровни, факты и самопроверка."""
    comp = get_object_or_404(Competency.objects.select_related("parent", "value"), pk=pk, kind=Competency.Kind.COMPETENCY)
    person = request.user
    if request.GET.get("user"):
        other = get_object_or_404(User, pk=request.GET["user"])
        if can_view_user(request.user, other):
            person = other
    is_self = person.pk == request.user.pk
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "selfcheck":
            checked = {int(x) for x in request.POST.getlist("levels") if x.isdigit()}
            level = 0
            while level + 1 in checked:
                level += 1
            services.self_assess(request.user, comp, level)
            MaterialProgress.objects.get_or_create(user=request.user, competency=comp)
            messages.success(request, f"Самопроверка сохранена: уровень {level}. Руководитель увидит её рядом с подтверждённым уровнем.")
        elif action == "studied":
            MaterialProgress.objects.get_or_create(user=request.user, competency=comp)
            messages.success(request, "Материал отмечен как изученный.")
        return redirect(request.get_full_path())
    req = None
    if person.position_id:
        req = Requirement.objects.filter(position_id=person.position_id, competency=comp).first()
    ec = EmployeeCompetency.objects.filter(user=person, competency=comp).first()
    levels = list(comp.levels.all())
    self_level = ec.self_level if ec and ec.self_level is not None else None
    for lv in levels:
        lv.is_required = bool(req and req.required_level == lv.level)
        lv.checked = self_level is not None and lv.level <= self_level
    back = request.GET.get("next") or (f"/people/{person.pk}/" if person.pk else "/")
    return render(request, "matrix/competency_material.html", {
        "c": comp, "person": person, "is_self": is_self, "req": req, "ec": ec, "levels": levels,
        "studied": MaterialProgress.objects.filter(user=request.user, competency=comp).exists(),
        "back": back if back.startswith("/") and not back.startswith("//") else "/",
    })


# --------------------------------------------------------------------------- матрица
def matrix(request):
    view = request.GET.get("view", "team")
    if view == "positions":
        positions = list(Position.objects.select_related("department").order_by("department__name", "name"))
        reqs = services.requirements_by_position([p.id for p in positions])
        needed = set().union(*[set(r) for r in reqs.values()]) if reqs else set()
        columns = [c for c, _ in services.competency_tree() if c.id in needed]
        rows = [{"position": p, "cells": [reqs.get(p.id, {}).get(c.id, (None, None))[0] for c in columns]} for p in positions]
        return render(request, "matrix/matrix_positions.html", {"columns": columns, "rows": rows, "view": view})

    users = visible_users(request.user)
    dept = request.GET.get("department")
    if dept:
        users = users.filter(department_id__in=subtree_ids([int(dept)]))
    users = users.select_related("position", "department").order_by("department__name", "last_name")
    columns, rows = services.team_matrix(users)
    return render(request, "matrix/matrix_team.html", {
        "columns": columns, "rows": rows, "view": view, "dept": dept,
        "overview": services.team_overview(users),
        "departments": services.department_tree(visible_departments(request.user)),
    })


def position_matrix(request, pk):
    position = get_object_or_404(Position.objects.select_related("department"), pk=pk)
    editable = request.user.can_manage_catalog
    existing = {r.competency_id: r for r in position.requirements.all()}
    tree = services.competency_tree()
    if request.method == "POST":
        if not editable:
            raise PermissionDenied
        with transaction.atomic():
            for c, _ in tree:
                if c.is_cluster:
                    continue
                raw = request.POST.get(f"req_{c.id}", "")
                weight = int(request.POST.get(f"w_{c.id}") or 1)
                if raw:
                    Requirement.objects.update_or_create(
                        position=position, competency=c,
                        defaults={"required_level": int(raw), "weight": max(1, min(weight, 10))},
                    )
                elif c.id in existing:
                    existing[c.id].delete()
        services.recalc_escalations()
        messages.success(request, "Профиль должности сохранён.")
        return redirect("position_matrix", pk=pk)
    rows = [{"c": c, "depth": d, "req": existing.get(c.id)} for c, d in tree]
    return render(request, "matrix/position_matrix.html", {
        "position": position, "rows": rows, "editable": editable, "level_choices": REQUIRED_LEVEL_CHOICES,
        "employees": position.employees.filter(is_active=True),
    })


# --------------------------------------------------------------------------- уровни сотрудника
@require_POST
def set_level(request, user_pk, comp_pk):
    """Ручное подтверждение уровня руководителем."""
    person = get_object_or_404(User, pk=user_pk)
    comp = get_object_or_404(Competency, pk=comp_pk)
    if not can_manage_user(request.user, person):
        raise PermissionDenied
    level = int(request.POST["level"])
    current = services.current_level(person, comp)
    if level not in services.manual_confirm_allowed_levels(request.user, person, current):
        messages.error(request, "Повышать уровень можно только на одну ступень. Для большего — калибровка HR.")
        return redirect("person_detail", pk=person.pk)
    source = Source.CALIBRATION if request.user.can_manage_catalog and level > current + 1 else Source.MANAGER
    try:
        services.set_level(person, comp, level, source, request.user, request.POST.get("comment", ""))
        messages.success(request, f"Уровень «{comp.name}» подтверждён: {level}.")
    except services.DomainError as e:
        messages.error(request, str(e))
    return redirect("person_detail", pk=person.pk)


@require_POST
def self_assess(request, comp_pk):
    comp = get_object_or_404(Competency, pk=comp_pk)
    try:
        services.self_assess(request.user, comp, int(request.POST["level"]))
        messages.success(request, "Самооценка сохранена. Руководитель увидит её и сможет подтвердить.")
    except services.DomainError as e:
        messages.error(request, str(e))
    return redirect("person_detail", pk=request.user.pk)


# --------------------------------------------------------------------------- OK / NOK
def promotions(request):
    tab = request.GET.get("tab", "inbox")
    base = PromotionRequest.objects.select_related("user", "competency", "approver", "decided_by")
    if tab == "mine":
        qs = base.filter(Q(user=request.user) | Q(created_by=request.user))
    elif tab == "all":
        qs = base.filter(user__in=visible_users(request.user))
    else:
        qs = base.filter(approver=request.user)
        if request.user.is_admin_role:
            qs = base.filter(Q(approver=request.user) | Q(status=PromotionRequest.Status.PENDING))
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    items = list(qs[:300])
    for r in items:
        r.can_decide = services.can_decide(request.user, r)
    return render(request, "matrix/promotions.html", {
        "items": items, "tab": tab, "status": status, "statuses": PromotionRequest.Status.choices,
    })


def promotion_new(request, user_pk, comp_pk):
    person = get_object_or_404(User, pk=user_pk)
    comp = get_object_or_404(Competency, pk=comp_pk)
    if not (person.pk == request.user.pk or can_manage_user(request.user, person)):
        raise PermissionDenied
    level = services.current_level(person, comp)
    from apps.core.permissions import direct_superior

    form = PromotionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            req = services.create_promotion(person, comp, request.user, form.cleaned_data["justification"])
            messages.success(request, f"Заявка отправлена на согласование: {req.approver.full_name}.")
            return redirect("person_detail", pk=person.pk)
        except services.DomainError as e:
            messages.error(request, str(e))
    return render(request, "matrix/promotion_new.html", {
        "form": form, "person": person, "competency": comp, "level": level, "to_level": level + 1,
        "approver": direct_superior(person), "descriptions": comp.level_descriptions(),
    })


@require_POST
def promotion_decide(request, pk):
    req = get_object_or_404(PromotionRequest, pk=pk)
    decision = request.POST.get("decision")
    try:
        if decision == "cancel":
            if req.status != PromotionRequest.Status.PENDING or request.user.pk not in (req.user_id, req.created_by_id):
                raise PermissionDenied
            req.status = PromotionRequest.Status.CANCELLED
            req.decided_at = timezone.now()
            req.decided_by = request.user
            req.save()
            messages.info(request, "Заявка отозвана.")
        else:
            services.decide_promotion(req, request.user, decision == "ok", request.POST.get("comment", ""))
            messages.success(request, f"Решение: {req.get_status_display()}.")
    except services.DomainError as e:
        messages.error(request, str(e))
    return _back(request, "/promotions/")


# --------------------------------------------------------------------------- вехи
def milestones(request):
    users = visible_users(request.user)
    qs = Milestone.objects.filter(user__in=users).select_related("user", "competency")
    status = request.GET.get("status")
    if status == "overdue":
        qs = qs.filter(status__in=[Milestone.Status.PLANNED, Milestone.Status.IN_PROGRESS], due_date__lt=timezone.localdate())
    elif status:
        qs = qs.filter(status=status)
    who = request.GET.get("user")
    if who:
        qs = qs.filter(user_id=who)
    manageable = manageable_user_ids(request.user)
    items = list(qs.order_by("due_date")[:500])
    for m in items:
        m.can_manage = m.user_id in manageable
    return render(request, "matrix/milestones.html", {
        "items": items, "status": status, "statuses": Milestone.Status.choices,
        "can_create": bool(manageable),
    })


def milestone_form(request, pk=None):
    instance = get_object_or_404(Milestone, pk=pk) if pk else None
    managed = manageable_user_ids(request.user)
    allowed = User.objects.filter(pk__in=managed)
    if instance and not can_manage_user(request.user, instance.user):
        raise PermissionDenied
    if not instance and not managed:
        raise PermissionDenied
    initial = {}
    for key in ("user", "competency", "target_level", "activity"):
        if request.GET.get(key):
            initial[key] = request.GET[key]
    form = MilestoneForm(request.POST or None, instance=instance, users=allowed, initial=initial)
    if request.method == "POST":
        if "delete" in request.POST and instance:
            instance.delete()
            messages.success(request, "Веха удалена.")
            return redirect("milestones")
        if form.is_valid():
            ms = form.save(commit=False)
            if not ms.pk:
                ms.created_by = request.user
            if ms.status == Milestone.Status.DONE and not ms.completed_at:
                ms.completed_at = timezone.now()
            ms.save()
            messages.success(request, "Веха сохранена.")
            return redirect("person_detail", pk=ms.user_id)
    return render(request, "form.html", {
        "form": form, "title": "Веха развития", "back": "/milestones/", "can_delete": bool(instance),
    })


@require_POST
def milestone_status(request, pk):
    ms = get_object_or_404(Milestone, pk=pk)
    if not (ms.user_id == request.user.pk or can_manage_user(request.user, ms.user)):
        raise PermissionDenied
    new = request.POST.get("status")
    # Сотрудник сам может только взять в работу; выполнение фиксирует руководитель
    if ms.user_id == request.user.pk and not can_manage_user(request.user, ms.user) and new != Milestone.Status.IN_PROGRESS:
        messages.error(request, "Отметить веху выполненной может руководитель.")
        return _back(request, "/milestones/")
    if new in Milestone.Status.values:
        ms.status = new
        ms.completed_at = timezone.now() if new == Milestone.Status.DONE else None
        ms.save()
        messages.success(request, f"Статус вехи: {ms.get_status_display()}.")
    return _back(request, "/milestones/")


# --------------------------------------------------------------------------- эскалации
def _visible_escalations(user):
    qs = Escalation.objects.select_related("department", "competency", "user", "assigned_to")
    if user.can_view_all:
        return qs
    return qs.filter(Q(assigned_to=user) | Q(department_id__in=managed_department_ids(user)))


def escalations(request):
    qs = _visible_escalations(request.user)
    status = request.GET.get("status", "active")
    if status == "active":
        qs = qs.exclude(status=Escalation.Status.RESOLVED)
    elif status:
        qs = qs.filter(status=status)
    kind = request.GET.get("kind")
    if kind:
        qs = qs.filter(kind=kind)
    if request.GET.get("mine"):
        qs = qs.filter(assigned_to=request.user)
    return render(request, "matrix/escalations.html", {
        "items": qs[:500], "status": status, "kind": kind, "kinds": Escalation.Kind.choices,
        "statuses": Escalation.Status.choices,
    })


@require_POST
def escalation_action(request, pk):
    esc = get_object_or_404(_visible_escalations(request.user), pk=pk)
    action = request.POST.get("action")
    comment = request.POST.get("comment", "").strip()
    stamp = f"[{timezone.localtime():%d.%m.%Y %H:%M} {request.user.short_name}]"
    if action == "take":
        esc.status = Escalation.Status.IN_WORK
    elif action == "resolve":
        if not comment:
            messages.error(request, "Опишите принятые меры.")
            return _back(request, "/escalations/")
        esc.status = Escalation.Status.RESOLVED
        esc.resolved_at = timezone.now()
    elif action == "raise":
        if not services.raise_escalation(esc):
            messages.error(request, "Выше по структуре нет руководителя.")
            return _back(request, "/escalations/")
    if comment:
        esc.resolution_comment = (esc.resolution_comment + f"\n{stamp} {comment}").strip()
    esc.save()
    messages.success(request, "Эскалация обновлена.")
    return _back(request, "/escalations/")


@require_POST
@role_required(lambda u: u.can_view_all or u.is_head)
def escalations_recalc(request):
    services.recalc_escalations()
    messages.success(request, "Эскалации пересчитаны.")
    return redirect("escalations")


# --------------------------------------------------------------------------- тепловая карта и рейтинги
@role_required(lambda u: u.can_view_heatmap)
def heatmap(request):
    detail = request.GET.get("detail") == "1"
    tree = services.competency_tree()
    if detail:
        columns = [c for c, _ in tree if not c.is_cluster]
    else:
        columns = [c for c, d in tree if d == 0]
    if request.user.can_view_all:
        depts = services.department_tree()
    else:
        depts = services.department_tree(Department.objects.filter(id__in=managed_department_ids(request.user)))
    max_depth = int(request.GET.get("depth", 1))
    depts = [(d, depth) for d, depth in depts if depth <= max_depth]
    rows = services.heatmap(depts, columns)
    from django.conf import settings

    return render(request, "matrix/heatmap.html", {
        "rows": rows, "columns": columns, "detail": detail, "depth": max_depth,
        "threshold": settings.ESCALATION_COVERAGE_THRESHOLD,
    })


def ratings(request):
    users = visible_users(request.user)
    dept = request.GET.get("department")
    if dept:
        users = users.filter(department_id__in=subtree_ids([int(dept)]))
    rows = services.ratings(users)
    by_dept = {}
    for r in rows:
        d = r["user"].department
        if d and r["total"] is not None:
            by_dept.setdefault(d, []).append(r["total"])
    dept_rows = sorted(
        [{"department": d, "avg": round(sum(v) / len(v), 1), "n": len(v)} for d, v in by_dept.items()],
        key=lambda x: -x["avg"],
    )
    from django.conf import settings

    return render(request, "matrix/ratings.html", {
        "rows": rows, "dept_rows": dept_rows, "weights": settings.RATING_WEIGHTS, "dept": dept,
        "departments": services.department_tree(visible_departments(request.user)),
    })
