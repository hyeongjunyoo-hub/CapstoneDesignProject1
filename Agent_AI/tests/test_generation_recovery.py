"""실패 후 컨셉 재확인 오류와 메뉴 안내를 가짜 API로 재현한다."""

from pathlib import Path
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from openai_client import APIError, OpenAIClient, OpenAIImageTool, http_get_image_model
from pipeline import Workflow
from test_openai import FakeTransport
from trial import TrialBudget


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        folder = self.root / "demo_job"
        folder.mkdir()
        self.flow = Workflow(folder, mode="demo")
        self.flow.draft("실제 생물 제작이 아닌 모의 실패 복구 시험")
        self.flow.confirm_concept("모의 검토자", "모의 컨셉 확인")
        self.credentials = Credentials({"OPENAI_API_KEY": "sk-fake-recovery-fixture-key"})
        self.budget = TrialBudget(self.root, mode="demo")
        self.transport = FakeTransport()
        self.client = OpenAIClient(self.credentials, self.budget, transport=self.transport)
        self.tool = OpenAIImageTool(self.client, self.flow)
        self.flow.authorize_generation(self.tool.tool_id, 2, "1", "모의 검토자", "외부 호출 없는 시험")
        self.transport.failure = APIError("http_401", "모의 인증 실패")
        with self.assertRaises(RuntimeError):
            self.flow.generate(self.tool)
        self.output = []
        self.app = ConsoleApp(root=self.root, mode="demo", credentials=self.credentials, api_client=self.client,
                              read=lambda _: self.fail("이미 확인된 상태에서 입력을 다시 물으면 안 됩니다."), write=self.output.append)

    def tearDown(self):
        self.temp.cleanup()

    def test_confirm_after_failure_is_read_only_and_guides_to_api_submenu(self):
        state_before = (self.flow.control / "state.json").read_bytes()
        budget_before = self.budget.path.read_bytes()
        self.app.confirm_concept(self.flow)
        self.assertEqual((self.flow.control / "state.json").read_bytes(), state_before)
        self.assertEqual(self.budget.path.read_bytes(), budget_before)
        message = "\n".join(self.output)
        self.assertIn("이미 컨셉 확인", message)
        self.assertIn("6 ‘설정·기록’ → 1 ‘API 설정’ → 4", message)
        self.assertEqual(len(self.transport.calls), 1)

    def test_generation_cancelled_at_inline_review_keeps_state_and_makes_no_request(self):
        state_before = (self.flow.control / "state.json").read_bytes()
        self.app.read = lambda _: ""
        self.app.generate(self.flow)
        self.assertEqual((self.flow.control / "state.json").read_bytes(), state_before)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.budget.status()["counts"]["image"], 1)
        self.assertIn("401", "\n".join(self.output))

    def test_inline_review_and_generation_complete_in_one_action_with_one_human_record(self):
        confirmed = self.flow.status()["concept_confirmation"]
        self.transport.failure = None
        answers = iter(["확인", "모의 검토자", "확인"])
        self.app.read = lambda _: next(answers)
        self.app.generate(self.flow)
        self.assertEqual(self.flow.status()["stage"], "image_review")
        self.assertEqual(self.flow.status()["concept_confirmation"], confirmed)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.budget.status()["counts"]["image"], 2)
        self.assertFalse(self.budget.status()["pending"])
        self.assertEqual(self.budget.status()["calls"][0]["human_review"]["actor"], "모의 검토자")
        self.assertIn("사용 내역 확인 완료를 선택", self.budget.status()["calls"][0]["human_review"]["evidence"])

    def test_inline_review_without_final_generation_confirmation_sends_no_request(self):
        answers = iter(["확인", "모의 검토자", ""])
        self.app.read = lambda _: next(answers)
        self.app.generate(self.flow)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertFalse(self.budget.status()["pending"])
        self.assertEqual(self.budget.status()["counts"]["image"], 1)
        self.assertEqual(self.flow.status()["stage"], "generation_ready")

    def test_missing_operator_name_does_not_clear_review_or_send_request(self):
        answers = iter(["확인", ""])
        self.app.read = lambda _: next(answers)
        with self.assertRaises(ValueError):
            self.app.generate(self.flow)
        self.assertTrue(self.budget.status()["pending"])
        self.assertEqual(self.flow.status()["stage"], "generation_failed")
        self.assertEqual(len(self.transport.calls), 1)

    def test_bad_key_stops_before_second_image_attempt_and_budget_reservation(self):
        self.budget.acknowledge("모의 검토자", "모의 이전 요청 상태 확인")
        answers = iter(["확인", "모의 검토자", "확인"])
        self.app.read = lambda _: next(answers)
        with self.assertRaises(APIError):
            self.app.generate(self.flow)
        self.assertEqual(len(self.transport.model_calls), 1)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(len(self.flow.status()["attempts"]), 1)
        self.assertEqual(self.budget.status()["counts"]["image"], 1)
        self.assertFalse(self.credentials.verified)

    def test_model_read_sends_no_design_payload_and_does_not_change_budget(self):
        before = self.budget.path.read_bytes()
        self.transport.failure = None
        checked = self.client.check_image_access()
        self.assertEqual(checked["generation"], "not_requested")
        self.assertEqual(self.transport.model_calls[0][1], {})
        self.assertEqual(self.budget.path.read_bytes(), before)
        original = self.client.transport
        self.client.transport = lambda *args: ({"object": "model", "id": "wrong_model"}, "req_fixture")
        with self.assertRaises(APIError):
            self.client.check_image_access()
        self.client.transport = original
        self.assertEqual(self.budget.path.read_bytes(), before)

    def test_model_http_get_has_no_body_and_auth_error_never_exposes_key_or_error_body(self):
        captured = []
        class Opener:
            def open(inner, request, timeout):
                captured.append(request)
                return io.BytesIO(json.dumps({"object": "model", "id": "gpt-image-2"}).encode())
        with patch("openai_client.urllib.request.build_opener", return_value=Opener()):
            self.assertEqual(http_get_image_model("gpt-image-2", "FAKE_MODEL_CHECK_KEY")["id"], "gpt-image-2")
        self.assertEqual(captured[0].get_method(), "GET")
        self.assertEqual(captured[0].full_url, "https://api.openai.com/v1/models/gpt-image-2")
        self.assertIsNone(captured[0].data)
        self.assertEqual(captured[0].get_header("Authorization"), "Bearer FAKE_MODEL_CHECK_KEY")
        class Denied:
            def open(inner, request, timeout):
                raise urllib.error.HTTPError(request.full_url, 401, "PRIVATE_ERROR_BODY", {}, None)
        with patch("openai_client.urllib.request.build_opener", return_value=Denied()):
            with self.assertRaises(APIError) as error:
                http_get_image_model("gpt-image-2", "FAKE_MODEL_CHECK_KEY")
        self.assertNotIn("PRIVATE_ERROR_BODY", str(error.exception))
        self.assertNotIn("FAKE_MODEL_CHECK_KEY", str(error.exception))

    def test_explicit_review_then_generation_resumes_without_reconfirming_concept(self):
        confirmed = self.flow.status()["concept_confirmation"]
        first_attempt = self.flow.status()["attempts"][0]
        self.budget.acknowledge("모의 검토자", "모의 서버 요청 상태 확인")
        self.transport.failure = None
        answers = iter(["확인", "모의 검토자", "확인"])
        self.app.read = lambda _: next(answers)
        self.app.generate(self.flow)
        after = self.flow.status()
        self.assertEqual(after["stage"], "image_review")
        self.assertEqual(after["concept_confirmation"], confirmed)
        self.assertEqual(after["attempts"][0], first_attempt)
        self.assertEqual(len(after["images"]), 1)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.budget.status()["counts"]["image"], 2)

    def test_already_confirmed_setup_does_not_repeat_human_input(self):
        self.flow.draft("새로운 모의 지시문")
        self.flow.confirm_concept("모의 검토자", "새 모의 컨셉 확인")
        before = (self.flow.control / "state.json").read_bytes()
        self.app.confirm_concept(self.flow)
        self.assertEqual((self.flow.control / "state.json").read_bytes(), before)
        self.assertIn("2 ‘이미지 만들기’", "\n".join(self.output))

    def test_empty_draft_does_not_ask_human_or_create_confirmation(self):
        folder = self.root / "empty_demo"
        folder.mkdir()
        flow = Workflow(folder, mode="demo")
        self.app.confirm_concept(flow)
        self.assertNotIn("concept_confirmation", flow.status())
        self.assertFalse((flow.control / "state.json").exists())
        self.assertIn("초안을 먼저 저장", "\n".join(self.output))

    def test_tampered_confirmed_prompt_is_not_claimed_to_be_valid(self):
        state = self.flow.status()
        self.flow.checked(state["prompt"]).write_text("변경된 모의 파일")
        with self.assertRaises(ValueError):
            self.app.confirm_concept(self.flow)
        self.assertEqual(len(self.transport.calls), 1)


if __name__ == "__main__":
    unittest.main()
