from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.core.models import User
from apps.matrix import services
from apps.matrix.models import Competency, EmployeeCompetency, Escalation, Milestone, PromotionRequest, Source
from apps.testing.models import Attempt, Test


class SeededTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def login(self, username):
        self.client.force_login(User.objects.get(username=username))
        return User.objects.get(username=username)


class PagesSmokeTest(SeededTestCase):
    PAGES = [
        "/", "/people/", "/structure/", "/competencies/", "/matrix/", "/matrix/?view=positions",
        "/promotions/", "/promotions/?tab=mine", "/promotions/?tab=all", "/milestones/", "/milestones/?status=overdue",
        "/ratings/", "/tests/", "/tests/registry/", "/tests/registry/export/",
    ]

    def test_all_roles_can_open_common_pages(self):
        for username in ("admin", "hr", "ceo", "prod_dir", "master", "op1", "dev_lead"):
            self.login(username)
            for url in self.PAGES:
                with self.subTest(user=username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_detail_pages(self):
        self.login("admin")
        c = Competency.objects.filter(kind="competency").first()
        u = User.objects.get(username="op1")
        urls = [
            reverse("person_detail", args=[u.pk]), reverse("person_edit", args=[u.pk]), reverse("person_new"),
            reverse("competency_edit", args=[c.pk]), reverse("competency_new"),
            reverse("position_matrix", args=[u.position_id]), reverse("promotion_new", args=[u.pk, c.pk]),
            reverse("milestone_new"), "/heatmap/", "/heatmap/?detail=1&depth=5", "/escalations/", "/assistant/",
            reverse("test_new"), reverse("department_new"), reverse("position_new"),
        ]
        for t in Test.objects.all():
            urls += [reverse("test_edit", args=[t.pk])]
        for a in Attempt.objects.all():
            urls += [reverse("attempt_detail", args=[a.pk])]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_employee_restrictions(self):
        self.login("op1")
        for url in ("/heatmap/", "/assistant/", reverse("person_new"), reverse("competency_new"), reverse("test_new")):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        other = User.objects.get(username="dev1")
        self.assertEqual(self.client.get(reverse("person_detail", args=[other.pk])).status_code, 403)

    def test_head_sees_only_own_scope(self):
        me = self.login("weld_head")
        resp = self.client.get("/people/")
        names = {p.username for p in resp.context["people"]}
        self.assertIn("welder1", names)
        self.assertNotIn("dev1", names)
        self.assertNotIn("op1", names)
        self.assertEqual(self.client.get("/heatmap/").status_code, 200)
        self.assertTrue(all(r["department"].name.startswith("Цех сварки") for r in self.client.get("/heatmap/").context["rows"]))
        self.assertIsNotNone(me)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get("/matrix/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])


class BusinessRulesTest(SeededTestCase):
    def setUp(self):
        self.op1 = User.objects.get(username="op1")
        self.master = User.objects.get(username="master")
        self.safety = Competency.objects.get(code="F-PRD-2")

    def test_promotion_only_plus_one_and_routed_to_superior(self):
        EmployeeCompetency.objects.filter(user=self.op1, competency=self.safety).update(level=1)
        PromotionRequest.objects.filter(user=self.op1).delete()
        req = services.create_promotion(self.op1, self.safety, self.op1, "обоснование")
        self.assertEqual((req.from_level, req.to_level), (1, 2))
        self.assertEqual(req.approver, self.master)
        with self.assertRaises(services.DomainError):
            services.create_promotion(self.op1, self.safety, self.op1, "дубль")

    def test_nok_requires_comment_and_only_approver_decides(self):
        PromotionRequest.objects.filter(user=self.op1).delete()
        EmployeeCompetency.objects.filter(user=self.op1, competency=self.safety).update(level=1)
        req = services.create_promotion(self.op1, self.safety, self.op1, "обоснование")
        with self.assertRaises(services.DomainError):
            services.decide_promotion(req, self.op1, True)  # сам себе
        with self.assertRaises(services.DomainError):
            services.decide_promotion(req, self.master, False, "")
        services.decide_promotion(req, self.master, True, "ок")
        self.assertEqual(services.current_level(self.op1, self.safety), 2)

    def test_manager_manual_confirm_limited_to_plus_one(self):
        EmployeeCompetency.objects.filter(user=self.op1, competency=self.safety).update(level=1)
        self.client.force_login(self.master)
        url = reverse("set_level", args=[self.op1.pk, self.safety.pk])
        self.client.post(url, {"level": 4})
        self.assertEqual(services.current_level(self.op1, self.safety), 1)
        self.client.post(url, {"level": 2})
        self.assertEqual(services.current_level(self.op1, self.safety), 2)
        # HR может откалибровать сразу на несколько ступеней
        self.client.force_login(User.objects.get(username="hr"))
        self.client.post(url, {"level": 4})
        self.assertEqual(services.current_level(self.op1, self.safety), 4)

    def test_employee_cannot_confirm_colleague(self):
        self.client.force_login(User.objects.get(username="op2"))
        resp = self.client.post(reverse("set_level", args=[self.op1.pk, self.safety.pk]), {"level": 3})
        self.assertEqual(resp.status_code, 403)

    def test_passed_test_creates_promotion_request(self):
        req = PromotionRequest.objects.filter(user__username="op3", evidence_attempt__isnull=False).first()
        self.assertIsNotNone(req)
        self.assertEqual(req.to_level, 3)
        self.assertEqual(req.status, PromotionRequest.Status.PENDING)

    def test_open_question_goes_to_review_then_finalizes(self):
        attempt = Attempt.objects.get(user__username="dev1", test__competency__code="F-IT-1")
        self.assertEqual(attempt.status, Attempt.Status.NEEDS_REVIEW)
        self.client.force_login(User.objects.get(username="dev_lead"))
        q = attempt.test.questions.get(kind="text")
        self.client.post(reverse("attempt_detail", args=[attempt.pk]), {f"pts_{q.id}": q.points})
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, Attempt.Status.FINISHED)
        self.assertTrue(attempt.passed)

    def test_escalations_created_for_welding_drop(self):
        self.assertTrue(Escalation.objects.filter(kind=Escalation.Kind.COVERAGE, competency__code="F-PRD-4").exists())
        esc = Escalation.objects.filter(kind=Escalation.Kind.GAP).first()
        if esc:
            self.assertIsNotNone(esc.assigned_to)

    def test_level_drop_creates_escalation_and_recovery_autoresolves(self):
        services.set_level(self.op1, self.safety, 4, Source.CALIBRATION, User.objects.get(username="hr"))
        services.set_level(self.op1, self.safety, 1, Source.MANAGER, self.master, "проверка")
        self.assertTrue(Escalation.objects.filter(kind=Escalation.Kind.DROP, user=self.op1).exists())
        services.recalc_escalations()
        gap = Escalation.objects.get(kind=Escalation.Kind.GAP, user=self.op1, competency=self.safety)
        self.assertEqual(gap.status, Escalation.Status.OPEN)
        services.set_level(self.op1, self.safety, 3, Source.CALIBRATION, User.objects.get(username="hr"))
        services.recalc_escalations()
        gap.refresh_from_db()
        self.assertEqual(gap.status, Escalation.Status.RESOLVED)

    def test_escalation_raise_goes_up_the_structure(self):
        esc = Escalation.objects.filter(kind=Escalation.Kind.GAP, user__username__startswith="welder").first()
        self.assertIsNotNone(esc)
        self.assertEqual(esc.assigned_to.username, "weld_head")
        self.assertTrue(services.raise_escalation(esc))
        self.assertEqual(esc.assigned_to.username, "prod_dir")

    def test_milestone_employee_cannot_mark_done(self):
        ms = Milestone.objects.filter(user__username="welder4").first()
        self.client.force_login(ms.user)
        self.client.post(reverse("milestone_status", args=[ms.pk]), {"status": "done"})
        ms.refresh_from_db()
        self.assertNotEqual(ms.status, Milestone.Status.DONE)

    def test_test_builder_validation_and_lock(self):
        self.client.force_login(User.objects.get(username="hr"))
        resp = self.client.post(reverse("test_new"), {
            "title": "Пробный", "pass_percent": 70, "max_attempts": 0,
            "questions_json": '[{"text":"Q","kind":"single","points":1,"choices":[{"text":"a","is_correct":true},{"text":"b","is_correct":true}]}]',
        })
        self.assertEqual(resp.status_code, 200)  # ошибка: два верных в single
        self.assertFalse(Test.objects.filter(title="Пробный").exists())
        resp = self.client.post(reverse("test_new"), {
            "title": "Пробный", "pass_percent": 70, "max_attempts": 0, "is_published": "on",
            "questions_json": '[{"text":"Q","kind":"single","points":1,"choices":[{"text":"a","is_correct":true},{"text":"b","is_correct":false}]}]',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Test.objects.get(title="Пробный").questions.count(), 1)

    def test_profile_tabs_and_material_pages(self):
        welder2 = User.objects.get(username="welder2")
        self.client.force_login(User.objects.get(username="weld_head"))
        for tab in ("assessment", "plan", "readiness"):
            with self.subTest(tab=tab):
                resp = self.client.get(reverse("person_detail", args=[welder2.pk]) + f"?tab={tab}")
                self.assertEqual(resp.status_code, 200)
        plan = self.client.get(reverse("person_detail", args=[welder2.pk]) + "?tab=plan").context["plan"]
        self.assertLessEqual(len(plan["focuses"]), 3)
        self.assertEqual(plan["focuses"][0]["competency"].code, "F-PRD-4")  # наибольший разрыв — сварка
        readiness = self.client.get(reverse("person_detail", args=[welder2.pk]) + "?tab=readiness").context["readiness"]
        self.assertEqual(readiness[0]["position"].name, "Мастер участка")
        self.assertEqual(self.client.get(reverse("competency_material", args=[self.safety.pk])).status_code, 200)

    def test_profile_stats_divergence_and_studied(self):
        welder2 = User.objects.get(username="welder2")
        rows, _ = services.user_profile(welder2)
        stats = services.profile_stats(welder2, rows)
        self.assertGreaterEqual(stats["divergences"], 1)  # самооценка по сварке выше на 2+
        self.assertEqual(stats["studied"], 2)
        self.assertGreater(stats["gap_sum"], 0)

    def test_material_selfcheck_sets_self_level_and_marks_studied(self):
        self.client.force_login(self.op1)
        url = reverse("competency_material", args=[self.safety.pk])
        self.client.post(url, {"action": "selfcheck", "levels": ["1", "2", "4"]})  # 3 не отмечен → самооценка 2
        ec = EmployeeCompetency.objects.get(user=self.op1, competency=self.safety)
        self.assertEqual(ec.self_level, 2)
        from apps.matrix.models import MaterialProgress

        self.assertTrue(MaterialProgress.objects.filter(user=self.op1, competency=self.safety).exists())

    def test_team_overview(self):
        team = User.objects.filter(username__in=["welder1", "welder2", "welder3", "welder4", "op4", "dev3"])
        ov = services.team_overview(team)
        self.assertEqual(ov["headcount"], 6)
        self.assertLess(ov["coverage"], 100)  # у op4 и dev3 нет самооценок
        self.assertTrue(ov["deficits"])
        self.assertEqual(ov["deficits"][0]["competency"].code, "F-PRD-4")
        self.assertTrue(all(r["position"].name for r in ov["readiness"]))

    def test_ratings_and_heatmap_numbers(self):
        rows = services.ratings(User.objects.filter(username__in=["op1", "dev1"]))
        self.assertTrue(all(r["matrix"] is None or 0 <= r["matrix"] <= 100 for r in rows))
        self.client.force_login(User.objects.get(username="ceo"))
        resp = self.client.get("/heatmap/?depth=1")
        names = [r["department"].name for r in resp.context["rows"]]
        self.assertIn("Производство", names)
