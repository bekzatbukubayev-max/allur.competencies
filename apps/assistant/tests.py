from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.assistant import services
from apps.assistant.models import AIDraft
from apps.core.models import Position, User
from apps.matrix.models import Competency, Milestone, Requirement
from apps.testing.models import Test

COMPETENCY_MODEL = {
    "summary": "Профиль технолога.",
    "clusters": [
        {"name": "Производство", "description": "", "competencies": [
            {"name": "Бережливое производство (Lean)", "description": "", "required_level": 3, "reuse_existing": True,
             "levels": [{"level": 1, "description": "x"}]},
            {"name": "Технология сварки алюминия", "description": "Новая", "required_level": 2, "reuse_existing": False,
             "levels": [{"level": i, "description": f"ур {i}"} for i in range(1, 5)]},
        ]},
    ],
}
TEST_PAYLOAD = {
    "title": "ИИ-тест", "description": "d",
    "questions": [
        {"text": "Q1", "kind": "single", "choices": [{"text": "a", "is_correct": True}, {"text": "b", "is_correct": False}]},
        {"text": "Q2", "kind": "text", "choices": []},
    ],
}


class AssistantFlowTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        self.hr = User.objects.get(username="hr")
        self.client.force_login(self.hr)

    def test_competency_model_draft_and_apply(self):
        with mock.patch.object(services, "_call", return_value=COMPETENCY_MODEL):
            resp = self.client.post(reverse("assistant_competency_model"), {"position_name": "Технолог", "description": "x"})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.COMPETENCY_MODEL)
        self.assertRedirects(resp, reverse("assistant_draft", args=[draft.pk]))
        self.assertEqual(self.client.get(reverse("assistant_draft", args=[draft.pk])).status_code, 200)
        before = Competency.objects.count()
        self.client.post(reverse("assistant_apply", args=[draft.pk]), {
            "pick": ["0-0", "0-1"], "lvl_0-1": "3", "new_position": "Технолог",
        })
        self.assertEqual(Competency.objects.count(), before + 1)  # Lean переиспользован, добавлена одна новая
        pos = Position.objects.get(name="Технолог")
        self.assertEqual(Requirement.objects.get(position=pos, competency__name="Технология сварки алюминия").required_level, 3)

    def test_test_draft_creates_unpublished_test(self):
        comp = Competency.objects.get(code="F-PRD-1")
        with mock.patch.object(services, "_call", return_value=TEST_PAYLOAD):
            self.client.post(reverse("assistant_test"), {"competency": comp.pk, "level": 2, "n_questions": 5})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.TEST)
        self.client.post(reverse("assistant_apply", args=[draft.pk]))
        test = Test.objects.get(title="ИИ-тест")
        self.assertFalse(test.is_published)
        self.assertEqual(test.questions.count(), 2)

    def test_dev_plan_creates_milestones(self):
        self.client.force_login(User.objects.get(username="weld_head"))
        welder = User.objects.get(username="welder2")
        weld = Competency.objects.get(code="F-PRD-4")
        payload = {"summary": "s", "milestones": [
            {"title": "Веха ИИ", "description": "d", "competency": weld.name, "target_level": 2, "weeks": 4}]}
        with mock.patch.object(services, "_call", return_value=payload):
            self.client.post(reverse("assistant_dev_plan"), {"user": welder.pk, "horizon": 6})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.DEV_PLAN)
        self.client.post(reverse("assistant_apply", args=[draft.pk]), {"pick": ["0"]})
        self.assertTrue(Milestone.objects.filter(user=welder, title="Веха ИИ", competency=weld).exists())

    def test_missing_credentials_shows_message(self):
        with mock.patch.object(services, "_call", side_effect=services.AssistantError("Claude API не настроен.")):
            resp = self.client.post(reverse("assistant_test"), {"competency": Competency.objects.get(code="F-PRD-1").pk, "level": 2},
                                    follow=True)
        self.assertContains(resp, "Claude API не настроен.")
        self.assertFalse(AIDraft.objects.exists())

    def test_schemas_are_strict(self):
        def walk(s):
            if s.get("type") == "object":
                self.assertIs(s["additionalProperties"], False)
                self.assertEqual(set(s["required"]), set(s["properties"]))
                for v in s["properties"].values():
                    walk(v)
            if s.get("type") == "array":
                walk(s["items"])
        for schema in (services.COMPETENCY_MODEL_SCHEMA, services.TEST_SCHEMA, services.dev_plan_schema(["A"])):
            walk(schema)
