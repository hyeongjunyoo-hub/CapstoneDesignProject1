"""실제 모델·생물·결제를 쓰지 않는 제작 흐름 시험."""

import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from pipeline import Workflow


class DemoImageTool:
    mode = "demo"
    tool_id = "local-demo-image"

    def __init__(self):
        self.calls = 0

    def generate(self, *, prompt, output_dir):
        self.calls += 1
        # 1픽셀 시험 파일이다. 생물 생성 결과가 아니다.
        path = output_dir / "fixture.png"
        path.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jS1kAAAAASUVORK5CYII="))
        return [path]


class DemoInspector:
    mode = "demo"
    tool_id = "local-demo-inspector"

    def inspect(self, *, entrypoint):
        return {"observations": {"fixture_only": True, "file_bytes": entrypoint.stat().st_size},
                "unverified": ["실제 메시 검사 미실행", "리깅·유영·언리얼 성능 미검증"]}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.folder = self.base / "demo_job"
        self.folder.mkdir()
        self.flow = Workflow(self.folder, mode="demo")
        self.image_tool = DemoImageTool()

    def tearDown(self):
        self.temp.cleanup()

    def ready(self, attempts=2):
        self.flow.draft("시험용 지시문 — 실제 생물 디자인 아님")
        self.flow.confirm_concept("모의 검토자", "로컬 시험용 컨셉 확인")
        self.flow.authorize_generation(self.image_tool.tool_id, attempts, "1",
                                       "모의 검토자", "실제 지출 없는 시험 허용")

    def generated(self):
        self.ready()
        self.flow.generate(self.image_tool)

    def model_ready(self):
        self.generated()
        self.flow.select_image(0, "모의 검토자", "로컬 시험 후보 선택")
        source = self.base / "source"
        source.mkdir()
        model = source / "fixture.obj"
        model.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        material = source / "materials" / "fixture.mtl"
        material.parent.mkdir()
        material.write_text("newmtl fixture\n")
        self.flow.receive_model(model, [material], "로컬 모의 변환", "모의 검토자", "시험 파일 전달")
        return model, material

    def test_human_gates_block_early_generation_and_handoff(self):
        self.flow.draft("아직 확인하지 않은 초안")
        with self.assertRaises(ValueError):
            self.flow.generate(self.image_tool)
        with self.assertRaises(ValueError):
            self.flow.handoff()
        with self.assertRaises(ValueError):
            self.flow.confirm_concept("", "")
        self.assertEqual(self.image_tool.calls, 0)
        self.assertEqual(self.flow.status()["stage"], "concept_review")

    def test_end_to_end_resume_preserves_originals_and_unknowns(self):
        model, material = self.model_ready()
        model_before = model.read_bytes()
        material_before = material.read_bytes()
        resumed = Workflow(self.folder, mode="demo")
        self.assertEqual(resumed.status()["stage"], "inspection_ready")
        resumed.inspect(DemoInspector())
        with self.assertRaises(ValueError):
            resumed.handoff()
        report = json.loads(resumed.checked(resumed.status()["report"]).read_text())
        self.assertEqual(report["decision"], "사람 확인 필요")
        self.assertIn("실제 메시 검사 미실행", report["unverified"])
        resumed.team_review("prepare_handoff", "모의 검토자", "검사 미실행 항목을 포함해 시험 전달")
        package = resumed.handoff()
        manifest = json.loads((package / "전달기록.json").read_text())
        for item in manifest["artifacts"]:
            self.assertEqual((package / item["path"]).read_bytes(), resumed.checked(item).read_bytes())
        self.assertEqual(model.read_bytes(), model_before)
        self.assertEqual(material.read_bytes(), material_before)
        self.assertEqual(manifest["mode"], "demo")
        self.assertEqual(manifest["generation_tool"], "local-demo-image")
        self.assertEqual(manifest["model_source"]["service"], "로컬 모의 변환")
        self.assertIn("전시 적용 완료 아님", resumed.status()["stage_label"])

    def test_failure_has_no_automatic_retry_and_retains_limit(self):
        self.ready(attempts=2)

        class Failure(DemoImageTool):
            def generate(self, **kwargs):
                self.calls += 1
                raise RuntimeError("SECRET_MUST_NOT_BE_LOGGED")

        tool = Failure()
        for expected in (1, 2):
            with self.assertRaises(RuntimeError):
                self.flow.generate(tool)
            self.assertEqual(tool.calls, expected)
            self.assertEqual(self.flow.status()["stage"], "generation_failed")
            if expected == 1:
                self.flow.retry_generation("모의 검토자", "남은 1회 명시 요청")
        with self.assertRaises(ValueError):
            self.flow.retry_generation("모의 검토자", "한도 초과 요청")
        self.assertNotIn("SECRET_MUST_NOT_BE_LOGGED", (self.flow.control / "state.json").read_text())

    def test_interrupted_request_is_not_silently_repeated(self):
        self.ready()

        class Interrupted(DemoImageTool):
            def generate(self, **kwargs):
                raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            self.flow.generate(Interrupted())
        resumed = Workflow(self.folder, mode="demo")
        self.assertEqual(resumed.status()["stage"], "generation_running")
        with self.assertRaises(ValueError):
            resumed.generate(self.image_tool)
        resumed.retry_generation("모의 검토자", "이전 실행 상태를 확인한 후 남은 1회 요청")
        resumed.generate(self.image_tool)
        self.assertEqual(len(resumed.status()["attempts"]), 2)
        self.assertEqual(resumed.status()["attempts"][0]["status"], "interrupted_unknown")

    def test_prompt_change_invalidates_consent_and_preserves_old_prompt(self):
        self.ready()
        old = self.flow.checked(self.flow.status()["prompt"])
        old_content = old.read_bytes()
        self.flow.draft("새 시험 지시문")
        self.assertNotIn("generation_permission", self.flow.status())
        self.assertEqual(old.read_bytes(), old_content)
        with self.assertRaises(ValueError):
            self.flow.generate(self.image_tool)

    def test_tampered_prompt_is_blocked_before_tool_call(self):
        self.ready()
        path = self.flow.checked(self.flow.status()["prompt"])
        path.write_text("승인 이후 변경된 지시문")
        with self.assertRaises(ValueError):
            self.flow.generate(self.image_tool)
        self.assertEqual(self.image_tool.calls, 0)

    def test_demo_cannot_be_run_as_production(self):
        production = Workflow(self.folder)
        with self.assertRaises(ValueError):
            production.generate(self.image_tool)
        self.ready()
        with self.assertRaises(ValueError):
            Workflow(self.folder).status()

    def test_unselected_image_cannot_advance_to_model_import(self):
        self.generated()
        model = self.base / "fixture.obj"
        model.write_text("not-a-real-model")
        with self.assertRaises(ValueError):
            self.flow.receive_model(model, [], "fixture", "모의 검토자", "선별 누락 시험")
        self.assertEqual(self.flow.status()["stage"], "image_review")

    def test_tampered_model_is_blocked_before_inspection(self):
        self.model_ready()
        path = self.flow.checked(self.flow.status()["model"]["entrypoint"])
        path.write_text("수신 이후 변경됨")
        with self.assertRaises(ValueError):
            self.flow.inspect(DemoInspector())
        self.assertEqual(self.flow.status()["stage"], "inspection_ready")

    def test_wrong_tool_and_invalid_budget_are_blocked(self):
        self.flow.draft("fixture")
        self.flow.confirm_concept("모의 검토자", "fixture")
        for budget in ("NaN", "Infinity", "0", "-1"):
            with self.assertRaises(ValueError):
                self.flow.authorize_generation("fixture", 1, budget, "모의 검토자", "fixture")
        self.flow.authorize_generation("another-service", 1, "1", "모의 검토자", "fixture")
        with self.assertRaises(ValueError):
            self.flow.generate(self.image_tool)
        self.assertEqual(self.image_tool.calls, 0)

    def test_inspection_failure_is_not_a_pass(self):
        self.model_ready()

        class BrokenInspector(DemoInspector):
            def inspect(self, **kwargs):
                return {"automatically_passed": True}

        with self.assertRaises(RuntimeError):
            self.flow.inspect(BrokenInspector())
        self.assertEqual(self.flow.status()["stage"], "inspection_failed")
        self.assertNotIn("report", self.flow.status())
        self.flow.inspect(DemoInspector())
        self.flow.team_review("changes_requested", "모의 검토자", "수정이 먼저 필요함")
        with self.assertRaises(ValueError):
            self.flow.handoff()


    def test_explicit_prepared_model_replacement_archives_originals_without_team_approval(self):
        self.model_ready()
        self.flow.inspect(DemoInspector())
        before=self.flow.status()
        model=self.base/'replacement.fbx'
        model.write_bytes(b'offline prepared FBX')
        with self.assertRaises(ValueError):
            self.flow.receive_model(model,[],"Blender","모의 사용자","모의 선택")
        self.flow.receive_model(model,[],"Blender","모의 사용자","직접 확인한 결과 등록",replace_existing=True)
        after=self.flow.status()
        self.assertEqual(after['stage'],'inspection_ready')
        self.assertEqual(after['images'],before['images'])
        self.assertEqual(after['selected'],before['selected'])
        self.assertEqual(after['attempts'],before['attempts'])
        self.assertNotIn('report',after)
        self.assertNotIn('team',after)
        self.assertEqual(after['model_history'][0]['previous']['model'],before['model'])
        self.assertTrue(self.flow.checked(before['report']).is_file())
        self.assertTrue(self.flow.checked(before['model']['entrypoint']).is_file())


if __name__ == "__main__":
    unittest.main()
