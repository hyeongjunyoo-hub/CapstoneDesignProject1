"""실제 키·요청 없이 3D 입력 이미지·과금 기록·메뉴 흐름을 확인한다."""

from copy import deepcopy
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from modeling import MODELING_POLICY, ModelingImageTool, SHAPE_PROMPT, generate_modeling_input, inspect_alpha
from openai_client import APIError, OpenAIClient, OpenAIImageTool
from pipeline import Workflow, human_record
from trial import IMAGE_POLICY, TrialBudget
from test_openai import FakeTransport, png_fixture


def alpha_fixture(alpha_mode="mixed", vertical_filter=False):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    background = b"\x80\x80\x80\0" * 1024
    subject = b"\x80\x80\x80\0" * 256 + b"\x80\x80\x80\xff" * 512 + b"\x80\x80\x80\0" * 256
    previous = None
    rows = []
    for y in range(1024):
        if alpha_mode == "mixed":
            row = subject if 256 <= y < 768 else background
        else:
            row = bytes((128, 128, 128, 255 if alpha_mode == "opaque" else 0)) * 1024
        rows.append((b"\2" + b"\0" * len(row)) if vertical_filter and row == previous else (b"\0" + row))
        previous = row
    raster = b"".join(rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1024, 1024, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raster)) + chunk(b"IEND", b""))


class ModelingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        folder = self.root / "작업/demo_job"
        folder.mkdir(parents=True)
        self.flow = Workflow(folder, mode="demo")
        self.flow.draft("DEMO: original colored jelly concept")
        self.flow.confirm_concept("모의 사용자", "원본 컨셉 확인")
        self.credentials = Credentials({"OPENAI_API_KEY": "sk-fake-modeling-test-key"})
        self.budget = TrialBudget(self.root, mode="demo")
        self.transport = FakeTransport()
        self.client = OpenAIClient(self.credentials, self.budget, transport=self.transport)
        art_tool = OpenAIImageTool(self.client)
        self.flow.authorize_generation(art_tool.tool_id, 2, "1", "모의 사용자", "가짜 생성 시험")
        self.flow.generate(art_tool)
        self.source = self.flow.status()["images"][0]
        self.original = self.flow.checked(self.source).read_bytes()
        self.record = human_record("모의 사용자", "원본 1장으로 회색·흰배경 3D 입력 요청")
        self.transport.image = png_fixture()
        self.output = []

    def tearDown(self):
        self.temp.cleanup()

    def tool(self):
        return ModelingImageTool(self.client, self.flow, self.source, self.record)

    def test_shape_edit_preserves_concept_original_and_never_auto_selects(self):
        before = self.flow.status()
        result = generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        after = self.flow.status()
        self.assertEqual(after["stage"], "image_review")
        self.assertEqual(after["prompt"], before["prompt"])
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["concept_confirmation"], before["concept_confirmation"])
        self.assertEqual(self.flow.checked(self.source).read_bytes(), self.original)
        self.assertNotIn("selected", after)
        self.assertEqual(len(after["images"]), 2)
        self.assertTrue(result["path"].startswith("3D입력_원본/"))
        self.assertEqual(result["requested_background"], "opaque")
        self.assertEqual(result["output_policy"], MODELING_POLICY)
        self.assertEqual(result["background_check"]["status"], "human_review_required")
        self.assertNotIn("alpha_check", result)
        endpoint, payload, _, _ = self.transport.calls[-1]
        self.assertEqual(endpoint, "images/edits")
        self.assertEqual(payload["background"], "opaque")
        self.assertEqual(payload["n"], 1)
        self.assertEqual(payload["model"], "gpt-image-2")
        self.assertEqual(len(payload["images"]), 1)
        self.assertIn("OPAQUE, neutral gray", payload["prompt"])
        self.assertIn("SOLID PURE WHITE", payload["prompt"])
        self.assertEqual(self.budget.status()["counts"]["image"], 2)
        self.assertEqual(self.budget.status()["calls"][-1]["policy"], IMAGE_POLICY)
        records = "\n".join(p.read_text() for p in self.root.rglob("*.json"))
        self.assertNotIn(self.credentials.api_key(), records)
        self.assertNotIn("data:image", records)

    def test_third_image_and_cost_above_one_dollar_keep_all_history(self):
        generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        status = self.budget.status()
        self.assertEqual(status["counts"]["image"], 3)
        self.assertGreater(float(status["reserved_usd"]), 1)
        self.assertEqual(len(self.flow.status()["images"]), 3)
        restarted = TrialBudget(self.root, mode="demo")
        self.assertEqual(restarted.status(), status)
        self.client.credentials.set_key("sk-fake-replacement-model-key")
        self.tool().preflight(SHAPE_PROMPT)
        self.assertEqual(restarted.status(), status)

    def test_white_background_request_needs_human_review_and_no_alpha_channel(self):
        self.transport.image = png_fixture()
        result = generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        self.assertEqual(result["background_check"]["status"], "human_review_required")
        self.assertTrue(self.flow.checked(result).exists())
        self.flow.select_image(1, "모의 사용자", "흰 배경과 형태를 직접 확인한 모의 선택")
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.flow.status()["selected"], result)

    def test_legacy_unverified_transparent_candidate_is_not_silently_treated_as_white(self):
        result = generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        # 임시 모의 작업에서 이전 버전의 후보 스키마를 재현한다.
        with self.flow.edit() as state:
            old = dict(result)
            for key in ("requested_background", "output_policy", "background_check"):
                old.pop(key)
            old["alpha_check"] = {"status": "unverified"}
            state["images"][1] = old
            self.flow.save(state, "demo_legacy_candidate")
        with self.assertRaisesRegex(ValueError, "투명 배경"):
            self.flow.select_image(1, "모의 사용자", "기존 미확인 결과 차단 시험")
        self.assertNotIn("selected", self.flow.status())

    def test_human_can_select_white_shape_without_overwriting_art(self):
        result = generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        self.flow.select_image(1, "모의 사용자", "회색 형태를 확인하고 3D용으로 선택")
        self.assertEqual(self.flow.status()["selected"], result)
        self.assertEqual(self.flow.status()["stage"], "external_3d")
        self.assertEqual(self.flow.checked(self.source).read_bytes(), self.original)

    def test_alpha_checks_actual_pixels_including_filtered_rows(self):
        for filtered in (False, True):
            result = inspect_alpha(alpha_fixture(vertical_filter=filtered))
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["transparent_pixels"], 1024 * 1024 - 512 * 512)
            self.assertEqual(result["opaque_pixels"], 512 * 512)
            self.assertTrue(result["transparent_border"])
        for mode in ("opaque", "transparent"):
            self.assertEqual(inspect_alpha(alpha_fixture(mode))["status"], "unverified")
        self.assertEqual(inspect_alpha(png_fixture())["status"], "unverified")

    def test_source_tampering_stops_before_new_request(self):
        self.flow.checked(self.source).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "변경"):
            self.tool()
        self.assertEqual(len(self.transport.calls), 1)

    def test_scope_and_human_record_mismatch_are_blocked(self):
        other_record = human_record("다른 모의 사용자", "다른 확인")
        with self.assertRaisesRegex(ValueError, "전송 범위"):
            generate_modeling_input(self.flow, self.tool(), self.source, other_record)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertNotIn("modeling_attempts", self.flow.status())

    def test_single_failure_preserves_source_and_blocks_unreviewed_repeat(self):
        self.transport.failure = APIError("http_401", "가짜 인증 실패")
        with self.assertRaises(RuntimeError):
            generate_modeling_input(self.flow, self.tool(), self.source, self.record)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.flow.status()["stage"], "image_review")
        self.assertEqual(self.flow.status()["modeling_attempts"][-1]["status"], "failed")
        self.assertEqual(self.flow.checked(self.source).read_bytes(), self.original)
        with self.assertRaisesRegex(ValueError, "완료·과금"):
            self.tool().preflight(SHAPE_PROMPT)
        self.assertEqual(len(self.transport.calls), 2)

    def test_cancel_leaves_state_budget_and_sources_unchanged(self):
        before = (self.flow.control / "state.json").read_bytes()
        budget_before = self.budget.path.read_bytes()
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: "", write=self.output.append,
                         credentials=self.credentials, api_client=self.client)
        app.modeling_image(self.flow)
        self.assertEqual((self.flow.control / "state.json").read_bytes(), before)
        self.assertEqual(self.budget.path.read_bytes(), budget_before)
        self.assertEqual(len(self.transport.model_calls), 0)
        self.assertEqual(len(self.transport.calls), 1)

    def test_console_shape_flow_has_one_explicit_request(self):
        answers = iter(["확인", "모의 사용자"])
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=self.output.append,
                         credentials=self.credentials, api_client=self.client)
        app.modeling_image(self.flow)
        self.assertEqual(len(self.transport.model_calls), 1)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertIn("Remove Background로 배경 제거", "\n".join(self.output))
        self.assertNotIn("실제 투명·불투명 알파 픽셀을 확인", "\n".join(self.output))

    def test_legacy_per_job_limit_can_change_without_resetting_old_evidence(self):
        before = deepcopy(self.flow.status())
        self.flow.remove_generation_limits("이기욱", IMAGE_POLICY["evidence"])
        after = self.flow.status()
        self.assertIsNone(after["generation_permission"]["max_attempts"])
        self.assertIsNone(after["generation_permission"]["budget_usd"])
        self.assertEqual(after["images"], before["images"])
        self.assertEqual(after["attempts"], before["attempts"])
        event = after["history"][-1]
        self.assertEqual(event["details"]["previous"], before["generation_permission"])
        self.flow.retry_generation("모의 사용자", "추가 1회 확인")
        self.flow.generate(OpenAIImageTool(self.client))
        self.flow.retry_generation("모의 사용자", "세 번째 1회 확인")
        self.flow.generate(OpenAIImageTool(self.client))
        self.assertEqual(len(self.flow.status()["attempts"]), 3)

    def test_primary_menu_shows_only_six_actions_and_routes_low_numbers(self):
        for number, method in (("1", "chat"), ("2", "image_menu"), ("3", "select_image"),
                               ("4", "receive_model"), ("5", "export_material"), ("6", "settings_menu")):
            answers = iter([number, "0"])
            output = []
            app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=output.append)
            with patch.object(app, method) as action:
                app.work_menu(self.flow)
            action.assert_called_once_with(self.flow)
            self.assertIn("1 AI와 대화  2 이미지 만들기  3 이미지 선택·Meshy 요청문", "\n".join(output))
            self.assertNotIn("17 언리얼", "\n".join(output))


if __name__ == "__main__":
    unittest.main()
