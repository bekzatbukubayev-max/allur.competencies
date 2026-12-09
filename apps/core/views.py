from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.matrix import services
from apps.matrix.models import LEVEL_CHOICES, Escalation, LevelChange, Milestone, PromotionRequest
from apps.testing.models import Attempt, Test

from .forms import DepartmentForm, PositionForm, UserForm
from .models import Department, Position, User
from .permissions import (
    can_manage_user,
    can_view_user,
    catalog_required,
    direct_superior,
    managed_department_ids,
    visible_users,
)


def dashboard(request):
    user = request.user
    rows, my_compliance = services.user_profile(user)
    my_rating = services.ratings([user])[0]
    ctx = {
        "my_compliance": my_compliance,
        "my_rating": my_rating,
        "my_gaps": [r for r in rows if r["status"] in ("warn", "bad")][:8],
        "my_milestones": Milestone.objects.filter(user=user).exclude(
            status__in=[Milestone.Status.DONE, Milestone.Status.CANCELLED]
        ).select_related("competency")[:6],
        "my_requests": PromotionRequest.objects.filter(user=user).select_related("competency", "approver")[:5],
        "available_tests": Test.objects.filter(is_published=True).exclude(
            id__in=Attempt.objects.filter(user=user, passed=True).values("test_id")
        ).select_related("competency")[:5],
        "approvals": PromotionRequest.objects.filter(approver=user, status=PromotionRequest.Status.PENDING)
        .select_related("user", "competency")[:8],
        "escalations": Escalation.objects.filter(
            assigned_to=user, status__in=[Escalation.Status.OPEN, Escalation.Status.IN_WORK]
        ).select_related("department", "competency", "user")[:8],
    }
    if user.can_view_all or user.is_head:
        team = [u for u in visible_users(user) if u.pk != user.pk]
        team_rows = services.ratings(team)
        vals = [r["matrix"] for r in team_rows if r["matrix"] is not None]
        ctx["team_size"] = len(team)
        ctx["team_compliance"] = round(sum(vals) / len(vals), 1) if vals else None
        esc_qs = Escalation.objects.exclude(status=Escalation.Status.RESOLVED)
        if not user.can_view_all:
            esc_qs = esc_qs.filter(Q(assigned_to=user) | Q(department_id__in=managed_department_ids(user)))
        ctx["esc_critical"] = esc_qs.filter(severity=Escalation.Severity.CRITICAL).count()
        ctx["esc_total"] = esc_qs.count()
        ctx["team_top"] = [r for r in team_rows if r["total"] is not None][:5]
    return render(request, "core/dashboard.html", ctx)


# --------------------------------------------------------------------------- сотрудники
def people_list(request):
    qs = visible_users(request.user)
    q = request.GET.get("q", "").strip()
    dept = request.GET.get("department")
    if q:
        qs = qs.filter(
            Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(username__icontains=q) | Q(position__name__icontains=q)
        )
    if dept:
        from .permissions import subtree_ids

        qs = qs.filter(department_id__in=subtree_ids([int(dept)]))
    return render(request, "core/people_list.html", {
        "people": qs.order_by("last_name", "first_name"),
        "departments": services.department_tree(),
        "q": q, "dept": dept,
    })


def person_detail(request, pk):
    person = get_object_or_404(User.objects.select_related("department", "position", "manager"), pk=pk)
    if not can_view_user(request.user, person):
        raise PermissionDenied
    rows, comp = services.user_profile(person)
    manage = can_manage_user(request.user, person)
    for r in rows:
        r["allowed_levels"] = services.manual_confirm_allowed_levels(request.user, person, r["level"]) if manage else []
    tab = request.GET.get("tab", "assessment")
    if tab not in ("assessment", "plan", "readiness"):
        tab = "assessment"
    next_positions = list(person.position.next_positions.all()) if person.position_id else []
    return render(request, "core/person_detail.html", {
        "person": person,
        "tab": tab,
        "rows": rows,
        "stats": services.profile_stats(person, rows),
        "plan": services.development_plan(person, rows) if tab == "plan" else None,
        "readiness": services.role_readiness(person, next_positions) if tab == "readiness" else None,
        "next_positions": next_positions,
        "compliance": comp,
        "rating": services.ratings([person])[0],
        "can_manage": manage,
        "is_self": request.user.pk == person.pk,
        "superior": direct_superior(person),
        "level_choices": LEVEL_CHOICES,
        "milestones": person.milestones.select_related("competency"),
        "history": LevelChange.objects.filter(user=person).select_related("competency", "changed_by")[:30],
        "attempts": Attempt.objects.filter(user=person).select_related("test")[:20],
        "requests": PromotionRequest.objects.filter(user=person).select_related("competency", "approver", "decided_by")[:20],
        "today": timezone.localdate(),
    })


@catalog_required
def person_form(request, pk=None):
    instance = get_object_or_404(User, pk=pk) if pk else None
    form = UserForm(request.POST or None, instance=instance, actor=request.user)
    if request.method == "POST" and form.is_valid():
        person = form.save()
        messages.success(request, "Сохранено.")
        return redirect("person_detail", pk=person.pk)
    return render(request, "form.html", {
        "form": form,
        "title": "Редактирование сотрудника" if instance else "Новый сотрудник",
        "back": request.META.get("HTTP_REFERER", "/people/"),
    })


# --------------------------------------------------------------------------- структура
def structure(request):
    tree = services.department_tree(Department.objects.annotate(headcount=Count("employees", filter=Q(employees__is_active=True))))
    positions = Position.objects.select_related("department").annotate(
        req_count=Count("requirements", distinct=True), emp_count=Count("employees", distinct=True)
    )
    return render(request, "core/structure.html", {"tree": tree, "positions": positions})


@catalog_required
def department_form(request, pk=None):
    instance = get_object_or_404(Department, pk=pk) if pk else None
    form = DepartmentForm(request.POST or None, instance=instance, initial={"parent": request.GET.get("parent")})
    if request.method == "POST":
        if "delete" in request.POST and instance:
            if instance.children.exists() or instance.employees.exists():
                messages.error(request, "Нельзя удалить подразделение, в котором есть дочерние подразделения или сотрудники.")
            else:
                instance.delete()
                messages.success(request, "Подразделение удалено.")
                return redirect("structure")
        elif form.is_valid():
            form.save()
            messages.success(request, "Сохранено.")
            return redirect("structure")
    return render(request, "form.html", {
        "form": form, "title": "Подразделение", "back": "/structure/", "can_delete": bool(instance),
    })


@catalog_required
def position_form(request, pk=None):
    instance = get_object_or_404(Position, pk=pk) if pk else None
    form = PositionForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        pos = form.save()
        messages.success(request, "Сохранено. Задайте требования к компетенциям в профиле должности.")
        return redirect("position_matrix", pk=pos.pk)
    return render(request, "form.html", {"form": form, "title": "Должность (ролевой профиль)", "back": "/structure/"})
