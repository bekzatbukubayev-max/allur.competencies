"""Бизнес-логика матрицы компетенций."""
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.models import Department, User
from apps.core.permissions import (
    department_children_map,
    department_responsible,
    direct_superior,
    subtree_ids,
)

from .models import (
    MAX_LEVEL,
    Competency,
    EmployeeCompetency,
    Escalation,
    LevelChange,
    MaterialProgress,
    Milestone,
    PromotionRequest,
    Requirement,
    Source,
)


class DomainError(Exception):
    """Нарушение бизнес-правила; текст показывается пользователю."""


# --------------------------------------------------------------------------- дерево
def competency_tree(include_inactive=False):
    """[(competency, depth)] в порядке обхода дерева."""
    qs = Competency.objects.all()
    if not include_inactive:
        qs = qs.filter(is_active=True)
    nodes = list(qs.order_by("order", "name"))
    by_parent = defaultdict(list)
    ids = {n.id for n in nodes}
    for n in nodes:
        by_parent[n.parent_id if n.parent_id in ids else None].append(n)
    result = []

    def walk(parent_id, depth):
        for n in by_parent.get(parent_id, []):
            result.append((n, depth))
            walk(n.id, depth + 1)

    walk(None, 0)
    return result


def department_tree(queryset=None):
    nodes = list((queryset if queryset is not None else Department.objects.all()).select_related("head"))
    ids = {n.id for n in nodes}
    by_parent = defaultdict(list)
    for n in nodes:
        by_parent[n.parent_id if n.parent_id in ids else None].append(n)
    result = []

    def walk(parent_id, depth):
        for n in sorted(by_parent.get(parent_id, []), key=lambda d: (d.order, d.name)):
            result.append((n, depth))
            walk(n.id, depth + 1)

    walk(None, 0)
    return result


def leaf_ids_under(competency_ids):
    """Для каждого узла — множество id компетенций (листьев) под ним."""
    tree = competency_tree()
    children = defaultdict(list)
    kinds = {}
    for c, _ in tree:
        children[c.parent_id].append(c.id)
        kinds[c.id] = c.kind
    result = {}
    for cid in competency_ids:
        leaves, stack = set(), [cid]
        while stack:
            x = stack.pop()
            if kinds.get(x) == Competency.Kind.COMPETENCY:
                leaves.add(x)
            stack.extend(children.get(x, []))
        result[cid] = leaves
    return result


# --------------------------------------------------------------------------- данные
def requirements_by_position(position_ids=None):
    qs = Requirement.objects.filter(competency__is_active=True)
    if position_ids is not None:
        qs = qs.filter(position_id__in=list(position_ids))
    result = defaultdict(dict)
    for r in qs.values("position_id", "competency_id", "required_level", "weight"):
        result[r["position_id"]][r["competency_id"]] = (r["required_level"], r["weight"])
    return result


def levels_by_user(user_ids):
    result = defaultdict(dict)
    for ec in EmployeeCompetency.objects.filter(user_id__in=list(user_ids)):
        result[ec.user_id][ec.competency_id] = ec
    return result


def compliance(reqs, levels):
    """% соответствия профилю: взвешенное среднее min(уровень, требование)/требование."""
    total_w = sum(w for _, w in reqs.values())
    if not total_w:
        return None
    score = 0.0
    for cid, (req, w) in reqs.items():
        ec = levels.get(cid)
        lv = ec.level if ec else 0
        score += w * min(lv, req) / req
    return round(100 * score / total_w, 1)


def status_class(level, required):
    if not required:
        return "na"
    gap = required - (level or 0)
    if gap <= 0:
        return "ok"
    if gap == 1:
        return "warn"
    return "bad"


def user_profile(user):
    """Строки карточки сотрудника: требования должности + прочие оценённые компетенции."""
    reqs = requirements_by_position([user.position_id]).get(user.position_id, {}) if user.position_id else {}
    levels = levels_by_user([user.pk]).get(user.pk, {})
    order = {c.id: (i, c, depth) for i, (c, depth) in enumerate(competency_tree())}
    ids = set(reqs) | {cid for cid, ec in levels.items() if ec.level or ec.self_level is not None}
    pending = set(
        PromotionRequest.objects.filter(user=user, status=PromotionRequest.Status.PENDING).values_list("competency_id", flat=True)
    )
    rows = []
    for cid in sorted(ids, key=lambda x: order.get(x, (10**6,))[0]):
        if cid not in order:
            continue
        _, comp, _ = order[cid]
        req, weight = reqs.get(cid, (None, None))
        ec = levels.get(cid)
        level = ec.level if ec else 0
        rows.append({
            "competency": comp,
            "required": req,
            "weight": weight,
            "level": level,
            "ec": ec,
            "self_level": ec.self_level if ec else None,
            "gap": max(0, (req or 0) - level),
            "status": status_class(level, req),
            "pending_promotion": cid in pending,
            "can_promote": level < MAX_LEVEL,
        })
    return rows, compliance(reqs, levels)


DIVERGENCE_LEVELS = 2  # расхождение «сам — руководитель», при котором нужна калибровка


def _assessed(ec):
    """Оценка по компетенции завершена: есть и самооценка, и подтверждённый уровень."""
    return ec is not None and ec.self_level is not None and ec.confirmed_at is not None


def profile_stats(user, rows):
    """Показатели карточки сотрудника (по требованиям его должности)."""
    req_rows = [r for r in rows if r["required"]]
    studied = set(MaterialProgress.objects.filter(user=user).values_list("competency_id", flat=True))
    for r in rows:
        r["studied"] = r["competency"].id in studied
        r["divergence"] = r["self_level"] is not None and abs(r["self_level"] - r["level"]) >= DIVERGENCE_LEVELS
    n = len(req_rows)
    return {
        "required_count": n,
        "no_gap_share": round(100 * sum(1 for r in req_rows if r["gap"] == 0) / n) if n else None,
        "gap_sum": sum(r["gap"] for r in req_rows),
        "divergences": sum(1 for r in rows if r["divergence"]),
        "studied": sum(1 for r in req_rows if r["studied"]),
        "assessment_complete": n > 0 and all(_assessed(r["ec"]) for r in req_rows),
        "assessed": sum(1 for r in req_rows if _assessed(r["ec"])),
    }


HORIZONS = {
    "now": ("Готов сейчас", "ok"),
    "1y": ("Готов через 1 год", "warn"),
    "2-3y": ("Готов через 2–3 года", "bad"),
}


READY_NOW, READY_1Y = 90, 70


def readiness_horizon(percent):
    """Горизонт готовности для карты преемственности (Стратегия HR 2027) по % соответствия профилю роли.

    Разрыв считается не по ступеням, а по проценту: компетенции, новые для роли (например, управленческие
    у будущего руководителя), ещё не оценены, и ступенчатое правило всех отправляло бы в «2–3 года».
    """
    percent = percent or 0
    key = "now" if percent >= READY_NOW else "1y" if percent >= READY_1Y else "2-3y"
    label, css = HORIZONS[key]
    return {"key": key, "label": label, "css": css}


def role_readiness(user, positions):
    """Готовность сотрудника к должностям: % соответствия их профилю, недостающие компетенции, горизонт."""
    positions = list(positions)
    reqs = requirements_by_position([p.id for p in positions])
    levels = levels_by_user([user.pk]).get(user.pk, {})
    comp_ids = set().union(*[set(r) for r in reqs.values()]) if reqs else set()
    comps = {c.id: c for c in Competency.objects.filter(id__in=comp_ids)}
    result = []
    for p in positions:
        preq = reqs.get(p.id, {})
        gaps = []
        for cid, (req, _) in preq.items():
            lv = levels[cid].level if cid in levels else 0
            if lv < req:
                gaps.append({"competency": comps[cid], "required": req, "level": lv, "gap": req - lv})
        gaps.sort(key=lambda g: (-g["gap"], g["competency"].name))
        percent = compliance(preq, levels)
        result.append({
            "position": p, "percent": percent, "gaps": gaps,
            "total": len(preq), "met": len(preq) - len(gaps),
            "horizon": readiness_horizon(percent),
        })
    result.sort(key=lambda x: -(x["percent"] or 0))
    return result


def team_overview(users, deficits_top=5, readiness_top=6):
    """Сводка по команде: охват оценкой, индекс соответствия, расхождения, дефициты, готовность к росту."""
    users = list(users)
    position_ids = {u.position_id for u in users if u.position_id}
    next_map = defaultdict(list)
    from apps.core.models import Position

    for p in Position.objects.filter(id__in=position_ids).prefetch_related("next_positions"):
        next_map[p.id] = list(p.next_positions.all())
    all_pos = position_ids | {p.id for ps in next_map.values() for p in ps}
    reqs = requirements_by_position(all_pos)
    levels = levels_by_user([u.pk for u in users])

    profiled = complete = divergences = 0
    comp_values = []
    deficit = defaultdict(lambda: {"n": 0, "with_gap": 0, "gap_sum": 0})
    readiness = []
    for u in users:
        ureq = reqs.get(u.position_id, {})
        ulev = levels.get(u.pk, {})
        divergences += sum(
            1 for ec in ulev.values() if ec.self_level is not None and abs(ec.self_level - ec.level) >= DIVERGENCE_LEVELS
        )
        if not ureq:
            continue
        profiled += 1
        complete += all(_assessed(ulev.get(cid)) for cid in ureq)
        value = compliance(ureq, ulev)
        if value is not None:
            comp_values.append(value)
        for cid, (req, _) in ureq.items():
            lv = ulev[cid].level if cid in ulev else 0
            d = deficit[cid]
            d["n"] += 1
            d["gap_sum"] += max(0, req - lv)
            d["with_gap"] += lv < req
        best = None
        for p in next_map.get(u.position_id, []):
            pct = compliance(reqs.get(p.id, {}), ulev)
            if pct is not None and (best is None or pct > best[1]):
                best = (p, pct)
        if best:
            readiness.append({"user": u, "position": best[0], "percent": best[1], "horizon": readiness_horizon(best[1])})

    comps = {c.id: c for c in Competency.objects.filter(id__in=list(deficit))}
    deficits = sorted(
        (
            {"competency": comps[cid], "n": d["n"], "with_gap": d["with_gap"],
             "share": round(100 * d["with_gap"] / d["n"]), "avg_gap": round(d["gap_sum"] / d["n"], 1)}
            for cid, d in deficit.items() if d["with_gap"] and cid in comps
        ),
        key=lambda x: (-x["share"], -x["avg_gap"], x["competency"].name),
    )
    readiness.sort(key=lambda x: -x["percent"])
    return {
        "headcount": len(users),
        "coverage": round(100 * complete / profiled) if profiled else None,
        "avg_compliance": round(sum(comp_values) / len(comp_values)) if comp_values else None,
        "divergences": divergences,
        "deficits": deficits[:deficits_top],
        "readiness": readiness[:readiness_top],
    }


def development_plan(user, rows, max_focuses=3):
    """План развития: действия (вехи) сгруппированы в фокусы по компетенциям, фокусы — по убыванию разрыва."""
    by_comp = {r["competency"].id: r for r in rows}
    items = list(user.milestones.exclude(status=Milestone.Status.CANCELLED).select_related("competency"))
    groups, other = defaultdict(list), []
    for m in items:
        (groups[m.competency_id] if m.competency_id else other).append(m)
    focuses = []
    for cid, ms in groups.items():
        r = by_comp.get(cid)
        level = r["level"] if r else current_level(user, ms[0].competency)
        target = max((m.target_level or 0) for m in ms) or min(MAX_LEVEL, level + 1)
        ms.sort(key=lambda m: (-m.activity, m.due_date))
        focuses.append({
            "competency": ms[0].competency, "level": level, "target": target,
            "gap": r["gap"] if r else 0, "items": ms,
            "done": sum(1 for m in ms if m.status == Milestone.Status.DONE),
        })
    focuses.sort(key=lambda f: (-f["gap"], -(f["target"] - f["level"]), f["competency"].name))
    total = len(items)
    split = {a: round(100 * sum(1 for m in items if m.activity == a) / total) if total else 0 for a in (70, 20, 10)}
    return {
        "focuses": focuses[:max_focuses], "extra": focuses[max_focuses:], "other": other,
        "total": total, "split": split,
        "done": sum(1 for m in items if m.status == Milestone.Status.DONE),
    }


def team_matrix(users):
    users = list(users)
    reqs = requirements_by_position({u.position_id for u in users if u.position_id})
    levels = levels_by_user([u.pk for u in users])
    needed = set()
    for u in users:
        needed |= set(reqs.get(u.position_id, {}))
    columns = [c for c, _ in competency_tree() if c.id in needed]
    rows = []
    for u in users:
        ureqs = reqs.get(u.position_id, {})
        ulev = levels.get(u.pk, {})
        cells = []
        for c in columns:
            req = ureqs.get(c.id, (None, None))[0]
            ec = ulev.get(c.id)
            lv = ec.level if ec else 0
            cells.append({
                "competency": c, "required": req, "level": lv,
                "self_level": ec.self_level if ec else None,
                "divergence": bool(ec and ec.self_level is not None and abs(ec.self_level - lv) >= DIVERGENCE_LEVELS),
                "status": status_class(lv, req),
            })
        rows.append({"user": u, "cells": cells, "compliance": compliance(ureqs, ulev)})
    return columns, rows


# --------------------------------------------------------------------------- изменения уровней
@transaction.atomic
def set_level(user, competency, new_level, source, actor, comment=""):
    if competency.is_cluster:
        raise DomainError("Уровень задаётся только для компетенции, не для блока.")
    if not 0 <= new_level <= MAX_LEVEL:
        raise DomainError("Недопустимый уровень.")
    ec, created = EmployeeCompetency.objects.get_or_create(user=user, competency=competency)
    old = None if created else ec.level
    ec.level = new_level
    ec.source = source
    ec.confirmed_by = actor
    ec.confirmed_at = timezone.now()
    ec.save()  # самооценку не сбрасываем: она нужна для расчёта расхождений «сам — руководитель»
    if old != new_level:
        LevelChange.objects.create(
            user=user, competency=competency, old_level=old, new_level=new_level,
            source=source, changed_by=actor, comment=comment,
        )
    if old is not None and new_level < old and user.department_id:
        head, _ = department_responsible(user.department, exclude_user=user)
        Escalation.objects.create(
            kind=Escalation.Kind.DROP,
            severity=Escalation.Severity.WARNING,
            department=user.department,
            competency=competency,
            user=user,
            metric=new_level,
            threshold=old,
            message=f"{user.full_name}: уровень «{competency.name}» снижен с {old} до {new_level}. {comment}".strip(),
            assigned_to=head,
        )
    transaction.on_commit(recalc_escalations)
    return ec


def manual_confirm_allowed_levels(actor, user, current_level):
    """Руководитель подтверждает вручную: понизить можно на любой уровень, повысить — только на +1.
    HR/администратор (калибровка) — любой уровень."""
    if actor.can_manage_catalog:
        return list(range(0, MAX_LEVEL + 1))
    return list(range(0, min(MAX_LEVEL, current_level + 1) + 1))


def self_assess(user, competency, level):
    if competency.is_cluster:
        raise DomainError("Самооценка задаётся только для компетенции.")
    ec, _ = EmployeeCompetency.objects.get_or_create(
        user=user, competency=competency, defaults={"source": Source.SELF}
    )
    ec.self_level = level
    ec.save(update_fields=["self_level", "updated_at"])
    return ec


# --------------------------------------------------------------------------- OK / NOK
def current_level(user, competency):
    ec = EmployeeCompetency.objects.filter(user=user, competency=competency).first()
    return ec.level if ec else 0


def create_promotion(user, competency, actor, justification, attempt=None):
    if competency.is_cluster:
        raise DomainError("Повышение возможно только по компетенции.")
    level = current_level(user, competency)
    if level >= MAX_LEVEL:
        raise DomainError("У сотрудника уже максимальный уровень.")
    if PromotionRequest.objects.filter(user=user, competency=competency, status=PromotionRequest.Status.PENDING).exists():
        raise DomainError("По этой компетенции уже есть заявка на рассмотрении.")
    approver = direct_superior(user)
    if approver is None:
        raise DomainError("Не найден руководитель на уровень выше — назначьте руководителя сотруднику или подразделению.")
    return PromotionRequest.objects.create(
        user=user, competency=competency, from_level=level, to_level=level + 1,
        justification=justification, evidence_attempt=attempt, created_by=actor, approver=approver,
    )


def can_decide(actor, req):
    if req.status != PromotionRequest.Status.PENDING or actor.pk == req.user_id:
        return False
    return actor.pk == req.approver_id or actor.is_admin_role


@transaction.atomic
def decide_promotion(req, actor, ok, comment=""):
    if not can_decide(actor, req):
        raise DomainError("Решение по заявке может принять только согласующий руководитель.")
    if not ok and not comment.strip():
        raise DomainError("Для NOK нужен комментарий: что именно не подтверждено.")
    level = current_level(req.user, req.competency)
    if ok and level < req.from_level:
        raise DomainError("Уровень сотрудника снизился после подачи заявки — заявку нужно подать заново.")
    req.status = PromotionRequest.Status.OK if ok else PromotionRequest.Status.NOK
    req.decided_at = timezone.now()
    req.decided_by = actor
    req.decision_comment = comment
    req.save()
    if ok and level < req.to_level:
        set_level(req.user, req.competency, req.to_level, Source.PROMOTION, actor, f"Заявка #{req.pk}: OK. {comment}".strip())
    return req


# --------------------------------------------------------------------------- тепловая карта
def heat_class(coverage):
    if coverage is None:
        return "h-na"
    if coverage >= 85:
        return "h-ok"
    if coverage >= 70:
        return "h-mid"
    if coverage >= 50:
        return "h-warn"
    return "h-bad"


def heatmap(dept_rows, columns):
    """dept_rows: [(Department, depth)], columns: [Competency] (блоки или компетенции)."""
    children = department_children_map()
    leaves = leaf_ids_under([c.id for c in columns])
    all_leaves = set().union(*leaves.values()) if leaves else set()
    users = list(User.objects.filter(is_active=True, department__isnull=False).values("id", "department_id", "position_id"))
    reqs = requirements_by_position({u["position_id"] for u in users if u["position_id"]})
    levels = defaultdict(dict)
    for uid, cid, lv in EmployeeCompetency.objects.values_list("user_id", "competency_id", "level"):
        levels[uid][cid] = lv
    result = []
    for dept, depth in dept_rows:
        sub = subtree_ids([dept.id], children)
        du = [u for u in users if u["department_id"] in sub]
        cells = []
        tot_pairs = tot_met = 0
        for col in columns:
            pairs = met = gap_sum = 0
            for u in du:
                ureq = reqs.get(u["position_id"], {})
                for cid in leaves[col.id]:
                    if cid not in ureq:
                        continue
                    req = ureq[cid][0]
                    lv = levels[u["id"]].get(cid, 0)
                    pairs += 1
                    met += lv >= req
                    gap_sum += max(0, req - lv)
            cov = round(100 * met / pairs) if pairs else None
            cells.append({
                "coverage": cov, "pairs": pairs, "cls": heat_class(cov),
                "avg_gap": round(gap_sum / pairs, 2) if pairs else None, "competency": col,
            })
        for u in du:
            ureq = reqs.get(u["position_id"], {})
            for cid, (req, _) in ureq.items():
                if cid in all_leaves:
                    tot_pairs += 1
                    tot_met += levels[u["id"]].get(cid, 0) >= req
        total = round(100 * tot_met / tot_pairs) if tot_pairs else None
        result.append({
            "department": dept, "depth": depth, "headcount": len(du), "cells": cells,
            "total": total, "total_cls": heat_class(total),
        })
    return result


# --------------------------------------------------------------------------- эскалации
def _is_direction(dept, has_directions):
    """Покрытие считается по направлениям; если направления не размечены — по корневым подразделениям."""
    if has_directions:
        return dept.kind == Department.Kind.DIRECTION
    return dept.parent_id is None


def recalc_escalations():
    """Пересчёт эскалаций: покрытие по направлениям, критичные разрывы, подъём просроченных."""
    threshold = settings.ESCALATION_COVERAGE_THRESHOLD
    gap_threshold = settings.ESCALATION_GAP_THRESHOLD
    children = department_children_map()
    depts = {d.id: d for d in Department.objects.select_related("parent", "head")}
    users = {u.id: u for u in User.objects.filter(is_active=True, department__isnull=False)}
    reqs = requirements_by_position({u.position_id for u in users.values() if u.position_id})
    levels = defaultdict(dict)
    for uid, cid, lv in EmployeeCompetency.objects.values_list("user_id", "competency_id", "level"):
        levels[uid][cid] = lv
    comps = {c.id: c for c in Competency.objects.all()}

    findings = {}  # key -> dict(fields)

    # 1. Покрытие по направлениям
    has_directions = any(d.kind == Department.Kind.DIRECTION for d in depts.values())
    for dept in depts.values():
        if not _is_direction(dept, has_directions):
            continue
        sub = subtree_ids([dept.id], children)
        per_comp = defaultdict(lambda: [0, 0])
        for u in users.values():
            if u.department_id not in sub:
                continue
            for cid, (req, _) in reqs.get(u.position_id, {}).items():
                per_comp[cid][0] += 1
                per_comp[cid][1] += levels[u.id].get(cid, 0) >= req
        for cid, (n, met) in per_comp.items():
            if n < 2:
                continue  # одиночные случаи ловит проверка разрывов
            cov = round(100 * met / n, 1)
            if cov < threshold:
                findings[("coverage", dept.id, cid, None)] = {
                    "severity": Escalation.Severity.CRITICAL if cov < threshold / 2 else Escalation.Severity.WARNING,
                    "metric": cov, "threshold": threshold,
                    "message": f"Направление «{dept.name}»: требованию по «{comps[cid].name}» соответствуют "
                               f"{met} из {n} сотрудников ({cov}% при пороге {threshold:g}%).",
                }

    # 2. Критичные разрывы у сотрудников
    for u in users.values():
        for cid, (req, _) in reqs.get(u.position_id, {}).items():
            lv = levels[u.id].get(cid, 0)
            gap = req - lv
            if gap >= gap_threshold:
                findings[("gap", u.department_id, cid, u.id)] = {
                    "severity": Escalation.Severity.CRITICAL if gap >= gap_threshold + 1 else Escalation.Severity.WARNING,
                    "metric": lv, "threshold": req,
                    "message": f"{u.full_name}: «{comps[cid].name}» — уровень {lv} при требуемом {req} (разрыв {gap}).",
                }

    now = timezone.now()
    with transaction.atomic():
        active = Escalation.objects.filter(
            kind__in=[Escalation.Kind.COVERAGE, Escalation.Kind.GAP],
            status__in=[Escalation.Status.OPEN, Escalation.Status.IN_WORK],
        )
        existing = {(e.kind, e.department_id, e.competency_id, e.user_id): e for e in active}
        for key, data in findings.items():
            esc = existing.pop(key, None)
            if esc:
                for f, v in data.items():
                    setattr(esc, f, v)
                esc.save()
            else:
                kind, dept_id, cid, uid = key
                head, _ = department_responsible(depts[dept_id], exclude_user=users.get(uid))
                Escalation.objects.create(
                    kind=kind, department_id=dept_id, competency_id=cid, user_id=uid, assigned_to=head, **data,
                )
        for esc in existing.values():
            esc.status = Escalation.Status.RESOLVED
            esc.resolved_at = now
            esc.resolution_comment = "Закрыто автоматически: показатель восстановлен."
            esc.save()

        # 3. Подъём на уровень выше, если эскалация долго не взята в работу
        stale = Escalation.objects.filter(
            status=Escalation.Status.OPEN, raised_at__lt=now - timedelta(days=settings.ESCALATION_DAYS_TO_RAISE)
        ).select_related("department", "user")
        for esc in stale:
            raise_escalation(esc, auto=True)


def raise_escalation(esc, auto=False):
    head, _ = department_responsible(esc.department, exclude_user=esc.user, skip_levels=esc.level + 1)
    if head is None or head.pk == esc.assigned_to_id:
        return False
    esc.level += 1
    esc.assigned_to = head
    esc.raised_at = timezone.now()
    note = "автоматически (истёк срок реакции)" if auto else "вручную"
    esc.resolution_comment = (esc.resolution_comment + f"\nЭскалировано на уровень {esc.level} {note}.").strip()
    esc.save()
    return True


# --------------------------------------------------------------------------- рейтинги
def ratings(users):
    users = list(users)
    ids = [u.pk for u in users]
    reqs = requirements_by_position({u.position_id for u in users if u.position_id})
    levels = levels_by_user(ids)

    from apps.testing.models import Attempt

    best = defaultdict(dict)
    for uid, tid, pct in Attempt.objects.filter(user_id__in=ids, status="finished").values_list("user_id", "test_id", "percent"):
        best[uid][tid] = max(best[uid].get(tid, 0), pct)

    today = timezone.localdate()
    ms = defaultdict(lambda: [0, 0])
    for uid, status, due in Milestone.objects.filter(user_id__in=ids).exclude(status=Milestone.Status.CANCELLED).values_list("user_id", "status", "due_date"):
        if status == Milestone.Status.DONE:
            ms[uid][0] += 1
            ms[uid][1] += 1
        elif due < today:
            ms[uid][1] += 1

    weights = settings.RATING_WEIGHTS
    rows = []
    for u in users:
        parts = {
            "matrix": compliance(reqs.get(u.position_id, {}), levels.get(u.pk, {})),
            "tests": round(sum(best[u.pk].values()) / len(best[u.pk]), 1) if best[u.pk] else None,
            "milestones": round(100 * ms[u.pk][0] / ms[u.pk][1], 1) if ms[u.pk][1] else None,
        }
        avail = {k: v for k, v in parts.items() if v is not None}
        wsum = sum(weights[k] for k in avail)
        total = round(sum(weights[k] * v for k, v in avail.items()) / wsum, 1) if wsum else None
        rows.append({"user": u, **parts, "total": total})
    rows.sort(key=lambda r: (r["total"] is None, -(r["total"] or 0)))
    for i, r in enumerate(rows, 1):
        r["place"] = i if r["total"] is not None else None
    return rows
