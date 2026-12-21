"""사용자 입력·저장·취소·이어하기 시험. 실제 후보나 외부 서비스는 쓰지 않는다."""

from pathlib import Path
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp, ROOT
from credentials import Credentials
from pipeline import Workflow
from meshy_request import save_meshy_request


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "양식").mkdir()
        shutil.copy2(ROOT / "양식/생물_작업기록.md", self.root / "양식/생물_작업기록.md")
        self.output = []

    def tearDown(self):
        self.temp.cleanup()

    def run_app(self, answers):
        iterator = iter(answers)

        def read(question):
            self.output.append(question)
            try:
                return next(iterator)
            except StopIteration:
                raise EOFError from None

        # 기존 고급 메뉴의 회귀 시험. 새 기본 제작 화면은 test_simple_workflow에서 시험한다.
        ConsoleApp(root=self.root, read=read, write=self.output.append, mode="demo", simple_ui=False).run()

    def flow(self):
        return Workflow(self.root / "작업/test_001", mode="demo")

    def external_model_flow(self, identifier):
        folder = self.root / identifier
        folder.mkdir()
        flow = Workflow(folder, mode="demo")

        class FixtureImageTool:
            mode = "demo"
            tool_id = "fixture-image"

            def generate(self, *, prompt, output_dir):
                path = output_dir / "fixture.png"
                path.write_bytes(b"offline fixture, not an actual concept image")
                return [path]

        tool = FixtureImageTool()
        flow.draft("등록 입력 시험용 초안")
        flow.confirm_concept("모의 사용자", "오프라인 시험")
        flow.authorize_generation(tool.tool_id, 1, "1", "모의 사용자", "실제 호출 없는 시험")
        flow.generate(tool)
        flow.select_image(0, "모의 사용자", "모의 이미지 선택")
        return flow

    def test_model_registration_accepts_pasted_paths_and_preserves_files(self):
        source = self.root / "download area"
        source.mkdir()
        model = source / "생물's (1).fbx"
        model.write_bytes(b"offline FBX fixture")
        texture = source / "textures" / "무늬 (1).png"
        texture.parent.mkdir()
        texture.write_bytes(b"offline texture fixture")
        formats = [lambda s: s, shlex.quote,
                   lambda s: '"' + s + '"',
                   lambda s: re.sub(r"([ ()'])", r"\\\1", s)]
        for index, format_path in enumerate(formats):
            with self.subTest(format=index):
                flow = self.external_model_flow(f"job_{index}")
                answers = iter([format_path(str(model)), format_path(str(texture)), "",
                                "Meshy", "확인", "모의 사용자"])
                app = ConsoleApp(root=self.root, read=lambda _: next(answers),
                                 write=self.output.append, mode="demo")
                app.receive_model(flow)
                state = flow.status()
                self.assertEqual(state["stage"], "inspection_ready")
                self.assertEqual(flow.checked(state["model"]["entrypoint"]).read_bytes(), model.read_bytes())
                self.assertEqual(flow.checked(state["model"]["files"][1]).read_bytes(), texture.read_bytes())
                self.assertEqual(model.read_bytes(), b"offline FBX fixture")
                self.assertEqual(texture.read_bytes(), b"offline texture fixture")

    def test_missing_model_path_reports_before_human_confirmation(self):
        flow = self.external_model_flow("missing_model_job")
        before = (flow.control / "state.json").read_bytes()
        answers = iter(["4", str(self.root / "missing.fbx"), "0"])

        def read(question):
            self.output.append(question)
            return next(answers)

        app = ConsoleApp(root=self.root, read=read, write=self.output.append, mode="demo")
        app.work_menu(flow)
        self.assertIn("파일을 찾을 수 없습니다", "\n".join(self.output))
        self.assertFalse(any("확인한 사람의 이름" in line for line in self.output))
        self.assertEqual((flow.control / "state.json").read_bytes(), before)

    def test_operator_is_reused_and_can_change_without_skipping_copy_confirmation(self):
        model = self.root / "fixture.fbx"
        model.write_bytes(b"offline FBX fixture")
        first = self.external_model_flow("first_operator_job")
        second = self.external_model_flow("second_operator_job")
        third = self.external_model_flow("changed_operator_job")
        answers = iter([str(model), "", "Meshy", "확인", "모의 작업자 A",
                        str(model), "", "Meshy", "",
                        str(model), "", "Meshy", "확인",
                        "9", "모의 작업자 B",
                        str(model), "", "Meshy", "확인"])

        def read(question):
            self.output.append(question)
            return next(answers)

        app = ConsoleApp(root=self.root, read=read, write=self.output.append, mode="demo")
        app.receive_model(first)
        first_record = first.status()["model"]["received"]
        before = (second.control / "state.json").read_bytes()
        app.receive_model(second)
        self.assertEqual((second.control / "state.json").read_bytes(), before)
        app.receive_model(second)
        self.assertEqual(second.status()["model"]["received"]["actor"], "모의 작업자 A")
        app.settings_menu(second)
        app.receive_model(third)
        self.assertEqual(third.status()["model"]["received"]["actor"], "모의 작업자 B")
        self.assertEqual(first.status()["model"]["received"], first_record)
        self.assertEqual(sum("확인한 사람의 이름" in line for line in self.output), 1)
        self.assertEqual(sum("지정한 파일만 작업 폴더에 복사해 보관할까요?" in line for line in self.output), 4)
        self.assertIn("FBX만 받았다면 Enter", "\n".join(self.output))
        self.assertNotIn("선택 이유", "\n".join(self.output))
        self.assertNotIn("팀 의견", "\n".join(self.output))
        self.assertIn("모델·부속 파일의 원본 사본 보관 확인", first_record["evidence"])

    def test_reselecting_current_image_is_read_only_and_guides_to_model_registration(self):
        flow = self.external_model_flow("selected_image_job")
        save_meshy_request(flow)
        before = (flow.control / "state.json").read_bytes()
        answers = iter(["1"])

        def read(question):
            self.output.append(question)
            return next(answers)

        app = ConsoleApp(root=self.root, read=read, write=self.output.append, mode="demo")
        app.select_image(flow)
        message = "\n".join(self.output)
        self.assertIn("1번. [컨셉 이미지] [이미 선택됨]", message)
        self.assertIn("이미지의 목록 순번", message)
        self.assertIn("작업 4 ‘외부 3D 모델 등록’", message)
        self.assertEqual((flow.control / "state.json").read_bytes(), before)
        self.assertNotIn("확인한 사람의 이름", message)

    def test_create_type_save_reopen_and_confirm(self):
        self.run_app(["1", "test_001", "6", "4", "부드러운 몸통", "넓은 지느러미", "/저장", "0", "0"])
        state = self.flow().status()
        self.assertEqual(state["stage"], "concept_review")
        self.assertIn("넓은 지느러미", self.flow().checked(state["prompt"]).read_text())
        self.output.clear()
        self.run_app(["2", "test_001", "6", "5", "6", "7", "확인", "모의 사용자", "0", "0"])
        self.assertEqual(self.flow().status()["stage"], "generation_setup")
        self.assertEqual(self.flow().status()["concept_confirmation"]["actor"], "모의 사용자")
        self.assertIn("부드러운 몸통", "\n".join(self.output))

    def test_cancel_and_eof_leave_previous_draft_unchanged(self):
        self.run_app(["1", "test_001", "6", "4", "기존 초안", "/저장", "0", "0"])
        before = (self.flow().control / "state.json").read_bytes()
        self.run_app(["2", "test_001", "6", "4", "취소할 변경", "/취소", "0", "0"])
        self.assertEqual((self.flow().control / "state.json").read_bytes(), before)
        self.run_app(["2", "test_001", "6", "4", "입력 도중 종료"])
        self.assertEqual((self.flow().control / "state.json").read_bytes(), before)

    def test_unconnected_tools_and_empty_confirmation_do_not_advance(self):
        self.run_app(["1", "test_001", "6", "4", "fixture", "/저장", "2", "1", "",
                      "6", "8", "1", "6", "7", "", "0", "0"])
        state = self.flow().status()
        self.assertEqual(state["stage"], "concept_review")
        self.assertEqual(state["attempts"], [])
        self.assertNotIn("generation_permission", state)
        output = "\n".join(self.output)
        self.assertIn("이미지 생성 도구가 아직 연결되지 않았습니다", output)
        self.assertIn("메시 검사 도구는 아직 연결되지 않았습니다", output)

    def test_invalid_selection_and_duplicate_job_preserve_original(self):
        self.run_app(["1", "test_001", "6", "4", "원본", "/저장", "0", "0"])
        before = (self.flow().control / "state.json").read_bytes()
        self.run_app(["1", "test_001", "2", "../test_001", "9", "0"])
        self.assertEqual((self.flow().control / "state.json").read_bytes(), before)
        self.assertIn("진행하지 못했습니다", "\n".join(self.output))

    def test_empty_concept_does_not_create_approval_or_prompt(self):
        self.run_app(["1", "test_001", "6", "4", "/저장", "6", "7", "0", "0"])
        state = self.flow().status()
        self.assertEqual(state["stage"], "draft")
        self.assertNotIn("prompt", state)
        self.assertNotIn("concept_confirmation", state)

    def test_production_chat_never_falls_back_to_paid_api_with_or_without_key(self):
        self.run_app(["1", "test_001", "6", "4", "원본 컨셉", "/저장", "0", "0"])
        before = (self.flow().control / "state.json").read_bytes()
        for registered in (False, True):
            with self.subTest(registered=registered):
                app = ConsoleApp(root=self.root, read=lambda _: "", write=self.output.append, credentials=Credentials({}))
                app.credentials.clear()
                if registered:
                    app.credentials.set_key("sk-fake-private-key-123456")
                with patch.object(app.api_client, "request") as request:
                    with patch.object(app.api_client, "prepare") as prepare:
                        app.chat(self.flow())
                request.assert_not_called()
                prepare.assert_not_called()
                self.assertEqual((self.flow().control / "state.json").read_bytes(), before)
                self.assertFalse(app.api_client.budget.path.exists())
                app.credentials.clear()
        self.assertIn("기존 유료 API 대화로 대체하지 않습니다", "\n".join(self.output))


if __name__ == "__main__":
    unittest.main()
