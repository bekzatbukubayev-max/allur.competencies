from django.conf import settings


def nav(request):
    base = {"brand_fonts": settings.BRAND_FONTS}
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return base
    from apps.matrix.models import Escalation, PromotionRequest
    from apps.testing.models import Attempt

    pending_approvals = PromotionRequest.objects.filter(approver=user, status=PromotionRequest.Status.PENDING).count()
    my_escalations = Escalation.objects.filter(
        assigned_to=user, status__in=[Escalation.Status.OPEN, Escalation.Status.IN_WORK]
    ).count()
    to_review = 0
    if user.can_author_tests:
        qs = Attempt.objects.filter(status=Attempt.Status.NEEDS_REVIEW)
        if not user.can_manage_catalog:
            qs = qs.filter(test__author=user) | qs.filter(user__manager=user)
        to_review = qs.distinct().count()
    return {
        **base,
        "nav_pending_approvals": pending_approvals,
        "nav_my_escalations": my_escalations,
        "nav_to_review": to_review,
    }
