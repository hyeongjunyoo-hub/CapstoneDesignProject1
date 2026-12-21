"""직접 만든 FBX 도형으로 실제 파서·검수·보고서·원본 보존을 시험한다."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from mesh_inspection import LocalMeshInspector, save_readable_report
from pipeline import Workflow, SafeToolError
from test_pipeline import DemoImageTool


def fixture(path, vertices, faces, attributes=False):
    corners = [v if i < len(face)-1 else -v-1 for face in faces for i, v in enumerate(face)]
    coords = [c for v in vertices for c in v]
    layers = ""
    if attributes:
        n = len(corners)
        layers = f'''
        LayerElementNormal: 0 {{
            Version: 101
            Name: "Normals"
            MappingInformationType: "ByPolygonVertex"
            ReferenceInformationType: "Direct"
            Normals: *{n*3} {{ a: {','.join(['0,0,1']*n)} }}
        }}
        LayerElementUV: 0 {{
            Version: 101
            Name: "UVMap"
            MappingInformationType: "ByPolygonVertex"
            ReferenceInformationType: "IndexToDirect"
            UV: *6 {{ a: 0,0,1,0,0,1 }}
            UVIndex: *{n} {{ a: {','.join(str(i%3) for i in range(n))} }}
        }}
        Layer: 0 {{
            Version: 100
            LayerElement: {{ Type: "LayerElementNormal"
                TypedIndex: 0 }}
            LayerElement: {{ Type: "LayerElementUV"
                TypedIndex: 0 }}
        }}
        '''
    path.write_text(f'''; FBX 7.4.0 project-authored offline fixture
FBXHeaderExtension: {{
    FBXHeaderVersion: 1003
    FBXVersion: 7400
    Creator: "Capstone offline fixture"
}}
Objects: {{
    Geometry: 100, "Geometry::Fixture", "Mesh" {{
        Vertices: *{len(coords)} {{ a: {','.join(map(str, coords))} }}
        PolygonVertexIndex: *{len(corners)} {{ a: {','.join(map(str, corners))} }}
        {layers}
    }}
    Model: 200, "Model::Fixture", "Mesh" {{
        Version: 232
    }}
}}
Connections: {{
    C: "OO",100,200
    C: "OO",200,0
}}
''', encoding="utf-8")
    return path


class MeshInspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "시험 모델.fbx"
        self.tool = LocalMeshInspector(mode="demo")

    def tearDown(self):
        self.temp.cleanup()

    def triangle(self, attributes=False):
        return fixture(self.path, [(0,0,0), (1,0,0), (0,1,0)], [(0,1,2)], attributes)

    def flow(self, model):
        folder = self.root / "job"
        folder.mkdir()
        flow = Workflow(folder, mode="demo")
        image = DemoImageTool()
        flow.draft("실제 제작이 아닌 모의 FBX 검수 시험")
        flow.confirm_concept("모의 사용자", "fixture")
        flow.authorize_generation(image.tool_id, 1, "1", "모의 사용자", "fixture")
        flow.generate(image)
        flow.select_image(0, "모의 사용자", "fixture")
        flow.receive_model(model, [], "모의 FBX", "모의 사용자", "fixture")
        return flow

    def test_closed_tetrahedron_has_expected_topology_without_invented_attributes(self):
        fixture(self.path, [(0,0,0),(1,0,0),(0,1,0),(0,0,1)],
                [(0,2,1),(0,1,3),(0,3,2),(1,2,3)])
        result = self.tool.inspect(entrypoint=self.path)
        totals = result["observations"]["totals"]
        self.assertEqual((totals["vertices"], totals["faces"], totals["triangles_if_triangulated"]), (4,4,4))
        self.assertEqual(totals["boundary_edges"], 0)
        self.assertEqual(totals["edges_with_more_than_2_faces"], 0)
        self.assertEqual(totals["inconsistent_shared_edge_winding"], 0)
        self.assertFalse(result["observations"]["meshes"][0]["normal_attribute_present"])
        self.assertEqual(totals["uv_sets"], 0)
        self.assertGreater(len(result["unverified"]), 0)

    def test_open_triangle_reads_stored_uv_and_normals(self):
        result = self.tool.inspect(entrypoint=self.triangle(attributes=True))
        obs = result["observations"]
        self.assertEqual(obs["totals"]["boundary_edges"], 3)
        self.assertEqual(obs["totals"]["uv_sets"], 1)
        self.assertTrue(obs["meshes"][0]["normal_attribute_present"])
        self.assertFalse(obs["meshes"][0]["normals_generated_by_loader"])
        self.assertEqual(obs["meshes"][0]["uv_sets"][0]["invalid_mapping_indices"], 0)

    def test_duplicate_faces_winding_components_and_zero_area_are_measured(self):
        fixture(self.path, [(0,0,0),(1,0,0),(0,1,0),(2,0,0),(3,0,0),(4,0,0)],
                [(0,1,2),(0,1,2),(3,4,5)])
        mesh = self.tool.inspect(entrypoint=self.path)["observations"]["meshes"][0]
        self.assertEqual(mesh["duplicate_polygon_cycles"], 1)
        self.assertEqual(mesh["inconsistent_shared_edge_winding"], 3)
        self.assertEqual(mesh["connected_components_by_vertex_index"], 2)
        self.assertEqual(mesh["exact_zero_area_triangles"], 1)

    def test_nonmanifold_edge_and_unused_vertex_are_measured(self):
        fixture(self.path, [(0,0,0),(1,0,0),(0,1,0),(0,0,1),(0,-1,0),(9,9,9)],
                [(0,1,2),(1,0,3),(0,1,4)])
        mesh = self.tool.inspect(entrypoint=self.path)["observations"]["meshes"][0]
        self.assertEqual(mesh["edges_with_more_than_2_faces"], 1)
        self.assertEqual(mesh["unreferenced_vertices"], 1)

    def test_corrupt_fbx_marks_failure_without_report_or_source_changes(self):
        self.path.write_bytes(b"not an FBX")
        flow = self.flow(self.path)
        before = self.path.read_bytes()
        with self.assertRaises(RuntimeError):
            flow.inspect(self.tool)
        self.assertEqual(flow.status()["stage"], "inspection_failed")
        self.assertNotIn("report", flow.status())
        self.assertEqual(self.path.read_bytes(), before)

    def test_worker_isolated_no_secrets_no_retry_and_crash_or_timeout_is_not_a_report(self):
        self.triangle()
        for failure in (subprocess.TimeoutExpired("fixture", 1),
                        subprocess.CompletedProcess([], -11, b'{}')):
            with self.subTest(failure=type(failure).__name__):
                with patch("mesh_inspection.subprocess.run") as run:
                    if isinstance(failure, BaseException):
                        run.side_effect = failure
                    else:
                        run.return_value = failure
                    with self.assertRaises(SafeToolError):
                        self.tool.inspect(entrypoint=self.path)
                    self.assertEqual(run.call_count, 1)
                    self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
                    self.assertNotIn("shell", run.call_args.kwargs)

    def test_console_inspects_once_keeps_human_review_and_preserves_both_originals(self):
        self.triangle()
        flow = self.flow(self.path)
        registered = flow.checked(flow.status()["model"]["entrypoint"])
        before = hashlib.sha256(registered.read_bytes()).hexdigest()
        answers = iter(["1", "2", "0"])
        output = []
        app = ConsoleApp(root=self.root, mode="demo", inspection_tool=self.tool,
                         read=lambda _: next(answers), write=output.append)
        with patch.object(self.tool, "inspect", wraps=self.tool.inspect) as inspect:
            app.receive_model(flow)
        self.assertEqual(inspect.call_count, 1)
        state = flow.status()
        self.assertEqual(state["stage"], "team_review")
        self.assertNotIn("team", state)
        report = json.loads(flow.checked(state["report"]).read_text())
        self.assertEqual(report["decision"], "사람 확인 필요")
        markdown = flow.checked(state["report_readable"])
        self.assertIn("미검사·사람 확인 필요", markdown.read_text())
        self.assertEqual(save_readable_report(flow), markdown)
        self.assertEqual(hashlib.sha256(registered.read_bytes()).hexdigest(), before)
        self.assertEqual(self.path.read_bytes(), registered.read_bytes())
        self.assertIn("재질 사전 판정: 보완 필요", "\n".join(output))
        self.assertIn("언리얼 실제 적용·화면·성능: 미검증", "\n".join(output))
        assessment = json.loads(flow.checked(state["material_assessment"]).read_text())
        self.assertEqual(assessment["engine_validation"]["status"], "미실행")
        self.assertEqual(assessment["bindings"]["model"], state["model"]["entrypoint"])
        flow.team_review("prepare_handoff", "모의 사용자", "실제 동작이 아닌 시험 선택")
        package = flow.handoff()
        self.assertTrue((package / state["report_readable"]["path"]).is_file())
        for key in ("material_assessment", "material_assessment_readable"):
            self.assertEqual((package / state[key]["path"]).read_bytes(), flow.checked(state[key]).read_bytes())


if __name__ == "__main__":
    unittest.main()
