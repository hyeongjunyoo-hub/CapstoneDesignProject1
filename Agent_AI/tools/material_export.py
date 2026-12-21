"""외부 호출 없이 Windows Unreal Editor에서 사용할 제작 시험 묶음을 내보낸다."""

import importlib.util
import json
from pathlib import Path
import shutil
from uuid import uuid4
import zipfile

from pipeline import fingerprint, human_record, timestamp


TEMPLATE = Path(__file__).resolve().parents[1] / "unreal_templates" / "ue_material_builder.py"
_spec = importlib.util.spec_from_file_location("creature_material_template", TEMPLATE)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


def default_settings():
    return builder.defaults()


def _entrypoint(action):
    # 같은 폴더의 검증된 파일만 실행한다. Unreal 외부에는 요청하지 않는다.
    return '''"""Unreal Editor의 Execute Python Script에서 이 파일을 실행하세요."""
import hashlib
import json
from pathlib import Path
import runpy

folder = Path(__file__).resolve().parent
manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
expected = {"material_config.json", "ue_material_builder.py", "01_check_environment.py", "02_create_material.py"}
if set(manifest.get("files", {})) != expected:
    raise ValueError("파일 목록이 다릅니다. Agent에서 새로 내보내세요.")
for name, digest in manifest["files"].items():
    if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
        raise ValueError("파일이 변경됐습니다. Agent에서 설정을 검토하고 새로 내보내세요.")
runpy.run_path(str(folder / "ue_material_builder.py"))["run"](folder, ACTION)
'''.replace("ACTION", repr(action))


def _guide(config):
    enabled = config["create_enabled"] and config["mode"] == "production"
    return f'''# Windows Unreal Engine 5.8.3 머티리얼 제작 시험

묶음: `{config["id"]}` / 모드: `{config["mode"]}`
**{"사람이 설정을 확인한 시험 생성용" if enabled else "환경 확인 전용 — 에셋 생성 차단"}**

Mac Agent가 내보낸 파일을 Windows로 옮겨 언리얼 에디터에서 실행합니다.
이 묶음은 API 키·로그인·이미지·3D 원본을 포함하지 않습니다. 네트워크 호출·유료 요청도 없습니다.

1. ZIP을 Windows의 쓰기 가능한 폴더에 모두 풉니다. 폴더 안 파일을 함께 유지합니다.
2. 사용할 UE 5.8.3 프로젝트에서 **Python Editor Script Plugin**을 켜고 필요하면 에디터를 재시작합니다.
3. **File → Execute Python Script**에서 `01_check_environment.py`를 선택합니다.
   메뉴가 다르면 Output Log의 **Cmd 모드**에서 `py "C:/풀어놓은폴더/01_check_environment.py"`로 실행합니다.
4. 같은 폴더의 `result_inspect_*.json`을 읽습니다. 대상 버전·필수 API가 다르면 중단하며 에셋은 만들지 않습니다.
5. {"환경 확인 성공 후 `02_create_material.py`를 같은 방식으로 실행합니다." if enabled else "이 묶음의 `02_create_material.py`는 생성을 거부합니다. Agent의 17번 메뉴에서 설정을 확인하고 생성용 묶음을 새로 내보내세요."}
6. 생성 결과는 `result_create_*.json`에 기록됩니다. `created_needs_human_review`와 저장 목록·컴파일 오류를 확인합니다.

새 에셋 경로: `{config["asset_root"]}`
- `M_CreatureTrial`: 반투명 공통 베이스, 띠 무늬 1종, 8색 램프. 무늬·색·투명도·발광 조절 가능.
- `MI_Creature_Initial`: 희미한 윤곽을 확인하는 초기 시험값 (`PreviewReveal=0`).
- `MI_Creature_LookDevOnly`: 색·무늬 제작 검토 전용 (`PreviewReveal=1`). 전시 초기 상태나 전체 발광 규칙으로 사용하지 않습니다.

기존 에셋은 덮어쓰지 않으며 씬·프로젝트 렌더링 설정을 자동 변경하지 않습니다.
실패하면 일부 **새** 오브젝트가 에디터에 남거나 일부 새 에셋이 저장됐을 수 있습니다. 보고서를 먼저 확인하세요.
같은 생성용 묶음을 반복 실행하면 경로 충돌로 중단합니다. 새 시험은 Agent에서 새 묶음을 내보냅니다.

## 사람이 확인할 점

이는 AI가 제안한 조절 가능한 시험 구조이며 최종 아트 확정·전시 완성이 아닙니다.
실제 생물 모델에 적용해 색·줄무늬 크기·투명도·조명·겹침·프레임 속도를 확인해야 합니다.
띠는 모델 로컬 좌표를 사용합니다. 스키닝·부위 움직임 중 무늬가 원하는 방식으로 따라가는지는 미검증입니다.
재질만으로 내부 장기·두께·입체 발광 구조를 만들지는 않습니다. 실제 형상·조명 작업이 별도로 필요할 수 있습니다.
손전등의 **부분 드러남**, 재탐색 시 무늬·색 변주, 직전 조합 제외, 나이아가라는 아직 연결하지 않았습니다.
`PreviewReveal`은 전체 제작 미리보기용입니다. 손전등 연동 신호를 대신하는 전시 기능이 아닙니다.
무늬 8종 전체·최종 팔레트·팀 담당·전체 드러남 허용 여부를 이 파일로 확정하지 않습니다.

설정 변경은 Agent에서 검토해 새 묶음으로 내보내세요. 파일 해시는 전송 중 변경을 확인하기 위한 것이며 보안 서명이 아닙니다.
Windows 실행 결과 JSON을 기욱과 공유하면 후속 검토 자료로 사용할 수 있습니다. 자동 합격 판정은 없습니다.
'''


def export_bundle(flow, *, create_enabled=False, settings=None, actor="", evidence=""):
    """시험 생성 설정 확인은 생물 컨셉 확인·생성 API 허가와 별도로 기록한다."""
    if type(create_enabled) is not bool:
        raise ValueError("환경 확인 또는 시험 생성 여부를 선택하세요.")
    settings = json.loads(json.dumps(default_settings() if settings is None else settings, allow_nan=False))
    builder.validate_settings(settings)
    human = human_record(actor, evidence) if create_enabled else None
    identifier = uuid4().hex
    with flow.edit() as state:
        source = {"job": flow.folder.name, "revision": state["revision"],
                  "prompt_sha256": state.get("prompt", {}).get("sha256"),
                  "reference_sha256": [item["artifact"]["sha256"] for item in state.get("references", [])]}
        config = {"schema": 1, "id": identifier, "at": timestamp(), "mode": flow.mode,
                  "target": {"platform": "Windows", "engine": builder.ENGINE},
                  "asset_root": "/Game/CreatureAgent/MaterialTrials/" + identifier,
                  "create_enabled": create_enabled, "human": human, "settings": settings,
                  "source": source, "art_status": "prototype_requires_visual_review"}
        builder.validate_config(config)
        parent = flow.folder / "머티리얼_내보내기"
        folder = parent / identifier
        folder.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(TEMPLATE, folder / "ue_material_builder.py")
        (folder / "material_config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name, action in (("01_check_environment.py", "inspect"), ("02_create_material.py", "create")):
            (folder / name).write_text(_entrypoint(action), encoding="utf-8")
        files = ["material_config.json", "ue_material_builder.py", "01_check_environment.py", "02_create_material.py"]
        manifest = {"schema": 1, "files": {name: fingerprint(folder / name)["sha256"] for name in files}}
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (folder / "사용방법.md").write_text(_guide(config), encoding="utf-8")
        builder.verify_bundle(folder)
        archive = parent / (identifier + ".zip")
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as bundle:
            for name in [*files, "manifest.json", "사용방법.md"]:
                bundle.write(folder / name, identifier + "/" + name)
        details = {"id": identifier, "create_enabled": create_enabled, "human": human,
                   "source": source, "archive": flow.artifact(archive),
                   "manifest": flow.artifact(folder / "manifest.json"),
                   "unreal_execution": "not_performed", "visual_review": "not_tested"}
        state.setdefault("material_exports", []).append(details)
        flow.save(state, "material_bundle_exported", details)
    return folder, archive
