"""Meshy 수동 요청문·선택 원본 연결·무호출·변경 이력·콘솔 동선을 검증한다."""

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from meshy_request import save_meshy_request
from pipeline import Workflow
from test_pipeline import DemoImageTool, DemoInspector


class MeshyRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        folder = self.root / "job"
        folder.mkdir()
        self.flow = Workflow(folder, mode="demo")
        self.tool = DemoImageTool()
        self.flow.draft("오프라인 초안: 얇은 막과 부드러운 생물. Render on a dark background.")
        self.flow.confirm_concept("모의 사용자", "fixture")
        self.flow.authorize_generation(self.tool.tool_id, 2, "1", "모의 사용자", "fixture")
        self.flow.generate(self.tool)

    def tearDown(self):
        self.temp.cleanup()

    def selected(self):
        self.flow.select_image(0, "모의 사용자", "fixture")

    def test_no_implicit_selection_or_request_before_user_selection(self):
        state = self.flow.status()
        with self.assertRaisesRegex(ValueError, "이미지를 선택"):
            save_meshy_request(self.flow)
        self.assertEqual(self.flow.status(), state)
        self.assertFalse((self.flow.folder / "Meshy_요청").exists())

    def test_preserves_originals_scope_and_stage_with_idempotent_local_request(self):
        self.selected()
        before = self.flow.status()
        originals = [self.flow.checked(before[k]).read_bytes() for k in ("selected", "prompt")]
        artifacts = save_meshy_request(self.flow, geometry_notes="Keep the existing thin fins.")
        after = self.flow.status()
        for k in before:
            if k != "history":
                self.assertEqual(after[k], before[k])
        self.assertEqual(self.tool.calls, 1)
        self.assertEqual(len(after["history"]), len(before["history"]) + 1)
        self.assertEqual([self.flow.checked(before[k]).read_bytes() for k in ("selected", "prompt")], originals)
        content = self.flow.checked(artifacts["prompt"]).read_text()
        self.assertIn("gentle impression of light glowing from within", content)
        self.assertIn("Do not invent detailed internal organs", content)
        self.assertIn("Keep the existing thin fins.", content)
        self.assertNotIn("Render on a dark background", content)
        data = json.loads(self.flow.checked(artifacts["data"]).read_text())
        self.assertEqual(data["source"]["selected"], before["selected"])
        self.assertEqual(data["source"]["concept_prompt"], before["prompt"])
        self.assertEqual(data["external_execution"], "not_performed")
        self.assertEqual(save_meshy_request(self.flow), artifacts)
        self.assertEqual(self.flow.status(), after)

    def test_note_edit_and_new_concept_keep_old_files_without_stale_current_request(self):
        self.selected()
        old = save_meshy_request(self.flow, geometry_notes="Keep membrane roots.")
        contents = {k:self.flow.checked(a).read_bytes() for k,a in old.items()}
        new = save_meshy_request(self.flow, geometry_notes="Keep roots and individual tentacles.")
        self.assertNotEqual(new, old)
        self.assertEqual({k:self.flow.checked(a).read_bytes() for k,a in old.items()}, contents)
        # 수정 요청 뒤 새 컨셉을 시작하는 기존 단계 규칙을 그대로 따른다.
        with self.flow.edit() as state:
            state["stage"] = "changes_requested"
            self.flow.save(state, "demo_changes_requested")
        self.flow.draft("새 컨셉")
        self.assertNotIn("meshy_request", self.flow.status())
        self.assertEqual({k:self.flow.checked(a).read_bytes() for k,a in old.items()}, contents)

    def test_changed_source_or_saved_request_is_not_silently_overwritten(self):
        self.selected()
        artifacts = save_meshy_request(self.flow)
        state = self.flow.status()
        for artifact in [state["selected"], state["prompt"], *artifacts.values()]:
            with self.subTest(path=artifact["path"]):
                path = self.flow.checked(artifact)
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                try:
                    with self.assertRaises(ValueError):
                        save_meshy_request(self.flow)
                finally:
                    path.write_bytes(original)
                self.assertEqual(self.flow.status(), state)

    def test_selection_displays_request_without_new_mandatory_forms(self):
        output, questions = [], []
        answers = iter(["1", "확인", "모의 사용자"])
        def read(q):
            questions.append(q)
            return next(answers)
        app = ConsoleApp(root=self.root, mode="demo", credentials=Credentials({}), read=read, write=output.append)
        app.select_image(self.flow)
        self.assertEqual(self.flow.status()["stage"], "external_3d")
        self.assertIn("--- Meshy 붙여넣기 내용 시작 ---", output)
        self.assertEqual(len(questions), 3)
        self.assertFalse(any("사유" in q or "팀 의견" in q for q in questions))
        before = self.flow.status()
        app.read = lambda _: ""
        app.select_image(self.flow)
        self.assertEqual(self.flow.status(), before)

    def test_chat_commands_show_and_edit_locally_without_conversation_or_image_calls(self):
        self.selected()
        credentials = Credentials({"OPENAI_API_KEY":"sk-offline-fixture-key"})
        client = SimpleNamespace(mode="demo", subscription=True, credentials=credentials)
        answers = iter(["/메시", "/메시수정", "Preserve all long membranes.", "/돌아가기"])
        app = ConsoleApp(root=self.root, mode="demo", subscription_client=client,
                         credentials=Credentials({}), read=lambda _:next(answers), write=lambda _:None)
        with patch("agent.ConceptSession") as session:
            session.return_value.load.return_value = {"turns": []}
            app.chat(self.flow)
            session.return_value.ask.assert_not_called()
        data = json.loads(self.flow.checked(self.flow.status()["meshy_request"]["data"]).read_text())
        self.assertEqual(data["geometry_notes"], "Preserve all long membranes.")
        self.assertEqual(self.tool.calls, 1)

    def test_real_human_handoff_includes_request_and_keeps_source_model(self):
        self.selected()
        artifacts = save_meshy_request(self.flow)
        model = self.root / "model.obj"
        model.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        original = model.read_bytes()
        self.flow.receive_model(model, [], "모의 서비스", "모의 사용자", "fixture")
        self.flow.inspect(DemoInspector())
        self.flow.team_review("prepare_handoff", "모의 사용자", "fixture")
        package = self.flow.handoff()
        for artifact in artifacts.values():
            self.assertEqual((package / artifact["path"]).read_bytes(), self.flow.checked(artifact).read_bytes())
        self.assertEqual(model.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
