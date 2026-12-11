from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Position, User
from apps.core.permissions import can_manage_user, manageable_user_ids, role_required
from apps.matrix import services as matrix_services
from apps.matrix.models import Competency, CompetencyLevel, Milestone, Requirement
from apps.testing import services as test_services
from apps.testing.models import Test

from . import services
from .models import AIDraft

assistant_required = role_required(lambda u: u.can_use_assistant)


def _drafts_for(user):
    qs = AIDraft.objects.select_related("created_by")
    return qs if user.can_manage_catalog else qs.filter(created_by=user)


@assistant_required
def index(request):
    return render(request, "assistant/index.html", {
        "positions": Position.objects.select_related("department").order_by("name"),
        "selected_position": request.GET.get("position", ""),
        "competencies": Competency.objects.filter(kind=Competency.Kind.COMPETENCY, is_active=True),
        "people": User.objects.filter(pk__in=manageable_user_ids(request.user)).select_related("position"),
        "drafts": _drafts_for(request.user)[:15],
        "ai_label": services.provider_label(),
    })


def _run(request, kind, params, fn):
    try:
        payload = fn()
    except services.AssistantError as e:
        messages.error(request, str(e))
        return redirect(request.META.get("HTTP_REFERER") or "assistant")
    draft = AIDraft.objects.create(kind=kind, params=params, payload=payload, created_by=request.user)
    return redirect("assistant_draft", pk=draft.pk)


@require_POST
@assistant_required
def gen_competency_model(request):
    if not request.user.can_manage_catalog:
        raise PermissionDenied
    position_id = request.POST.get("position") or ""
    position_name = request.POST.get("position_name", "").strip()
    dept = request.POST.get("department_name", "").strip()
    if position_id:
        pos = get_object_or_404(Position.objects.select_related("department"), pk=position_id)
        position_name = pos.name
        if not dept and pos.department:
            dept = pos.department.path
    if not position_name:
        messages.error(request, "Укажите должность.")
        return redirect("assistant")
    description = request.POST.get("description", "").strip()
    existing = list(Competency.objects.filter(kind=Competency.Kind.COMPETENCY, is_active=True).values_list("name", flat=True))
    params = {"position_id": position_id, "position_name": position_name, "department": dept, "description": description}
    return _run(request, AIDraft.Kind.COMPETENCY_MODEL, params,
                lambda: services.generate_competency_model(position_name, dept, description, existing))


@require_POST
@assistant_required
def gen_test(request):
    comp = get_object_or_404(Competency, pk=request.POST.get("competency"))
    level = int(request.POST.get("level", 2))
    n = max(3, min(int(request.POST.get("n_questions") or 8), 20))
    with_open = bool(request.POST.get("with_open"))
    extra = request.POST.get("extra", "").strip()
    params = {"competency_id": comp.pk, "competency": comp.name, "level": level, "n": n, "with_open": with_open, "extra": extra}
    return _run(request, AIDraft.Kind.TEST, params,
                lambda: services.generate_test(comp, level, comp.level_descriptions(), n, with_open, extra))


@require_POST
@assistant_required
def gen_dev_plan(request):
    person = get_object_or_404(User, pk=request.POST.get("user"))
    if not can_manage_user(request.user, person):
        raise PermissionDenied
    rows, _ = matrix_services.user_profile(person)
    gaps = [
        {"name": r["competency"].name, "level": r["level"], "required": r["required"],
         "descriptions": r["competency"].level_descriptions()}
        for r in rows if r["required"] and r["level"] < r["required"]
    ]
    if not gaps:
        messages.info(request, f"У сотрудника {person.full_name} нет разрывов с профилем должности — план не нужен.")
        return redirect("person_detail", pk=person.pk)
    horizon = int(request.POST.get("horizon") or 6)
    extra = request.POST.get("extra", "").strip()
    params = {"user_id": person.pk, "user": person.full_name, "horizon": horizon, "extra": extra}
    return _run(request, AIDraft.Kind.DEV_PLAN, params, lambda: services.generate_dev_plan(person, gaps, horizon, extra))


@assistant_required
def draft_detail(request, pk):
    draft = get_object_or_404(_drafts_for(request.user), pk=pk)
    ctx = {"draft": draft, "p": draft.payload}
    if draft.kind == AIDraft.Kind.COMPETENCY_MODEL:
        existing = {n.lower() for n in Competency.objects.values_list("name", flat=True)}
        for ci, cl in enumerate(draft.payload.get("clusters", [])):
            for ki, c in enumerate(cl.get("competencies", [])):
                c["key"] = f"{ci}-{ki}"
                c["exists"] = c["name"].lower() in existing
        ctx["positions"] = Position.objects.order_by("name")
        ctx["level_choices"] = [1, 2, 3, 4]
    elif draft.kind == AIDraft.Kind.DEV_PLAN:
        for i, m in enumerate(draft.payload.get("milestones", [])):
            m["key"] = i
            m["due"] = timezone.localdate() + timedelta(weeks=m.get("weeks", 4))
    return render(request, "assistant/draft.html", ctx)


@require_POST
@assistant_required
@transaction.atomic
def draft_apply(request, pk):
    draft = get_object_or_404(_drafts_for(request.user), pk=pk)
    p = draft.payload

    if draft.kind == AIDraft.Kind.COMPETENCY_MODEL:
        if not request.user.can_manage_catalog:
            raise PermissionDenied
        picked = set(request.POST.getlist("pick"))
        position = None
        if request.POST.get("position"):
            position = Position.objects.get(pk=request.POST["position"])
        elif request.POST.get("new_position", "").strip():
            position = Position.objects.create(name=request.POST["new_position"].strip())
        created = reused = 0
        for ci, cl in enumerate(p.get("clusters", [])):
            keys = [f"{ci}-{ki}" for ki in range(len(cl.get("competencies", [])))]
            if not picked.intersection(keys):
                continue
            cluster = Competency.objects.filter(kind=Competency.Kind.CLUSTER, name__iexact=cl["name"]).first()
            if not cluster:
                cluster = Competency.objects.create(kind=Competency.Kind.CLUSTER, name=cl["name"], description=cl.get("description", ""))
            for ki, c in enumerate(cl.get("competencies", [])):
                key = f"{ci}-{ki}"
                if key not in picked:
                    continue
                comp = Competency.objects.filter(kind=Competency.Kind.COMPETENCY, name__iexact=c["name"]).first()
                if comp:
                    reused += 1
                else:
                    comp = Competency.objects.create(
                        kind=Competency.Kind.COMPETENCY, parent=cluster, name=c["name"], description=c.get("description", ""),
                    )
                    created += 1
                have = set(comp.levels.values_list("level", flat=True))
                for lv in c.get("levels", []):
                    if lv["level"] not in have:
                        CompetencyLevel.objects.create(competency=comp, level=lv["level"], description=lv["description"])
                        have.add(lv["level"])
                if position:
                    req_level = int(request.POST.get(f"lvl_{key}") or c["required_level"])
                    Requirement.objects.update_or_create(
                        position=position, competency=comp, defaults={"required_level": req_level},
                    )
        draft.applied_at = timezone.now()
        draft.save()
        messages.success(request, f"Добавлено компетенций: {created}, использовано существующих: {reused}.")
        transaction.on_commit(matrix_services.recalc_escalations)
        if position:
            return redirect("position_matrix", pk=position.pk)
        return redirect("competency_map")

    if draft.kind == AIDraft.Kind.TEST:
        comp = Competency.objects.filter(pk=draft.params.get("competency_id")).first()
        test = Test.objects.create(
            title=p.get("title") or "Тест", description=p.get("description", ""), competency=comp,
            level=draft.params.get("level"), author=request.user, is_published=False,
        )
        try:
            test_services.save_questions(test, p.get("questions", []))
        except test_services.BuilderError as e:
            messages.warning(request, f"Часть вопросов требует правки: {e}")
            # сохраняем как есть, чтобы автор поправил в конструкторе
            from apps.testing.models import Choice, Question

            for order, q in enumerate(p.get("questions", [])):
                qq = Question.objects.create(test=test, text=q.get("text", ""), kind=q.get("kind", "single"), order=order)
                for c in q.get("choices", []):
                    Choice.objects.create(question=qq, text=c.get("text", "")[:500], is_correct=bool(c.get("is_correct")))
        draft.applied_at = timezone.now()
        draft.save()
        messages.success(request, "Тест создан как черновик. Проверьте вопросы и опубликуйте.")
        return redirect("test_edit", pk=test.pk)

    if draft.kind == AIDraft.Kind.DEV_PLAN:
        person = get_object_or_404(User, pk=draft.params.get("user_id"))
        if not can_manage_user(request.user, person):
            raise PermissionDenied
        picked = set(request.POST.getlist("pick"))
        n = 0
        for i, m in enumerate(p.get("milestones", [])):
            if str(i) not in picked:
                continue
            comp = Competency.objects.filter(kind=Competency.Kind.COMPETENCY, name=m.get("competency")).first()
            activity = m.get("activity") if m.get("activity") in (70, 20, 10) else Milestone.Activity.PRACTICE
            Milestone.objects.create(
                user=person, title=m["title"][:255], description=m.get("description", ""), competency=comp,
                target_level=m.get("target_level"), due_date=timezone.localdate() + timedelta(weeks=m.get("weeks", 4)),
                activity=activity, weeks=m.get("weeks"), evidence=(m.get("evidence") or "")[:255],
                created_by=request.user,
            )
            n += 1
        draft.applied_at = timezone.now()
        draft.save()
        messages.success(request, f"Создано вех: {n}.")
        return redirect("person_detail", pk=person.pk)

    raise PermissionDenied
