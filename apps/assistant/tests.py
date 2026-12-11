import io
import json
import urllib.error
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.assistant import services
from apps.assistant.models import AIDraft
from apps.core.models import Position, User
from apps.matrix.models import Competency, Milestone, Requirement
from apps.testing.models import Test

COMPETENCY_MODEL = {
    "summary": "Профиль специалиста по электромобилям.",
    "clusters": [
        {"name": "Корпоративные компетенции", "description": "", "competencies": [
            {"name": "Командная работа", "description": "", "required_level": 3, "reuse_existing": True,
             "levels": [{"level": 1, "description": "x"}]},
            {"name": "Диагностика электромобилей", "description": "Новая", "required_level": 2, "reuse_existing": False,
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
            resp = self.client.post(reverse("assistant_competency_model"), {"position_name": "Специалист по электромобилям", "description": "x"})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.COMPETENCY_MODEL)
        self.assertRedirects(resp, reverse("assistant_draft", args=[draft.pk]))
        self.assertEqual(self.client.get(reverse("assistant_draft", args=[draft.pk])).status_code, 200)
        before = Competency.objects.count()
        self.client.post(reverse("assistant_apply", args=[draft.pk]), {
            "pick": ["0-0", "0-1"], "lvl_0-1": "3", "new_position": "Специалист по электромобилям",
        })
        self.assertEqual(Competency.objects.count(), before + 1)  # «Командная работа» переиспользована, добавлена одна новая
        pos = Position.objects.get(name="Специалист по электромобилям")
        self.assertEqual(Requirement.objects.get(position=pos, competency__name="Диагностика электромобилей").required_level, 3)

    def test_test_draft_creates_unpublished_test(self):
        comp = Competency.objects.get(code="C1")
        with mock.patch.object(services, "_call", return_value=TEST_PAYLOAD):
            self.client.post(reverse("assistant_test"), {"competency": comp.pk, "level": 2, "n_questions": 5})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.TEST)
        self.client.post(reverse("assistant_apply", args=[draft.pk]))
        test = Test.objects.get(title="ИИ-тест")
        self.assertFalse(test.is_published)
        self.assertEqual(test.questions.count(), 2)

    def test_dev_plan_creates_milestones(self):
        self.client.force_login(User.objects.get(username="service_head"))
        mech = User.objects.get(username="mech1")
        growth = Competency.objects.get(code="C4")
        payload = {"summary": "s", "milestones": [
            {"title": "Веха ИИ", "description": "d", "competency": growth.name, "target_level": 2, "weeks": 4}]}
        with mock.patch.object(services, "_call", return_value=payload):
            self.client.post(reverse("assistant_dev_plan"), {"user": mech.pk, "horizon": 6})
        draft = AIDraft.objects.get(kind=AIDraft.Kind.DEV_PLAN)
        self.client.post(reverse("assistant_apply", args=[draft.pk]), {"pick": ["0"]})
        self.assertTrue(Milestone.objects.filter(user=mech, title="Веха ИИ", competency=growth).exists())

    def test_missing_credentials_shows_message(self):
        with mock.patch.object(services, "_call", side_effect=services.AssistantError("Claude API не настроен.")):
            resp = self.client.post(reverse("assistant_test"), {"competency": Competency.objects.get(code="C1").pk, "level": 2},
                                    follow=True)
        self.assertContains(resp, "Claude API не настроен.")
        self.assertFalse(AIDraft.objects.exists())

    def test_coerce_fixes_types_and_enums(self):
        schema = services.dev_plan_schema(["Дисциплина"])
        out = services._coerce(schema, {"summary": "s", "extra": 1, "milestones": [
            {"title": "t", "competency": "дисциплина", "target_level": "3", "activity": 50, "weeks": 5.0}]})
        self.assertNotIn("extra", out)
        m = out["milestones"][0]
        self.assertEqual((m["competency"], m["target_level"], m["weeks"]), ("Дисциплина", 3, 4))
        self.assertIn(m["activity"], (70, 20, 10))
        self.assertEqual(m["evidence"], "")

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


def _http_response(payload):
    resp = mock.MagicMock()
    resp.__enter__.return_value = io.BytesIO(json.dumps(payload).encode())
    return resp


def _http_error(code, message):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(json.dumps({"error": {"message": message}}).encode()))


@override_settings(AI_PROVIDER="gemini", GEMINI_API_KEY="test-key", GEMINI_MODEL="m1", GEMINI_FALLBACK_MODEL="m2")
class GeminiProviderTest(TestCase):
    OK = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
        {"text": "размышление", "thought": True}, {"text": json.dumps(TEST_PAYLOAD)}]}}]}

    def test_success_sends_schema_and_parses_json(self):
        with mock.patch("urllib.request.urlopen", return_value=_http_response(self.OK)) as urlopen:
            out = services._call("prompt", services.TEST_SCHEMA)
        self.assertEqual(out["title"], "ИИ-тест")
        req = urlopen.call_args[0][0]
        self.assertIn("/models/m1:generateContent", req.full_url)
        self.assertEqual(req.get_header("X-goog-api-key"), "test-key")
        body = json.loads(req.data)
        self.assertEqual(body["generationConfig"]["responseJsonSchema"], services.TEST_SCHEMA)

    def test_overload_retries_then_falls_back_to_second_model(self):
        calls = [_http_error(503, "overloaded")] * 3 + [_http_response(self.OK)]
        with mock.patch("urllib.request.urlopen", side_effect=calls) as urlopen, mock.patch("time.sleep"):
            out = services._call("prompt", services.TEST_SCHEMA)
        self.assertEqual(out["title"], "ИИ-тест")
        self.assertIn("/models/m2:", urlopen.call_args[0][0].full_url)

    def test_invalid_key_message(self):
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(400, "API key not valid.")):
            with self.assertRaisesMessage(services.AssistantError, "GEMINI_API_KEY"):
                services._call("prompt", services.TEST_SCHEMA)

    @override_settings(GEMINI_API_KEY="")
    def test_missing_key_message(self):
        with self.assertRaisesMessage(services.AssistantError, "GEMINI_API_KEY"):
            services._call("prompt", services.TEST_SCHEMA)
