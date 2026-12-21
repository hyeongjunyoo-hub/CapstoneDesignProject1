"""FBX 원본을 별도 로컬 프로세스에서 읽는 기본 구조 검사. 수정·합격 판정 없음."""

from collections import Counter
import importlib.metadata
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from pipeline import SafeToolError


LIMITS = {"file_bytes": 128 * 1024 * 1024, "vertices": 2_000_000,
          "corners": 3_000_000, "meshes": 1000, "seconds": 120}
_SCENE_OWNERS = []
UNVERIFIED = [
    "형태·실루엣·원본 이미지와의 일치 및 디자인 선별",
    "막·지느러미 두께와 자기 교차·내부 겹침",
    "법선의 절대적인 안팎 방향과 실제 화면의 셰이딩",
    "UV 겹침·밀도·늘어짐과 텍스처·머티리얼의 실제 적용",
    "뼈대·스킨 가중치의 품질, 지느러미 변형·유영 시험",
    "Windows Unreal 5.8.3 임포트·재질·손전등 연동·성능",
    "면 수·두께·성능의 합격 기준은 미정: 자동 합격·탈락하지 않음",
]


def mesh_observations(mesh):
    """원래 정점 인덱스를 유지한다. 경계·분리는 의도된 구조일 수도 있다."""
    vertices = [tuple(v) for v in mesh.vertices]
    indices = list(mesh.vertex_indices)
    parent = list(range(len(vertices)))
    used = set()
    edges = {}
    seen_faces = set()
    sizes = Counter()
    duplicate_faces = repeated_faces = zero_area_triangles = 0

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for face in mesh.faces:
        ids = indices[face.index_begin:face.index_begin + face.num_indices]
        sizes[len(ids)] += 1
        if any(i < 0 or i >= len(vertices) for i in ids):
            raise ValueError("invalid_vertex_index")
        used.update(ids)
        if not ids:
            continue
        root = find(ids[0])
        for v in ids[1:]:
            other = find(v)
            if root != other:
                parent[other] = root
        if len(set(ids)) != len(ids):
            repeated_faces += 1
        elif len(ids) >= 3:
            at = ids.index(min(ids))
            cycle = ids[at:] + ids[:at]
            key = min(tuple(cycle), tuple([cycle[0], *reversed(cycle[1:])]))
            if key in seen_faces:
                duplicate_faces += 1
            seen_faces.add(key)
        if len(ids) == 3:
            a, b, c = (vertices[i] for i in ids)
            ab = [b[k] - a[k] for k in range(3)]
            ac = [c[k] - a[k] for k in range(3)]
            cross = (ab[1]*ac[2]-ab[2]*ac[1], ab[2]*ac[0]-ab[0]*ac[2], ab[0]*ac[1]-ab[1]*ac[0])
            if all(v == 0 for v in cross):
                zero_area_triangles += 1
        if len(ids) >= 3:
            for a, b in zip(ids, ids[1:] + ids[:1]):
                key = (min(a, b), max(a, b))
                count, direction = edges.get(key, (0, 0))
                edges[key] = (count + 1, direction + (1 if a < b else -1))

    finite = [v for v in vertices if all(math.isfinite(c) for c in v)]
    bounds = None
    if finite:
        low = [min(v[k] for v in finite) for k in range(3)]
        high = [max(v[k] for v in finite) for k in range(3)]
        bounds = {"min": low, "max": high, "extent": [high[k]-low[k] for k in range(3)],
                  "space": "FBX mesh local coordinates; node transforms not applied"}
    normal = mesh.vertex_normal
    normals = list(normal.values) if normal.exists else []
    uv_sets = []
    for uv in mesh.uv_sets:
        attribute = uv.vertex_uv
        values = list(attribute.values)
        mapping = list(attribute.indices)
        uv_sets.append({"name": uv.name[:120], "exists": attribute.exists,
                        "values": len(values), "mapped_corners": len(mapping),
                        "invalid_mapping_indices": sum(i < 0 or i >= len(values) for i in mapping),
                        "nonfinite_values": sum(not all(math.isfinite(c) for c in v) for v in values)})
    normal_indices = list(normal.indices) if normal.exists else []
    return {
        "name": mesh.name[:120], "vertices": len(vertices), "faces": mesh.num_faces,
        "triangles_if_triangulated": mesh.num_triangles,
        "triangle_faces": sizes[3], "quad_faces": sizes[4],
        "ngon_faces": sum(n for size, n in sizes.items() if size > 4),
        "faces_with_fewer_than_3_vertices": sum(n for size, n in sizes.items() if size < 3),
        "boundary_edges": sum(count == 1 for count, _ in edges.values()),
        "edges_with_more_than_2_faces": sum(count > 2 for count, _ in edges.values()),
        "inconsistent_shared_edge_winding": sum(count == 2 and abs(direction) == 2 for count, direction in edges.values()),
        "connected_components_by_vertex_index": len({find(i) for i in used}),
        "unreferenced_vertices": len(vertices)-len(used),
        "exact_duplicate_vertex_positions": len(vertices)-len(set(vertices)),
        "duplicate_polygon_cycles": duplicate_faces,
        "faces_with_repeated_vertex_indices": repeated_faces,
        "exact_zero_area_triangles": zero_area_triangles,
        "nonfinite_vertices": len(vertices)-len(finite), "local_bounds": bounds,
        "normal_attribute_present": normal.exists, "normal_values": len(normals),
        "normals_generated_by_loader": mesh.generated_normals,
        "zero_length_normal_values": sum(all(c == 0 for c in v) for v in normals),
        "nonfinite_normal_values": sum(not all(math.isfinite(c) for c in v) for v in normals),
        "invalid_normal_mapping_indices": sum(i < 0 or i >= len(normals) for i in normal_indices),
        "uv_sets": uv_sets, "material_slots": len(mesh.materials),
        "skin_deformers": len(mesh.skin_deformers), "blend_deformers": len(mesh.blend_deformers),
        "instances": len(mesh.instances),
    }


def read_scene(path):
    import ufbx
    scene = ufbx.load_file(str(path), load_external_files=False, ignore_embedded=True,
                           generate_missing_normals=False, normalize_normals=False,
                           index_error_handling=ufbx.IndexErrorHandling.ABORT_LOADING)
    meshes = list(scene.meshes)
    _SCENE_OWNERS.append((scene, meshes))
    if len(meshes) > LIMITS["meshes"] or sum(m.num_vertices for m in meshes) > LIMITS["vertices"] or sum(m.num_indices for m in meshes) > LIMITS["corners"]:
        raise ValueError("processing_limit")
    measured = [mesh_observations(m) for m in meshes]
    totals = {key: sum(m[key] for m in measured) for key in (
        "vertices", "faces", "triangles_if_triangulated", "boundary_edges",
        "edges_with_more_than_2_faces", "inconsistent_shared_edge_winding",
        "duplicate_polygon_cycles", "exact_zero_area_triangles")}
    totals.update(meshes=len(measured), uv_sets=sum(len(m["uv_sets"]) for m in measured),
                  meshes_without_uv=sum(not m["uv_sets"] for m in measured),
                  meshes_without_normals=sum(not m["normal_attribute_present"] for m in measured),
                  connected_components_by_vertex_index=sum(m["connected_components_by_vertex_index"] for m in measured),
                  bones=len(scene.bones), skin_deformers=len(scene.skin_deformers),
                  animation_stacks=len(scene.anim_stacks))
    warnings = []
    for mesh in measured:
        if mesh["boundary_edges"]:
            warnings.append(f"{mesh['name']}: 경계 모서리 {mesh['boundary_edges']:,}개. 의도된 열린 막·분리된 정점인지 확인 필요")
        if mesh["connected_components_by_vertex_index"] > 1:
            warnings.append(f"{mesh['name']}: 정점 인덱스 기준 연결 묶음 {mesh['connected_components_by_vertex_index']:,}개. 의도된 분리 여부 확인 필요")
        if mesh["edges_with_more_than_2_faces"] or mesh["duplicate_polygon_cycles"] or mesh["exact_zero_area_triangles"]:
            warnings.append(f"{mesh['name']}: 중복·퇴화 면 또는 3개 이상 면이 공유한 모서리 관측. 상세 수치 확인 필요")
        if not mesh["uv_sets"]:
            warnings.append(f"{mesh['name']}: UV 세트 없음. UV 기반 텍스처 작업 전 별도 확인 필요")
        if not mesh["normal_attribute_present"]:
            warnings.append(f"{mesh['name']}: 저장된 법선 속성 없음")
        if any(mesh[k] for k in ("nonfinite_vertices", "zero_length_normal_values", "nonfinite_normal_values", "invalid_normal_mapping_indices")):
            warnings.append(f"{mesh['name']}: 좌표·법선의 유효하지 않은 값 관측. 상세 수치 확인 필요")
    if not measured:
        warnings.append("읽힌 메시가 없습니다. 모델 파일·내보내기 설정 확인 필요")
    loader_warnings = [{"type": int(w.type), "count": w.count} for w in list(scene.metadata.warnings)[:100]]
    if loader_warnings:
        warnings.append("FBX 리더 경고가 있습니다. 상세 JSON의 loader_warnings 확인 필요")
    return {"observations": {"schema": "local-fbx-inspection-v1",
            "reader": {"package": "ufbx", "version": importlib.metadata.version("ufbx"),
                       "external_files_loaded": False, "missing_normals_generated": False},
            "fbx_version": scene.metadata.version, "unit_meters": scene.settings.unit_meters,
            "totals": totals, "meshes": measured, "warnings": warnings,
            "loader_warnings": loader_warnings,
            "topology_basis": "원래 FBX 정점 인덱스 기준; 용접·수정·삼각형 변환 없음",
            "limits": LIMITS}, "unverified": UNVERIFIED}


class LocalMeshInspector:
    tool_id = "local-ufbx-0.0.5-structure-v1"

    def __init__(self, mode="production"):
        self.mode = mode

    def inspect(self, *, entrypoint):
        path = Path(entrypoint).resolve()
        if path.suffix.lower() != ".fbx" or not path.is_file():
            raise SafeToolError("현재 로컬 검수는 실제 FBX 파일을 지원합니다.")
        if path.stat().st_size > LIMITS["file_bytes"]:
            raise SafeToolError("로컬 검수 처리 범위(128MB)를 넘었습니다. 품질 탈락이 아닌 처리 제한입니다.")
        try:
            process = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", str(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=LIMITS["seconds"], env={"PATH": os.defpath, "LANG": "en_US.UTF-8", "PYTHONNOUSERSITE": "1"})
        except subprocess.TimeoutExpired:
            raise SafeToolError("검수 처리 시간이 초과됐습니다. 원본은 유지했으며 자동 재실행하지 않습니다.") from None
        if process.returncode or len(process.stdout) > 4 * 1024 * 1024:
            raise SafeToolError("FBX 읽기·검수에 실패했습니다. 원본을 유지했습니다. ufbx 설치와 파일 형식을 확인하세요.")
        try:
            result = json.loads(process.stdout)
            if result["observations"]["schema"] != "local-fbx-inspection-v1" or not isinstance(result["unverified"], list):
                raise ValueError("invalid_result")
            json.dumps(result, allow_nan=False)
        except (ValueError, KeyError, TypeError):
            raise SafeToolError("검수 응답을 확인하지 못했습니다. 합격 결과를 만들지 않았습니다.") from None
        return result


def render_markdown(report):
    obs = report["observations"]
    totals = obs.get("totals", {})
    lines = ["# FBX 기본 구조 검수", "", "판단: **사람 확인 필요**", "",
             "로컬에서 원본을 읽었으며 자동 수정·합격 판정은 하지 않았습니다.", "",
             "| 확인 항목 | 관측값 |", "|---|---:|"]
    for key, label in (("meshes", "고유 메시"), ("vertices", "정점"), ("faces", "다각형 면"),
                       ("triangles_if_triangulated", "삼각형 환산"), ("uv_sets", "UV 세트"),
                       ("meshes_without_normals", "법선 속성 없는 메시"),
                       ("connected_components_by_vertex_index", "메시별 정점 인덱스 기준 연결 묶음 합계"),
                       ("bones", "뼈대"), ("skin_deformers", "스킨 변형"), ("animation_stacks", "애니메이션 묶음"),
                       ("boundary_edges", "경계 모서리"), ("edges_with_more_than_2_faces", "3개 이상 면이 공유한 모서리"),
                       ("inconsistent_shared_edge_winding", "인접 면 방향 불일치"),
                       ("duplicate_polygon_cycles", "중복 면"), ("exact_zero_area_triangles", "정확히 넓이 0인 삼각형")):
        if key in totals:
            lines.append(f"| {label} | {totals[key]:,} |")
    lines += ["", "## 확인할 사항", ""]
    lines += ["- " + item for item in obs.get("warnings", [])] or ["- 위 항목 외의 문제 부재를 보장하지 않습니다."]
    lines += ["", "경계·연결 수치는 원래 정점 인덱스 기준입니다. UV 이음매 등 의도된 분리도 포함할 수 있습니다.",
              "면 수는 고유 메시 합계이며 인스턴스 반복을 반영한 장면 성능 수치가 아닙니다.",
              "정점 용접·수정·삼각형 변환은 실행하지 않았습니다. 자세한 메시별 수치는 같은 이름의 JSON을 참조하세요.",
              "", "## 미검사·사람 확인 필요", ""]
    lines += ["- " + item for item in report["unverified"]]
    lines += ["", "공식 구조 정의: https://ufbx.github.io/elements/meshes/", ""]
    return "\n".join(lines)


def save_readable_report(flow):
    with flow.edit() as state:
        source = flow.checked(state["report"])
        report = json.loads(source.read_text(encoding="utf-8"))
        if report["observations"].get("schema") != "local-fbx-inspection-v1":
            return source
        if state.get("report_readable"):
            return flow.checked(state["report_readable"])
        target = source.with_suffix(".md")
        content = render_markdown(report)
        if target.exists():
            if target.read_text(encoding="utf-8") != content:
                raise ValueError("같은 이름의 검수 요약이 변경됐습니다. 덮어쓰지 않았습니다.")
        else:
            with target.open("x", encoding="utf-8") as stream:
                stream.write(content)
        state["report_readable"] = flow.artifact(target)
        flow.save(state, "readable_inspection_report_saved", state["report_readable"])
        return target


if __name__ == "__main__":
    # 네이티브 래퍼 수명은 단발 작업 프로세스에 한정한다. 출력 완료 후 OS가 메모리를 회수한다.
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (90, 90))
        if len(sys.argv) != 3 or sys.argv[1] != "--worker":
            raise ValueError("invalid_invocation")
        output = json.dumps(read_scene(Path(sys.argv[2])), ensure_ascii=False, allow_nan=False)
        sys.stdout.write(output)
        sys.stdout.flush()
    except BaseException:
        os._exit(2)
    os._exit(0)
