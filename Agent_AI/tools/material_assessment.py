"""승인된 위치 기반 시험 재질의 사전 적합성 판정. 엔진·아트 최종 판정과 구분한다."""

import json
from pathlib import Path
from uuid import uuid4

from pipeline import fingerprint, timestamp


PROFILE = {
    "id": "position-based-jelly-trial-v1", "rules_version": 1,
    "label": "현재 위치 기반 젤리·띠 무늬 시험 머티리얼의 정적 적용 준비",
    "uv_required": False, "skeleton_required": False,
    "approved_by": "이기욱", "approved_on": "2026-10-26",
    "approval": "현재 시험 재질 기준: 모델 위치로 무늬 생성, UV 없음만으로 탈락시키지 않기 (추천)",
}
READY, REPAIR, REJECT, HOLD = "사전 적합", "보완 필요", "부적합", "판단 보류"
ENGINE_PENDING = [
    "Windows UE 5.8.3 실제 FBX 임포트와 머티리얼 컴파일·할당",
    "반투명 겹침·각도별 표시·원하는 젤리·발광·무늬 표현",
    "두께·자기 교차·절대 안팎 법선·변형 중 무늬 추종",
    "전시 장면의 프레임 속도·유영·손전등 연동",
]
METRICS = (
    "vertices", "faces", "triangles_if_triangulated", "nonfinite_vertices", "normal_values",
    "zero_length_normal_values", "nonfinite_normal_values", "invalid_normal_mapping_indices",
    "material_slots", "boundary_edges", "edges_with_more_than_2_faces",
    "inconsistent_shared_edge_winding", "duplicate_polygon_cycles",
    "faces_with_repeated_vertex_indices", "exact_zero_area_triangles",
    "faces_with_fewer_than_3_vertices", "connected_components_by_vertex_index",
)


def assess(report):
    checks = []

    def add(key, label, status, evidence, action):
        checks.append(dict(id=key, label=label, status=status, evidence=evidence, next_action=action))

    obs = report.get("observations", {}) if isinstance(report, dict) else {}
    if not isinstance(obs, dict):
        obs = {}
    totals, meshes = obs.get("totals"), obs.get("meshes")
    valid = (obs.get("schema") == "local-fbx-inspection-v1" and isinstance(totals, dict)
             and isinstance(meshes, list) and isinstance(obs.get("loader_warnings"), list))
    if valid:
        valid = all(isinstance(m, dict) and all(type(m.get(k)) is int and m[k] >= 0 for k in METRICS)
                    and type(m.get("normal_attribute_present")) is bool
                    and type(m.get("normals_generated_by_loader")) is bool for m in meshes)
        valid = valid and all(type(totals.get(k)) is int and totals[k] >= 0 for k in
                              ("meshes", "vertices", "faces", "triangles_if_triangulated"))
        valid = valid and totals["meshes"] == len(meshes) and all(
            totals[k] == sum(m[k] for m in meshes) for k in ("vertices", "faces", "triangles_if_triangulated"))
    if not valid:
        add("inspection_data", "검수 자료", HOLD, "필수 구조 관측값이 없거나 일관되지 않습니다.",
            "지원되는 FBX 구조 검수를 정상 완료한 뒤 다시 판정하세요.")
    elif not totals["meshes"] or not totals["vertices"] or not totals["faces"]:
        add("surface", "머티리얼을 적용할 표면", REJECT, "렌더링할 메시·정점·면이 없습니다.",
            "표면 메시가 포함되도록 FBX를 다시 내보내고 검수하세요.")
    else:
        renderable = [m for m in meshes if m["faces"] > 0]
        add("surface", "표면 메시", READY,
            f"메시 {totals['meshes']:,}개·정점 {totals['vertices']:,}개·면 {totals['faces']:,}개를 읽었습니다.",
            "현재 표면에 시험 머티리얼 적용을 진행할 수 있습니다.")
        bad_positions = sum(m["nonfinite_vertices"] for m in meshes)
        add("positions", "위치 기반 무늬의 좌표 입력", REPAIR if bad_positions else READY,
            f"유효하지 않은 정점 좌표 {bad_positions:,}개.",
            "좌표 오류를 수정해 다시 내보내세요." if bad_positions else "저장된 위치 좌표를 시험 무늬의 입력으로 사용할 수 있습니다.")
        bad_normals = sum(not m["normal_attribute_present"] or not m["normal_values"]
                          or m["zero_length_normal_values"] > 0 or m["nonfinite_normal_values"] > 0
                          or m["invalid_normal_mapping_indices"] > 0 or m["normals_generated_by_loader"] for m in renderable)
        add("normals", "조명·윤곽 표현의 법선 입력", REPAIR if bad_normals else READY,
            f"법선 누락·유효 값/인덱스 문제 또는 리더 생성 법선이 있는 표면 메시 {bad_normals:,}개. 절대 안팎 방향은 미검사입니다.",
            "법선을 재계산·확인해 다시 내보내세요." if bad_normals else "현재 법선 입력으로 시험하되 실제 셰이딩과 안팎 방향을 확인하세요.")
        degenerate = sum(m[k] for m in renderable for k in
                         ("exact_zero_area_triangles", "faces_with_repeated_vertex_indices", "faces_with_fewer_than_3_vertices"))
        add("surface_values", "관측된 퇴화 표면", REPAIR if degenerate else READY,
            f"정확히 넓이 0인 삼각형·반복 정점 면·3점 미만 면의 관측 합계 {degenerate:,}건. 서로 겹치는 항목일 수 있습니다.",
            "관측된 퇴화 표면을 정리한 뒤 다시 검수하세요." if degenerate else "검사한 퇴화 표면 항목에서는 보완 사유를 발견하지 못했습니다.")
        attention = sum(m[k] for m in renderable for k in
                        ("boundary_edges", "edges_with_more_than_2_faces", "inconsistent_shared_edge_winding", "duplicate_polygon_cycles"))
        separated = sum(m["connected_components_by_vertex_index"] > 1 for m in renderable)
        add("topology", "반투명 표면의 구조 주의 항목", HOLD if attention or separated else READY,
            f"경계·3개 이상 공유 모서리·방향 불일치·중복 면의 관측 합계 {attention:,}건, 분리 묶음이 있는 표면 메시 {separated:,}개.",
            "의도된 열린 막·분리인지 실제 모델에서 확인하세요. 개수만으로 탈락시키지 않습니다." if attention or separated
            else "관측된 구조 주의 항목은 없습니다. 자기 교차·두께·반투명 겹침은 별도 시험하세요.")
        no_slots = sum(m["material_slots"] == 0 for m in renderable)
        add("material_slots", "머티리얼 할당 준비", HOLD if no_slots else READY,
            f"재질 슬롯이 기록되지 않은 표면 메시 {no_slots:,}개.",
            "UE 임포트 뒤 재질 슬롯이 생성·할당되는지 확인하세요." if no_slots else "기록된 재질 슬롯에 시험 머티리얼을 할당해 확인하세요.")
        add("uv", "현재 무늬 방식과 UV", READY,
            "승인된 시험 무늬는 모델 위치를 사용합니다. UV는 필수 조건이 아닙니다.",
            "UV 없음만으로 탈락시키지 않습니다. UV 기반 이미지 텍스처를 쓸 때 별도 준비하세요.")
        if obs["loader_warnings"]:
            add("reader_warnings", "FBX 리더 경고", HOLD, "구조 리더가 경고를 남겼습니다.",
                "상세 구조 보고서의 경고 원인을 확인하세요. 임의로 통과시키지 않습니다.")

    statuses = {c["status"] for c in checks}
    verdict = next(s for s in (REJECT, REPAIR, HOLD, READY) if s in statuses)
    conclusions = {
        READY: "현재 위치 기반 시험 머티리얼의 정적 적용을 진행할 사전 조건을 충족합니다.",
        REPAIR: "확인된 입력·표면 문제를 보완한 뒤 현재 시험 머티리얼 적용을 진행하세요.",
        REJECT: "현재 파일에는 머티리얼을 적용할 표면이 없어 이 용도로 사용할 수 없습니다.",
        HOLD: "중요한 자료 또는 구조 확인이 남아 있어 사전 적합으로 확정하지 않습니다.",
    }
    return {"schema": "material-readiness-v1", "profile": dict(PROFILE), "verdict": verdict,
            "conclusion": conclusions[verdict], "checks": checks,
            "engine_validation": {"status": "미실행", "items": list(ENGINE_PENDING)},
            "notes": ["정적 재질 적용 준비 판정이며 최종 젤리 아트·언리얼 성공을 보장하지 않습니다.",
                      f"삼각형 환산 {totals.get('triangles_if_triangulated', '미확인') if isinstance(totals, dict) else '미확인'}개. 임의 면 수 기준으로 탈락시키지 않습니다.",
                      "UV·뼈대·애니메이션이 없어도 이 정적 위치 기반 재질의 탈락 사유가 아닙니다. 유영 제작은 별도입니다."]}


def render_assessment(data):
    lines = ["# 머티리얼 적용 사전 판정", "", f"**판정: {data['verdict']}**", "",
             data["conclusion"], "", f"대상: {data['profile']['label']}", "",
             "UV 없음만으로 탈락시키지 않는 사용자 승인 기준입니다.", "",
             "## 근거와 다음 작업", "", "| 항목 | 판정 | 근거 | 다음 작업 |", "|---|---|---|---|"]
    for c in data["checks"]:
        values = [str(c[k]).replace("|", "\\|").replace("\n", " ") for k in ("label", "status", "evidence", "next_action")]
        lines.append("| " + " | ".join(values) + " |")
    lines += ["", "## 실제 언리얼 검증 — 미실행", ""]
    lines += ["- " + item for item in data["engine_validation"]["items"]]
    lines += ["", "## 판정 범위", ""] + ["- " + item for item in data["notes"]]
    if data.get("bindings"):
        lines += ["", "상세 근거·원본/구조 보고서 식별값은 같은 이름의 JSON에 보관했습니다."]
    return "\n".join(lines) + "\n"


def save_material_assessment(flow):
    """기존 원본/보고서는 보존하고 연결된 판정 사본만 추가한다."""
    with flow.edit() as state:
        flow.require(state, "team_review", "changes_requested", "handoff_ready", "packaged")
        source = flow.checked(state["report"])
        flow.checked(state["model"]["entrypoint"])
        report = json.loads(source.read_text(encoding="utf-8"))
        if report.get("observations", {}).get("schema") != "local-fbx-inspection-v1":
            return None
        template = Path(__file__).resolve().parents[1] / "unreal_templates/ue_material_builder.py"
        bindings = {"model": dict(state["model"]["entrypoint"]), "structure_report": dict(state["report"]),
                    "material_template": fingerprint(template), "assessor": fingerprint(Path(__file__)),
                    "profile": dict(PROFILE)}
        if state.get("material_assessment") and state.get("material_assessment_readable"):
            previous = json.loads(flow.checked(state["material_assessment"]).read_text(encoding="utf-8"))
            if previous.get("bindings") == bindings:
                flow.checked(state["material_assessment_readable"])
                return previous
        data = {**assess(report), "bindings": bindings, "created_at": timestamp()}
        target = flow.folder / "검수" / f"material_assessment_{uuid4().hex}.json"
        with target.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        readable = target.with_suffix(".md")
        with readable.open("x", encoding="utf-8") as stream:
            stream.write(render_assessment(data))
        state["material_assessment"] = flow.artifact(target)
        state["material_assessment_readable"] = flow.artifact(readable)
        flow.save(state, "material_readiness_assessed", {"verdict": data["verdict"],
                  "assessment": state["material_assessment"], "readable": state["material_assessment_readable"]})
        return data
