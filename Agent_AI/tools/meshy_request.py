"""선택 이미지에 연결된 Meshy 수동 작업 요청문. 외부 호출·이미지 분석·3D 실행 없음."""

import json
from pathlib import Path
from uuid import uuid4

from pipeline import fingerprint, timestamp


INTENT = {
    "id": "soft-interior-glow-v1", "approved_by": "이기욱", "approved_on": "2026-10-26",
    "description": "반투명막 안에서 대체적으로 은은하게 빛나는 인상. 상세 내부 장기는 요구하지 않음.",
}
QUAD_SOURCE = "https://help.meshy.ai/en/articles/9992029-how-to-download-a-quad-mesh-model"


def prompt_text(notes="", movement=""):
    sections = [
        "Create one complete 3D creature from the attached selected image for later rigging and use in Unreal Engine. Use the image as the primary shape reference. Preserve its silhouette, proportions, appendage count and visible attachment points. Exclude the background, stars, floor, display base and any other scene objects.",
        "Preserve thin membranes and individual trailing appendages as readable geometry. Keep intentional spaces between neighboring appendages; do not fuse them into a sheet or solid mass. Keep the underside and membrane attachments coherent. Preserve the reference shape while avoiding accidental holes, duplicate faces, degenerate faces and inconsistent normals. Flag features that cannot be reconstructed reliably instead of claiming they are verified.",
        "The final look is a translucent, gelatinous membrane with a gentle impression of light glowing from within. This appearance will be developed in Unreal. Do not invent detailed internal organs or a large solid glowing core. Treat fine branching patterns, colors and glow as later material/shader detail, not raised ridges, solid tubes or extra geometry. Keep the base material simple and editable; do not bake lighting or bloom into the geometry.",
        "Prepare a mesh that can be inspected and edited for later deformation of the existing soft body and appendages. Prefer useful edge flow around attachment regions. A final skeleton, skin weights, animation, exact deformation range and polygon budget have not been specified. Do not claim the result is rig-ready or Unreal-validated solely because it has quad faces.",
    ]
    if notes:
        sections.insert(1, "Additional shape-preservation brief for this selected image:\n" + notes)
    if movement:
        sections.append('Later motion design brief (a proposed animation direction, not a request to generate a rig or animation):\n' + movement)
    sections.append(
        "Generate the base model first and keep the original. I will review it and run Quad Remesh separately if needed. Do not automatically launch extra texturing, rigging or additional remesh jobs from this request. Provide an FBX download for editing; show any reconstruction limitations for review."
    )
    return "\n\n".join(sections) + "\n"


def guide_text(job, source, notes):
    return f"""# {job} — Meshy에 가져갈 자료

## 사용할 이미지

`{source['selected']['path']}`

이 선택 이미지를 Meshy에 직접 첨부하고, 같은 폴더의 **Meshy_붙여넣기.txt** 내용을 입력하세요. 이 요청문 기능은 이미지/3D를 생성하거나 외부로 전송하지 않습니다.

## 제작 방향과 기록

목표는 반투명막 안에서 은은하게 빛나는 인상입니다. 상세 장기·독립 발광 코어는 이번 요청의 필수 조건이 아닙니다. 실제 투명도·무늬·색상·발광과 손전등 부분 드러남은 언리얼에서 별도 구현·확인합니다.

개체별 형태 메모: {notes or '추가 메모 없음. 첨부한 선택 이미지의 형태를 기준으로 요청합니다.'}

로컬 기본 요청문과 기록된 형태 메모를 조합했습니다. 이 기능이 선택 이미지의 숨은 구조를 자동 분석한 것은 아닙니다. 저장된 컨셉 설명문과 선택 이미지의 식별값은 request.json에 연결합니다. 2D 설명문의 배경·조명 지시를 3D 모델링 명령으로 그대로 복사하지 않습니다.

## Meshy에서 직접 할 순서

1. 첨부 이미지와 요청문으로 기본 모델을 만들고 형태·촉수/막·연결을 확인합니다.
2. 원본을 별도 이름의 FBX로 보관합니다. 예: `{job}_original.fbx`.
3. Quad 결과가 필요하면 **Remesh → Topology: Quad**를 선택합니다. 화면의 크레딧과 면 수 선택을 직접 확인하며, 이 Agent는 수치나 유료 실행을 대신 결정하지 않습니다.
4. 완료된 **Quad 결과 자체**를 선택해 FBX 또는 OBJ로 내려받습니다. 예: `{job}_quad.fbx`. GLB는 사각형 편집 원본용으로 쓰지 않습니다.
5. 원본과 비교해 가는 촉수·막의 손실/융합을 확인하고, 사용할 FBX는 Agent **작업 4**에서 등록·검수합니다. 원본도 별도로 보관합니다.

## 선택 컨셉의 무늬를 재질로 이어갈 때 — 10/27 후속 범위

먼저 선택한 컨셉 무늬 1종을 재현하고 8종 확장은 이후 결정합니다. 모델 형상과 별개로, 사람이 선택한 컬러 컨셉을 근거로 Meshy에서 만든 **같은 최종 모델용 BaseColor/Albedo PNG**를 보관하세요. 회색 보완 이미지를 모델링에 썼다면 색상/무늬 기준은 그 이미지의 컬러 원본입니다.

위 기본 모델 요청문은 추가 텍스처 작업을 자동 실행하지 않게 되어 있습니다. 기존 다운로드에 색상 맵이 있으면 먼저 확인하고, 새 텍스처 작업이 필요하면 사용자가 Meshy의 결과·비용을 확인한 뒤 직접 진행합니다. Agent가 이 안내로 유료 작업을 대신 시작하지 않습니다.

리메시 전후 UV가 달라질 수 있으므로 전달할 최종 FBX와 대응하는 텍스처를 사용하세요. Agent를 재실행해 **작업 5 → 1**에서 그 PNG를 선택하면 젤리 시험 머티리얼에 연결한 로컬 묶음을 내보낼 수 있습니다. 컨셉과 무늬가 같은지, UV가 늘어나거나 이음새가 생기는지는 실제 모델 화면에서 비교해야 합니다. Agent가 컨셉에서 직접 UV 텍스처를 추출했다는 뜻은 아닙니다.

Quad는 사각형 위주의 재구성이며 모든 면이 사각형이거나 변형에 적합하다는 보장은 아닙니다. [Meshy 공식 안내]({QUAD_SOURCE}).

## 아직 확인하지 않은 것

요청문은 생성 지시이며 메시 품질의 증거가 아닙니다. 현재 Agent의 정적 재질 사전 판정과 리깅 준비·변형·실제 UE 성공은 구분합니다. 자동 리토폴로지·내부 구조 복원·리깅·Meshy 자동 조작은 이 기능에 포함되지 않습니다. 결과가 부족한 항목은 사람 확인 필요로 남깁니다.

다시 보기: 작업 3 또는 대화에서 `/메시`. 형태 메모 수정: `/메시수정`.
"""


def save_meshy_request(flow, *, geometry_notes=None, notes_source="program_input"):
    """버전별 요청문을 별도 보관한다. 선택·컨셉·생성·모델·사람 확인을 바꾸지 않는다."""
    if geometry_notes is not None and not isinstance(geometry_notes, str):
        raise ValueError("형태 메모는 글로 입력하세요.")
    with flow.edit() as state:
        selected, prompt = state.get("selected"), state.get("prompt")
        if not selected or not prompt:
            raise ValueError("먼저 작업 3에서 Meshy에 사용할 이미지를 선택하세요.")
        flow.checked(selected)
        flow.checked(prompt)
        source = {"job": flow.folder.name, "revision": state["revision"],
                  "selected": dict(selected), "concept_prompt": dict(prompt)}
        movement = ''
        if state.get('movement'):
            item = state['movement']
            data = json.loads(flow.checked(item['data']).read_text(encoding='utf-8'))
            flow.checked(item['text'])
            if data['source'] != {'selected':selected,'prompt':prompt,'revision':state['revision']}:
                raise ValueError('현재 컨셉과 다른 움직임 제안입니다. 새 제안을 먼저 확인하세요.')
            movement = data['proposal']
            source['movement'] = item
        previous = None
        if state.get("meshy_request"):
            for asset in state["meshy_request"].values():
                flow.checked(asset)
            previous = json.loads(flow.checked(state["meshy_request"]["data"]).read_text(encoding="utf-8"))
        same_source = previous is not None and previous["source"] == source
        if geometry_notes is None:
            notes = previous["geometry_notes"] if same_source else ""
            note_origin = previous["notes_source"] if same_source else "none"
        else:
            notes, note_origin = geometry_notes.strip(), notes_source
        generator = fingerprint(Path(__file__))
        if (same_source and previous["geometry_notes"] == notes and previous["intent"] == INTENT
                and previous["generator"] == generator):
            return dict(state["meshy_request"])
        folder = flow.folder / "Meshy_요청" / uuid4().hex
        folder.mkdir(parents=True, exist_ok=False)
        data = {"schema": "meshy-request-v1", "source": source, "intent": dict(INTENT),
                "geometry_notes": notes, "notes_source": note_origin, "generator": generator,
                "created_at": timestamp(), "external_execution": "not_performed",
                "status": "human_review_required", "image_analysis": "not_performed_by_this_feature"}
        paths = {"prompt": folder / "Meshy_붙여넣기.txt", "guide": folder / "Meshy_사용안내.md",
                 "data": folder / "request.json"}
        paths["prompt"].write_text(prompt_text(notes, movement), encoding="utf-8")
        paths["guide"].write_text(guide_text(flow.folder.name, source, notes), encoding="utf-8")
        paths["data"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        artifacts = {key: flow.artifact(path) for key, path in paths.items()}
        state["meshy_request"] = artifacts
        flow.save(state, "meshy_request_prepared", {"artifacts": artifacts, "source": source})
        return dict(artifacts)
