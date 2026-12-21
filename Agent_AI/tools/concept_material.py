"""선택 컨셉·모델·사용자가 고른 UV 텍스처를 연결하는 로컬 시험 묶음."""

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
from uuid import uuid4
import zipfile
import zlib

from pipeline import fingerprint, human_record, timestamp
from storage import snapshot_copy


TEMPLATES = Path(__file__).resolve().parents[1] / "unreal_templates"
_spec = importlib.util.spec_from_file_location("concept_material_template", TEMPLATES / "ue_concept_material_builder.py")
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


def inspect_color_png(path, *, allow_grayscale=False):
    """PNG 컨테이너 검증. 색/무늬/실제 UV 대응이나 래스터 디코딩 검사는 아니다."""
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() != ".png" or not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024 * 1024:
        raise ValueError("색상 텍스처는 실제 PNG 파일(64MB 이내)로 선택하세요. 원본을 변환하지 않습니다.")
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("색상 텍스처가 PNG가 아닙니다.")
    position, dimensions, data_seen = 8, None, False
    while position + 12 <= len(raw):
        size = struct.unpack(">I", raw[position:position + 4])[0]
        kind = raw[position + 4:position + 8]
        end = position + size + 12
        if end > len(raw):
            break
        data = raw[position + 8:end - 4]
        if zlib.crc32(kind + data) & 0xffffffff != struct.unpack(">I", raw[end - 4:end])[0]:
            break
        if dimensions is None:
            if kind != b"IHDR" or size != 13:
                break
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", data)
            if not (1 <= width <= 8192 and 1 <= height <= 8192 and depth == 8
                    and color in ({0, 2, 4, 6} if allow_grayscale else {2, 6})
                    and compression == filtering == 0 and interlace in {0, 1}):
                raise ValueError("맵은 8192px 이내의 8비트 PNG여야 합니다. 색상은 RGB/RGBA, 데이터 맵은 회색도 지원합니다.")
            dimensions = width, height
        elif kind in {b"IHDR", b"acTL"}:
            break
        if kind == b"IDAT":
            data_seen = data_seen or bool(data)
        if kind == b"IEND":
            if size == 0 and end == len(raw) and dimensions and data_seen:
                return {"path": path, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                        "width": dimensions[0], "height": dimensions[1], "color_type": color}
            break
        position = end
    raise ValueError("PNG 컨테이너를 확인하지 못했습니다. 아직 복사하지 않았습니다.")


def discover_meshy_maps(location):
    """고른 폴더/색상 PNG와 같은 이름의 맵만 찾는다. 픽셀 채널을 추정하지 않는다."""
    location = Path(location).expanduser().resolve()
    if location.is_dir():
        candidates = [path for path in location.iterdir() if path.is_file() and path.suffix.lower() == ".png"
                      and (path.name.lower().endswith("_texture.png")
                           or path.stem.lower() in {"basecolor", "base_color", "albedo"}
                           or path.stem.lower().endswith(("_basecolor", "_base_color", "_albedo")))]
        if len(candidates) != 1:
            raise ValueError("폴더에서 색상 맵을 하나로 정할 수 없습니다. 해당 모델의 색상 PNG 경로를 직접 입력하세요.")
        color_path = candidates[0]
    else:
        color_path = location
    color = inspect_color_png(color_path)
    maps = {"color": color}
    folder, stem = color_path.parent.resolve(), color_path.stem
    children = [path for path in folder.iterdir() if path.is_file()]
    for role, suffix in (("roughness", "_roughness.png"), ("metallic", "_metallic.png"),
                         ("packed_reference", "_metallic_roughness.png")):
        candidates = [path for path in children if path.name.lower() == (stem + suffix).lower()]
        if len(candidates) > 1:
            raise ValueError("같은 이름의 맵이 여러 개입니다: " + role)
        if not candidates:
            continue
        path = candidates[0].resolve()
        if path.parent != folder:
            raise ValueError("같은 폴더 안의 실제 맵만 선택하세요: " + role)
        item = inspect_color_png(path, allow_grayscale=role != "packed_reference")
        maps[role] = item
    return maps


def folder_model_binding(source, maps):
    folder = maps["color"]["path"].parent
    models = [path for path in folder.iterdir() if path.is_file() and path.suffix.lower() == ".fbx"]
    if not models:
        return {"status": "no_fbx_in_texture_folder_requires_user_check"}
    if len(models) != 1:
        raise ValueError("맵 폴더에 FBX가 여러 개입니다. 사용할 FBX와 해당 맵을 별도 폴더에 모아 선택하세요.")
    observed = fingerprint(models[0])
    if observed != {key: source["model"][key] for key in ("sha256", "bytes")}:
        raise ValueError("맵 폴더의 FBX가 현재 등록한 모델과 다릅니다. 같은 최종 모델용 맵을 선택하세요.")
    return {"status": "same_bytes_as_registered_model", "source_name": models[0].name, **observed}


def concept_sources(flow, state=None):
    state = flow.status() if state is None else state
    if not state.get("selected") or not state.get("model") or not state.get("report"):
        raise ValueError("먼저 작업 3에서 이미지를 선택하고, 작업 4에서 FBX 등록·로컬 검수를 진행하세요.")
    selected = state["selected"]
    image = selected.get("source_image", selected) if selected.get("purpose") == "meshy_input" else selected
    if image not in state.get("images", []) or image.get("purpose") == "meshy_input":
        raise ValueError("무늬가 있는 원본 컨셉과 선택 이미지의 연결을 확인하세요.")
    concept = flow.checked(image)
    inspect_color_png(concept)
    flow.checked(state["model"]["entrypoint"])
    report = json.loads(flow.checked(state["report"]).read_text(encoding="utf-8"))
    obs = report.get("observations", {})
    if obs.get("schema") != "local-fbx-inspection-v1":
        raise ValueError("작업 4에서 현재 로컬 FBX 검수를 먼저 실행하세요.")
    meshes = obs.get("meshes", [])
    if (len(meshes) != 1 or meshes[0].get("material_slots") != 1
            or type(meshes[0].get("faces")) is not int or meshes[0]["faces"] <= 0):
        raise ValueError("첫 텍스처 연결은 메시 1개·재질 슬롯 1개만 지원합니다. 다중 슬롯은 별도 연결이 필요합니다.")
    mesh = meshes[0]
    uv = mesh.get("uv_sets", [])
    first = uv[0] if isinstance(uv, list) and uv else {}
    if not first.get("exists") or type(first.get("values")) is not int or first["values"] <= 0:
        raise ValueError("이 모델에는 UV0가 없습니다. UV와 이에 맞춘 색상 텍스처가 필요합니다. 기존 위치 기반 검수 판정은 유지됩니다.")
    if (type(first.get("mapped_corners")) is not int or first["mapped_corners"] <= 0
            or first.get("invalid_mapping_indices") != 0 or first.get("nonfinite_values") != 0):
        raise ValueError("UV0 입력을 확인하지 못했습니다. 실제 UV와 텍스처를 확인하세요.")
    return {"job": flow.folder.name, "revision": state["revision"], "selected": dict(selected),
            "concept": dict(image), "model": dict(state["model"]["entrypoint"]),
            "structure_report": dict(state["report"]),
            "uv_channel": 0, "uv_layout_quality": "not_tested",
            "structure_warnings": obs.get("warnings", []),
            "loader_warnings": obs.get("loader_warnings", []),
            "concept_match": "needs_human_comparison"}


def _entrypoint(action, files=None):
    return '''"""Windows UE 에디터의 Execute Python Script에서 실행하세요."""
import hashlib
import json
from pathlib import Path
import runpy

folder = Path(__file__).resolve().parent
manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
expected = FILES
if set(manifest.get("files", {})) != expected:
    raise ValueError("묶음 파일 목록이 다릅니다. 다시 내보내세요.")
for name, digest in manifest["files"].items():
    path = folder / name
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("묶음 파일이 변경됐습니다. 다시 내보내세요.")
runpy.run_path(str(folder / "ue_concept_material_builder.py"))["run"](folder, ACTION)
'''.replace("FILES", repr(builder.FILES if files is None else files)).replace("ACTION", repr(action))


def _guide(config):
    maps = builder.texture_files(config)
    rows = ["| 맵 | 연결 |", "|---|---|", "| concept_color.png | Base Color · 기존 색상/무늬 |"]
    if "roughness" in maps:
        rows.append("| concept_roughness.png | Roughness · sRGB 끔 · 거칠기 배율 기본 1 |")
    if "metallic" in maps:
        rows.append("| concept_metallic.png | Metallic · sRGB 끔 |")
    if "packed_reference" in maps:
        rows.append("| meshy_metallic_roughness_reference.png | 원본 사본 보관만 함 · 분리 맵과 중복 연결하지 않음 |")
    table = "\n".join(rows)
    return f'''# Meshy 맵으로 컨셉 무늬 1종 연결 — Windows UE 5.8.3 시험

작업: {config["source"]["job"]} / 묶음: {config["id"]}

선택한 컨셉에서 Meshy가 만든 모델용 색상 텍스처를 사용합니다.
Agent가 컨셉 그림에서 UV 텍스처를 새로 추출하거나 뒤쪽 무늬를 복원한 결과는 아닙니다.
텍스처의 색/무늬를 UV0로 읽으며 줄무늬·색 램프를 추가하지 않습니다.

{table}

거칠기 맵이 있으면 Roughness는 맵에 곱하는 배율(기본 1)입니다. 맵이 없을 때만 고정 거칠기 값입니다.
합본 맵의 채널을 추정해 AO/발광/투명도에 연결하지 않습니다. 분리 맵이 없는 합본 전용 입력은 아직 지원하지 않습니다.

1. ZIP 전체를 Windows에 풀고 UE 5.8.3의 Python Editor Script Plugin을 켭니다.
2. File → Execute Python Script에서 01_check_environment.py를 실행해 결과 JSON을 확인합니다.
3. 환경 확인 성공 후 02_create_material.py를 실행합니다. 기존 에셋은 덮어쓰지 않습니다.
4. 새 경로 {config["asset_root"]}의 MI_Concept_LookDevOnly를 **이 묶음에 기록된 FBX**에 적용합니다.
5. concept_reference.png와 비교해 무늬 위치·색·뒷면·이음새·늘어짐을 확인합니다.
6. 막의 불투명도(MembraneOpacity), 발광(EmissionStrength), 거칠기(Roughness)를 조절하고 화면을 기록합니다.

FBX 원본은 이 ZIP에 포함하지 않습니다. 원래 FBX·UV를 유지한 모델을 따로 전달하세요.
concept_color.png는 사용자가 선택한 색상 텍스처의 원본 바이트 사본입니다.
텍스처 알파는 구멍/투명도 마스크로 사용하지 않으며 Normal/Roughness/Metallic 파일은 색상 입력으로 고르지 마세요.
컨셉 전체 그림을 색상 텍스처 칸에 넣으면 UV에 맞지 않습니다.
모델이 UV 또는 토폴로지를 바꾸면 텍스처를 다시 맞추거나 베이크해야 할 수 있습니다.

현재 값은 조절 가능한 시험값이며 최종 아트 승인이 아닙니다. 색상 텍스처에 이미 그려진 조명/하이라이트도 표시됩니다.
발광은 같은 RGB를 낮은 시험 강도로 Emissive에 연결한 **표면 표현**입니다. 내부 장기·두께·물리적 내부 광원을 만들지 않습니다.
별도 발광 마스크가 필요하면 후속으로 제작·확인해야 합니다. UV 존재만으로 무늬 일치·이음새 품질을 통과시키지 않습니다.
MI_Concept_Initial은 PreviewReveal=0, LookDevOnly는 1입니다. 실제 손전등의 부분 드러남은 아직 미연결입니다.
8종 확장·무늬/색 랜덤·나이아가라는 이번 범위에 없습니다. 먼저 1종 재현 결과를 확인합니다.

기존 구조/재질 판정은 그대로이며, 이 묶음이 컨셉 재현·최종 전시 적합을 승인하지 않습니다.
실패하면 result_create_*.json의 가져오기/생성/저장 목록을 확인하세요. 일부 새 오브젝트가 남을 수 있습니다.
같은 묶음을 재시도하거나 기존 자료를 삭제하지 않습니다. 필요하면 Agent에서 새 묶음을 내보냅니다.
외부 전송·API·과금·씬 자동 할당·프로젝트 설정 변경은 없습니다.

공식 API: https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/MaterialExpressionTextureSampleParameter2D
'''


def export_concept_bundle(flow, color_path, *, actor, evidence, scalars=None, expected_maps=None, expected_source=None):
    human = human_record(actor, evidence)
    maps = discover_meshy_maps(color_path)
    if expected_maps is not None and maps != expected_maps:
        raise ValueError("확인 후 맵 파일이나 목록이 바뀌었습니다. 다시 선택·확인하세요.")
    color = maps["color"]
    with flow.edit() as state:
        source = concept_sources(flow, state)
        if expected_source is not None and source != expected_source:
            raise ValueError("확인 후 컨셉·모델·검수 기록이 바뀌었습니다. 다시 확인하세요.")
        if color["sha256"] in {source["concept"]["sha256"], source["selected"]["sha256"]}:
            raise ValueError("컨셉 전체 그림은 UV 색상 텍스처가 아닙니다. Meshy의 BaseColor/Albedo PNG를 선택하세요.")
        source["color_input"] = {key: color[key] for key in ("sha256", "bytes", "width", "height")}
        source["color_input"]["source_name"] = color["path"].name
        source["texture_inputs"] = {role: {**{key: value for key, value in item.items() if key != "path"},
                                         "source_name": item["path"].name}
                                    for role, item in maps.items()}
        source["texture_folder_model"] = folder_model_binding(source, maps)
        identifier = uuid4().hex
        values = dict(builder.VALUES if scalars is None else scalars)
        if scalars is None and "roughness" in maps:
            values["Roughness"] = 1.0
        config = {"schema": 1, "kind": "concept-uv-color-v1", "id": identifier, "at": timestamp(),
                  "mode": flow.mode, "target": {"platform": "Windows", "engine": "5.8.3"},
                  "asset_root": "/Game/CreatureAgent/ConceptTrials/" + identifier,
                  "human": human, "source": source,
                  "scalars": values}
        if set(maps) != {"color"}:
            config.update(schema=2, kind="meshy-map-material-v2",
                          textures={role: {"file": builder.MAP_FILES[role]} for role in maps})
        builder.validate_config(config)
        files = builder.bundle_files(config)
        parent = flow.folder / "머티리얼_내보내기"
        folder = parent / identifier
        folder.mkdir(parents=True, exist_ok=False)
        for role, item in maps.items():
            target = folder / builder.MAP_FILES[role]
            snapshot_copy(item["path"], target)
            if fingerprint(target) != {key: item[key] for key in ("sha256", "bytes")}:
                raise ValueError("선택 후 맵이 바뀌었습니다. 새로 선택하세요: " + role)
        snapshot_copy(flow.checked(source["concept"]), folder / "concept_reference.png")
        for name in ("ue_material_builder.py", "ue_concept_material_builder.py"):
            shutil.copyfile(TEMPLATES / name, folder / name)
        (folder / "concept_config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (folder / "사용방법.md").write_text(_guide(config), encoding="utf-8")
        for name, action in (("01_check_environment.py", "inspect"), ("02_create_material.py", "create")):
            (folder / name).write_text(_entrypoint(action, files), encoding="utf-8")
        manifest = {"schema": 1, "files": {name: fingerprint(folder / name)["sha256"] for name in sorted(files)}}
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        spec = importlib.util.spec_from_file_location("exported_concept_material", folder / "ue_concept_material_builder.py")
        exported = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exported)
        exported.verify_bundle(folder)
        archive = parent / (identifier + ".zip")
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as bundle:
            for name in sorted(files | {"manifest.json"}):
                bundle.write(folder / name, identifier + "/" + name)
        details = {"id": identifier, "kind": config["kind"], "human": human, "source": source,
                   "archive": flow.artifact(archive), "manifest": flow.artifact(folder / "manifest.json"),
                   "unreal_execution": "not_performed", "concept_match": "not_tested"}
        state.setdefault("material_exports", []).append(details)
        flow.save(state, "concept_material_bundle_exported", details)
    return folder, archive
