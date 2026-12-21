"""재질 용도별 판정·미확인 처리·기존 결과 보존을 오프라인 검증한다."""

import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from material_assessment import assess, save_material_assessment, READY, REPAIR, REJECT, HOLD
from mesh_inspection import save_readable_report
import test_mesh_inspection as mesh_fixtures


def stored_surface():
    # 정상 입력이 기록된 폐쇄 정적 표면. UV·뼈대는 없는 사례다.
    return {"observations": {
        "schema": "local-fbx-inspection-v1", "loader_warnings": [],
        "totals": {"meshes": 1, "vertices": 4, "faces": 4, "triangles_if_triangulated": 4,
                   "uv_sets": 0, "bones": 0, "animation_stacks": 0},
        "meshes": [{"vertices": 4, "faces": 4, "triangles_if_triangulated": 4,
                    "nonfinite_vertices": 0, "normal_values": 4, "normal_attribute_present": True,
                    "normals_generated_by_loader": False, "zero_length_normal_values": 0,
                    "nonfinite_normal_values": 0, "invalid_normal_mapping_indices": 0,
                    "material_slots": 1, "boundary_edges": 0, "edges_with_more_than_2_faces": 0,
                    "inconsistent_shared_edge_winding": 0, "duplicate_polygon_cycles": 0,
                    "faces_with_repeated_vertex_indices": 0, "exact_zero_area_triangles": 0,
                    "faces_with_fewer_than_3_vertices": 0, "connected_components_by_vertex_index": 1,
                    "uv_sets": [], "skin_deformers": 0, "blend_deformers": 0}],
    }, "unverified": ["actual engine not run"], "decision": "사람 확인 필요"}


class MaterialRuleTests(unittest.TestCase):
    def test_position_material_accepts_missing_uv_and_skeleton_without_claiming_engine_success(self):
        result = assess(stored_surface())
        self.assertEqual(result["verdict"], READY)
        self.assertFalse(result["profile"]["uv_required"])
        self.assertEqual(result["engine_validation"]["status"], "미실행")
        self.assertTrue(any("최종" in note for note in result["notes"]))

    def test_broken_position_normal_and_degenerate_surface_require_repairs(self):
        changes = [{"nonfinite_vertices": 1}, {"normal_attribute_present": False},
                   {"normal_values": 0}, {"zero_length_normal_values": 1},
                   {"nonfinite_normal_values": 1}, {"invalid_normal_mapping_indices": 1},
                   {"normals_generated_by_loader": True}, {"exact_zero_area_triangles": 1},
                   {"faces_with_repeated_vertex_indices": 1}, {"faces_with_fewer_than_3_vertices": 1}]
        for change in changes:
            with self.subTest(change=change):
                report = stored_surface()
                report["observations"]["meshes"][0].update(change)
                result = assess(report)
                self.assertEqual(result["verdict"], REPAIR)
                self.assertTrue(any(c["status"] == REPAIR and c["next_action"] for c in result["checks"]))

    def test_no_confirmed_surface_is_unusable(self):
        report = stored_surface()
        report["observations"]["meshes"] = []
        report["observations"]["totals"].update(meshes=0, vertices=0, faces=0, triangles_if_triangulated=0)
        self.assertEqual(assess(report)["verdict"], REJECT)

    def test_missing_invalid_or_inconsistent_evidence_never_defaults_to_pass(self):
        cases = [None, {}, {"observations": None}, {"observations": {"schema": "unknown"}}]
        for key, value in (("boundary_edges", None), ("normal_values", True), ("material_slots", -1)):
            report = stored_surface()
            report["observations"]["meshes"][0][key] = value
            cases.append(report)
        missing = stored_surface()
        del missing["observations"]["meshes"][0]["nonfinite_vertices"]
        cases.append(missing)
        mismatch = stored_surface()
        mismatch["observations"]["totals"]["vertices"] = 5
        cases.append(mismatch)
        for index, report in enumerate(cases):
            with self.subTest(index=index):
                self.assertEqual(assess(report)["verdict"], HOLD)

    def test_structure_intent_or_missing_slot_needs_inspection_instead_of_automatic_rejection(self):
        changes = [{"boundary_edges": 3}, {"edges_with_more_than_2_faces": 1},
                   {"inconsistent_shared_edge_winding": 1}, {"duplicate_polygon_cycles": 1},
                   {"connected_components_by_vertex_index": 2}, {"material_slots": 0}]
        for change in changes:
            with self.subTest(change=change):
                report = stored_surface()
                report["observations"]["meshes"][0].update(change)
                self.assertEqual(assess(report)["verdict"], HOLD)
        report = stored_surface()
        report["observations"]["loader_warnings"] = [{"type": "reader_warning"}]
        self.assertEqual(assess(report)["verdict"], HOLD)

    def test_no_invented_polygon_quality_cutoff_and_no_input_mutation(self):
        report = stored_surface()
        report["observations"]["meshes"][0].update(faces=500000, triangles_if_triangulated=500000)
        report["observations"]["totals"].update(faces=500000, triangles_if_triangulated=500000)
        before = copy.deepcopy(report)
        self.assertEqual(assess(report)["verdict"], READY)
        self.assertEqual(report, before)


class AssessmentStorageTests(unittest.TestCase):
    def setUp(self):
        # 구성·네이티브 리더는 실제 FBX 통합 시험과 동일하게 사용한다.
        self.fixture = mesh_fixtures.MeshInspectionTests()
        self.fixture.setUp()
        self.flow = self.fixture.flow(self.fixture.triangle(attributes=True))
        self.flow.inspect(self.fixture.tool)
        save_readable_report(self.flow)

    def tearDown(self):
        self.fixture.tearDown()

    def test_separate_report_cache_revised_model_and_human_decision_preserve_history(self):
        flow = self.flow
        before = flow.status()
        assets = [before["report"], before["report_readable"], before["model"]["entrypoint"]]
        originals = [flow.checked(a).read_bytes() for a in assets]
        data = save_material_assessment(flow)
        self.assertEqual(data["verdict"], HOLD)  # 열린 삼각면·재질 슬롯 미기록
        after = flow.status()
        self.assertEqual(after["stage"], "team_review")
        self.assertNotIn("team", after)
        for key in ("selected", "image_selection", "attempts", "model", "report", "report_readable"):
            self.assertEqual(after[key], before[key])
        self.assertEqual([flow.checked(a).read_bytes() for a in assets], originals)
        self.assertEqual(data["bindings"]["structure_report"], before["report"])
        self.assertIn("sha256", data["bindings"]["material_template"])
        self.assertEqual(save_material_assessment(flow), data)
        self.assertEqual(flow.status(), after)

        output = []
        app = ConsoleApp(root=self.fixture.root, mode="demo", write=output.append)
        flow.team_review("changes_requested", "모의 사용자", "수정 요청 선택")
        with patch.object(self.fixture.tool, "inspect") as inspect:
            app.inspection_tool = self.fixture.tool
            app.inspect(flow)
            inspect.assert_not_called()
        self.assertIn("재질 사전 판정: 판단 보류", "\n".join(output))
        assessment_assets = [after["material_assessment"], after["material_assessment_readable"]]
        contents = [flow.checked(a).read_bytes() for a in assessment_assets]
        flow.receive_model(self.fixture.path, [], "시험 서비스", "모의 사용자", "수정 모델 등록")
        self.assertNotIn("material_assessment", flow.status())
        self.assertNotIn("material_assessment_readable", flow.status())
        self.assertEqual([flow.checked(a).read_bytes() for a in assessment_assets], contents)
        self.assertEqual([flow.checked(a).read_bytes() for a in assets], originals)

    def test_changed_source_or_assessment_cannot_be_silently_rejudged(self):
        flow = self.flow
        save_material_assessment(flow)
        state = flow.status()
        for key in ("report", "material_assessment", "material_assessment_readable"):
            with self.subTest(key=key):
                path = flow.checked(state[key])
                original = path.read_bytes()
                path.write_bytes(original + b"tampered")
                try:
                    with self.assertRaises(ValueError):
                        save_material_assessment(flow)
                finally:
                    path.write_bytes(original)
                self.assertEqual(flow.status(), state)


if __name__ == "__main__":
    unittest.main()
