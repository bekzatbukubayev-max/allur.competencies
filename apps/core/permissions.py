"""Ролевая модель и область видимости (scope) пользователя.

Роли:
  admin    — всё, включая учётные записи
  hr       — справочники (структура, компетенции, матрица, тесты), все сотрудники
  top      — просмотр всего (тепловая карта, рейтинги, эскалации), без редактирования справочников
  head     — своё подразделение (с дочерними) и прямые подчинённые: подтверждение, OK/NOK, вехи
  employee — только своё: самооценка, тесты, запросы на повышение
"""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from .models import Department, User


def department_children_map():
    children = {}
    for d_id, parent_id in Department.objects.values_list("id", "parent_id"):
        children.setdefault(parent_id, []).append(d_id)
    return children


def subtree_ids(root_ids, children=None):
    """id подразделений вместе со всеми дочерними."""
    children = children if children is not None else department_children_map()
    result, stack = set(), list(root_ids)
    while stack:
        d = stack.pop()
        if d in result:
            continue
        result.add(d)
        stack.extend(children.get(d, []))
    return result


def managed_department_ids(user):
    if not user.is_authenticated:
        return set()
    roots = list(Department.objects.filter(head=user).values_list("id", flat=True))
    return subtree_ids(roots) if roots else set()


def visible_users(user):
    """Сотрудники, которых пользователь вправе видеть."""
    qs = User.objects.filter(is_active=True).select_related("department", "position", "manager")
    if user.can_view_all:
        return qs
    dept_ids = managed_department_ids(user)
    return qs.filter(Q(pk=user.pk) | Q(department_id__in=dept_ids) | Q(manager=user)).distinct()


def visible_departments(user):
    qs = Department.objects.all()
    if user.can_view_all:
        return qs
    ids = managed_department_ids(user)
    if user.department_id:
        ids = ids | {user.department_id}
    return qs.filter(id__in=ids)


def can_manage_user(actor, target):
    """Может ли actor подтверждать компетенции / назначать вехи сотруднику target."""
    if actor.pk == target.pk:
        return actor.can_manage_catalog and actor.is_admin_role
    if actor.can_manage_catalog:
        return True
    if target.manager_id == actor.pk:
        return True
    return target.department_id is not None and target.department_id in managed_department_ids(actor)


def manageable_user_ids(actor):
    """id сотрудников, для которых actor может подтверждать уровни и вести вехи."""
    if actor.can_manage_catalog:
        ids = set(User.objects.filter(is_active=True).values_list("id", flat=True))
        return ids if actor.is_admin_role else ids - {actor.pk}
    dept_ids = managed_department_ids(actor)
    ids = set(
        User.objects.filter(Q(manager=actor) | Q(department_id__in=dept_ids), is_active=True).values_list("id", flat=True)
    )
    return ids - {actor.pk}


def can_view_user(actor, target):
    return actor.pk == target.pk or actor.can_view_all or visible_users(actor).filter(pk=target.pk).exists()


def direct_superior(user):
    """Руководитель «на уровень выше»: непосредственный руководитель, иначе глава подразделения
    (или вышестоящего, если сотрудник сам глава)."""
    if user.manager_id and user.manager_id != user.pk:
        return user.manager
    dept = user.department
    while dept is not None:
        if dept.head_id and dept.head_id != user.pk:
            return dept.head
        dept = dept.parent
    return None


def department_responsible(department, exclude_user=None, skip_levels=0):
    """Ответственный руководитель подразделения; skip_levels поднимает на N уровней вверх."""
    dept, skipped = department, 0
    while dept is not None:
        if dept.head_id and dept.head_id != getattr(exclude_user, "pk", None):
            if skipped >= skip_levels:
                return dept.head, dept
            skipped += 1
        dept = dept.parent
    return None, None


def role_required(check):
    """Декоратор: check(user) -> bool."""

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not check(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


catalog_required = role_required(lambda u: u.can_manage_catalog)
admin_required = role_required(lambda u: u.is_admin_role)
