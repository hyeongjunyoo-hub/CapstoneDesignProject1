"""실제 키·외부 요청 없이 API 연결과 사람 확인·전송 범위·누적 한도를 시험한다."""

import base64
from copy import deepcopy
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp, ROOT
from concept import ConceptSession
from credentials import Credentials
from openai_client import APIError, OpenAIClient, OpenAIImageTool, http_post
from pipeline import Workflow
from trial import APPROVAL, TrialBudget
from workspace import initialize


def png_fixture():
    # 1024사각형의 단색 시험 바이트. 생물 생성 결과가 아니다.
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1024, 1024, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress((b"\0" + b"\0" * (1024 * 3)) * 1024)) + chunk(b"IEND", b""))


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.model_calls = []
        self.failure = None
        self.answer = {"reply": "모의 제안입니다. 형태와 움직일 부위를 확인하세요.",
                       "draft_prompt": "DEMO ONLY: a substantial gelatinous organism with broad attached fins.",
                       "questions": ["이 형태와 지느러미 방향을 초안으로 삼을까요?"]}
        self.image = png_fixture()
        self.response_status = "completed"

    def __call__(self, endpoint, payload, key, timeout):
        if endpoint.startswith("models/"):
            self.model_calls.append((endpoint, deepcopy(payload), key, timeout))
            if self.failure is not None:
                raise self.failure
            return {"object": "model", "id": endpoint.removeprefix("models/")}, "req_demo_model"
        self.calls.append((endpoint, deepcopy(payload), key, timeout))
        if self.failure is not None:
            raise self.failure
        if endpoint == "responses":
            return {"status": self.response_status, "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps(self.answer, ensure_ascii=False)}]}],
                    "usage": {"input_tokens": 100, "output_tokens": 120, "total_tokens": 220,
                              "api_key": key}}, "req_demo_chat"
        return {"data": [{"b64_json": base64.b64encode(self.image).decode("ascii")}],
                "usage": {"input_tokens": 90, "output_tokens": 1000}}, "req_demo_image"


class OpenAITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "양식").mkdir()
        shutil.copy2(ROOT / "양식/생물_작업기록.md", self.root / "양식/생물_작업기록.md")
        initialize("test_001", root=self.root)
        self.flow = Workflow(self.root / "작업/test_001", mode="demo")
        self.flow.draft("모의 초안: 부드러운 몸통과 넓은 지느러미")
        self.credentials = Credentials({"OPENAI_API_KEY": "sk-fake-private-key-123456"})
        self.budget = TrialBudget(self.root, mode="demo")
        self.transport = FakeTransport()
        self.client = OpenAIClient(self.credentials, self.budget, transport=self.transport)
        self.tool = OpenAIImageTool(self.client)

    def tearDown(self):
        self.temp.cleanup()

    def session(self):
        return ConceptSession(self.flow, self.client)

    def ready(self):
        self.flow.confirm_concept("모의 사용자", "시험 컨셉 확인")
        self.flow.authorize_generation(self.tool.tool_id, 2, "1", "모의 사용자", "외부 과금 없는 시험")

    def test_chat_resume_and_explicit_adoption_preserve_human_gate_and_text_scope(self):
        (self.flow.folder / "reference.png").write_text("REFERENCE_FILE_MUST_NOT_BE_SENT")
        original = self.flow.checked(self.flow.status()["prompt"])
        turn = self.session().ask("넓은 지느러미를 어떻게 움직이면 좋을까?")
        self.assertEqual(self.flow.status()["stage"], "concept_review")
        self.assertNotIn("concept_confirmation", self.flow.status())
        payload = self.transport.calls[0][1]
        self.assertEqual(payload["model"], APPROVAL["chat_model"])
        self.assertFalse(payload["store"])
        self.assertEqual(payload["reasoning"], {"effort": "low"})
        self.assertEqual(payload["service_tier"], "default")
        self.assertNotIn("REFERENCE_FILE_MUST_NOT_BE_SENT", json.dumps(payload))
        self.assertNotIn("tools", payload)
        self.session().ask("몸통은 도톰한 방향으로 제안해 줘")
        self.assertIn(turn["user"], json.dumps(self.transport.calls[1][1], ensure_ascii=False))
        self.session().adopt()
        state = self.flow.status()
        self.assertEqual(state["stage"], "concept_review")
        self.assertEqual(state["revision"], 2)
        self.assertTrue(original.exists())
        self.assertNotIn("generation_permission", state)
        self.assertEqual(state["history"][-1]["details"]["source"]["kind"], "ai_proposal")
        self.assertEqual(self.budget.status()["counts"], {"chat": 2, "image": 0})
        records = "\n".join(p.read_text() for p in self.root.rglob("*.json"))
        self.assertNotIn(self.credentials.api_key(), records)
        self.assertNotIn("api_key", self.budget.path.read_text())

    def test_stale_draft_is_not_adopted_after_manual_change(self):
        self.session().ask("시험 제안")
        self.flow.draft("새로 입력한 컨셉")
        with self.assertRaisesRegex(ValueError, "컨셉이 바뀌었습니다"):
            self.session().adopt()

    def test_image_generation_needs_concept_confirmation_and_preserves_result(self):
        with self.assertRaises(ValueError):
            self.flow.generate(self.tool)
        self.assertEqual(len(self.transport.calls), 0)
        self.ready()
        self.flow.generate(self.tool)
        state = self.flow.status()
        self.assertEqual(state["stage"], "image_review")
        self.assertEqual(self.flow.checked(state["images"][0]).read_bytes(), self.transport.image)
        self.assertNotIn("selected", state)
        self.assertEqual(self.transport.calls[0][0], "images/generations")
        self.assertEqual(self.transport.calls[0][1]["n"], 1)
        self.assertNotIn("response_format", self.transport.calls[0][1])

    def test_global_count_survives_key_replacement_restart_and_new_job(self):
        for _ in range(5):
            self.session().ask("짧은 시험 입력")
        self.credentials.set_key("sk-fake-team-key-123456")
        initialize("test_002", root=self.root)
        other = Workflow(self.root / "작업/test_002", mode="demo")
        restarted = OpenAIClient(self.credentials, TrialBudget(self.root, mode="demo"), transport=self.transport)
        with self.assertRaisesRegex(ValueError, "요청 횟수"):
            ConceptSession(other, restarted).ask("새 작업에서도 한도를 유지하는지 확인")
        self.assertEqual(len(self.transport.calls), 5)
        self.assertEqual(self.budget.status()["counts"]["chat"], 5)

    def test_review_is_required_but_new_image_policy_removes_dollar_block(self):
        identifier = self.budget.reserve("chat", "0.99", "fixture", "test-hash")
        self.budget.finish(identifier, status="needs_review", error_code="network")
        with self.assertRaisesRegex(ValueError, "완료·과금"):
            self.tool.preflight("a short prompt")
        self.budget.acknowledge("모의 사용자", "실제 요청 없는 모의 사용 내역 확인")
        self.tool.preflight("a short prompt")
        self.assertEqual(len(self.transport.calls), 0)
        self.assertEqual(self.budget.status()["reserved_usd"], "0.990000")

    def test_transport_failure_is_single_call_redacted_and_requires_human_review(self):
        self.transport.failure = RuntimeError("SECRET_REQUEST_BODY " + self.credentials.api_key())
        with self.assertRaises(APIError) as caught:
            self.session().ask("모의 오류 시험")
        self.assertNotIn("SECRET", str(caught.exception))
        with self.assertRaisesRegex(ValueError, "완료·과금"):
            self.session().ask("자동 재시도가 아님")
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.budget.status()["counts"]["chat"], 1)
        records = "\n".join(p.read_text() for p in self.root.rglob("*.json"))
        self.assertNotIn(self.credentials.api_key(), records)
        self.assertNotIn("SECRET_REQUEST_BODY", records)

    def test_interruption_remains_pending_and_cannot_silently_repeat(self):
        self.transport.failure = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.session().ask("중단 시험")
        self.assertEqual(self.budget.status()["counts"]["chat"], 1)
        self.assertTrue(self.budget.status()["pending"])
        self.transport.failure = None
        with self.assertRaisesRegex(ValueError, "완료·과금"):
            self.session().ask("중단 후 새 요청")
        self.assertEqual(len(self.transport.calls), 1)

    def test_malformed_or_incomplete_answer_is_not_used_as_approved_concept(self):
        self.transport.answer = {"automatically_approved": True}
        with self.assertRaises(APIError):
            self.session().ask("잘못된 응답")
        self.assertEqual(self.session().load()["turns"][-1]["status"], "failed")
        self.transport.response_status = "incomplete"
        with self.assertRaisesRegex(APIError, "완성되지"):
            self.session().ask("중간 응답")
        self.assertNotIn("concept_confirmation", self.flow.status())
        self.assertEqual(len(self.transport.calls), 2)

    def test_secret_and_oversized_input_are_blocked_before_storage_and_request(self):
        for text in [self.credentials.api_key(), "x" * 35000]:
            with self.assertRaises(ValueError):
                self.session().ask(text)
        self.assertFalse(self.session().path.exists())
        self.assertEqual(len(self.transport.calls), 0)

    def test_wrong_models_and_file_scope_are_blocked(self):
        payload = self.tool.payload("fixture")
        for change in [{"model": "unapproved-model"}, {"n": 2}, {"size": "1536x1024"}, {"image": "data:image/png;base64,..."}]:
            with self.assertRaises(ValueError):
                self.client.prepare("image", {**payload, **change})
        self.assertEqual(len(self.transport.calls), 0)
        with self.assertRaises(ValueError):
            OpenAIClient(self.credentials, TrialBudget(self.root), transport=self.transport)

    def test_invalid_image_is_not_saved_or_automatically_repeated(self):
        self.ready()
        self.transport.image = b"invalid PNG bytes"
        with self.assertRaisesRegex(RuntimeError, "PNG"):
            self.flow.generate(self.tool)
        self.assertEqual(self.flow.status()["images"], [])
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.budget.status()["counts"]["image"], 1)

    def test_image_count_survives_revisions_without_old_two_call_block(self):
        self.ready()
        self.flow.generate(self.tool)
        first = self.flow.checked(self.flow.status()["images"][0])
        self.flow.draft("다른 모의 초안")
        self.ready()
        self.flow.generate(self.tool)
        second = self.flow.checked(self.flow.status()["images"][0])
        self.flow.draft("세 번째 모의 초안")
        self.ready()
        self.flow.generate(self.tool)
        self.assertEqual(len(self.transport.calls), 3)
        self.assertEqual(self.budget.status()["counts"]["image"], 3)
        self.assertEqual(first.read_bytes(), self.transport.image)
        self.assertEqual(second.read_bytes(), self.transport.image)

    def test_console_chat_adopt_confirm_generate_and_reopen_offline(self):
        answers = iter(["2", "test_001", "1", "도톰한 몸통과 넓은 지느러미를 제안해 줘", "/돌아가기",
                        "6", "6", "확인", "2", "1", "확인", "모의 사용자", "확인", "0", "0"])
        output = []
        app = ConsoleApp(root=self.root, read=lambda _: next(answers), write=output.append,
                         mode="demo", credentials=self.credentials, api_client=self.client, simple_ui=False)
        app.run()
        self.assertEqual(self.flow.status()["stage"], "image_review")
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.budget.status()["counts"], {"chat": 1, "image": 1})
        self.assertIn("후보 이미지:", "\n".join(output))
        self.assertNotIn("sk-fake-private", "\n".join(output))
        self.assertNotIn("선택 이유", "\n".join(output))
        self.assertNotIn("팀 의견", "\n".join(output))

    def test_http_auth_error_is_safe_and_single_request(self):
        class FailingOpener:
            calls = 0

            def open(self, request, timeout):
                self.calls += 1
                raise urllib.error.HTTPError(request.full_url, 401, "secret body must not print", {}, None)

        opener = FailingOpener()
        with patch("openai_client.urllib.request.build_opener", return_value=opener):
            with self.assertRaises(APIError) as caught:
                http_post("responses", {"input": "fixture"}, self.credentials.api_key(), 120)
        self.assertEqual(opener.calls, 1)
        self.assertIn("401", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))

    def test_http_success_uses_fixed_endpoint_and_bearer_without_extra_requests(self):
        import io
        response = io.BytesIO(b'{"status":"completed","output":[]}')
        response.headers = {"x-request-id": "req_fixture"}

        class Opener:
            def open(inner, request, timeout):
                self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
                self.assertEqual(request.get_header("Authorization"), "Bearer " + self.credentials.api_key())
                self.assertEqual(json.loads(request.data), {"input": "fixture"})
                self.assertEqual(timeout, 120)
                return response

        with patch("openai_client.urllib.request.build_opener", return_value=Opener()):
            result, request_id = http_post("responses", {"input": "fixture"}, self.credentials.api_key(), 120)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(request_id, "req_fixture")


if __name__ == "__main__":
    unittest.main()
