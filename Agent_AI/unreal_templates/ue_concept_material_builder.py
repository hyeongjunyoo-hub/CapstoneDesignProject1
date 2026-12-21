"""선택 컨셉에서 Meshy가 만든 UV 색상 텍스처를 연결하는 Windows UE 시험."""

import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
from uuid import uuid4


FILES = {"concept_config.json", "concept_reference.png", "concept_color.png",
         "ue_material_builder.py", "ue_concept_material_builder.py",
         "01_check_environment.py", "02_create_material.py", "사용방법.md"}
MAP_FILES = {"color": "concept_color.png", "roughness": "concept_roughness.png",
             "metallic": "concept_metallic.png", "packed_reference": "meshy_metallic_roughness_reference.png",
             "normal": "surface_normal_directx.png"}
MAP_ASSETS = {"color": "T_ConceptColor", "roughness": "T_ConceptRoughness", "metallic": "T_ConceptMetallic",
              "normal": "T_SurfaceNormalDX"}
VALUES = {"MembraneOpacity": 0.16, "EmissionStrength": 0.2, "Roughness": 0.2,
          "SilhouetteOpacity": 0.04, "SilhouetteGlow": 0.03, "PreviewReveal": 0.0}


def common():
    path = Path(__file__).resolve().with_name("ue_material_builder.py")
    spec = importlib.util.spec_from_file_location("concept_material_common", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def texture_files(config):
    if config.get("schema") == 1 and config.get("kind") == "concept-uv-color-v1" and "textures" not in config:
        return {"color": MAP_FILES["color"]}
    if config.get("schema") != 2 or config.get("kind") != "meshy-map-material-v2":
        raise ValueError("컨셉/Meshy 맵 연결 묶음이 아닙니다.")
    maps = config.get("textures")
    if not isinstance(maps, dict) or "color" not in maps or not set(maps) <= set(MAP_FILES):
        raise ValueError("지원하는 Meshy 맵 목록이 아닙니다.")
    if any(item != {"file": MAP_FILES[role]} for role, item in maps.items()):
        raise ValueError("맵 파일 경로를 확인하세요.")
    return {role: MAP_FILES[role] for role in maps}


def bundle_files(config):
    return FILES | set(texture_files(config).values())


def validate_config(config):
    maps=texture_files(config)
    if 'normal' in maps:
        strength=config.get('normal_strength')
        if (config.get('normal_convention')!='DirectX tangent Green -Y' or type(strength) not in {int,float}
                or not math.isfinite(strength) or not 0 <= strength <= 1):
            raise ValueError('Normal 규약과 강도를 확인하세요.')
    identifier = config.get("id", "")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("묶음 식별자를 확인하세요.")
    if config.get("asset_root") != "/Game/CreatureAgent/ConceptTrials/" + identifier:
        raise ValueError("새 컨셉 시험 경로만 사용할 수 있습니다.")
    if config.get("target") != {"platform": "Windows", "engine": "5.8.3"}:
        raise ValueError("Windows UE 5.8.3 대상이 아닙니다.")
    if config.get("mode") not in {"demo", "production"}:
        raise ValueError("실행 모드를 확인하세요.")
    record = config.get("human", {})
    if not all(isinstance(record.get(key), str) and record[key].strip() for key in ("actor", "evidence")):
        raise ValueError("선택한 모델용 색상 텍스처와 내보내기 확인이 필요합니다.")
    values = config.get("scalars", {})
    if not isinstance(values, dict) or set(values) != set(VALUES):
        raise ValueError("컨셉 머티리얼 조절값을 확인하세요.")
    base = common()
    for name, value in values.items():
        _, low, high = base.SCALARS[name]
        if type(value) not in {int, float} or not math.isfinite(value) or not low <= value <= high:
            raise ValueError("머티리얼 조절값 범위 오류: " + name)
    if values["PreviewReveal"] != 0:
        raise ValueError("기본 드러남 값은 0이어야 합니다.")
    return config


def verify_bundle(folder):
    folder = Path(folder).resolve()
    config = json.loads((folder / "concept_config.json").read_text(encoding="utf-8"))
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if set(manifest.get("files", {})) != bundle_files(config):
        raise ValueError("묶음 파일 목록이 다릅니다. 다시 내보내세요.")
    for name, digest in manifest["files"].items():
        path = folder / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("묶음 파일이 변경됐습니다. 다시 내보내세요.")
    return validate_config(config)


def environment_report(ue, config=None):
    report = common().environment_report(ue)
    missing = list(report["missing_api"])
    for name in ("AssetImportTask", "TextureFactory", "Texture2D",
                 "MaterialExpressionTextureSampleParameter2D"):
        if not hasattr(ue, name):
            missing.append(name)
    for library, method in (("EditorAssetLibrary", "load_asset"), ("AssetTools", "import_asset_tasks")):
        if not hasattr(getattr(ue, library, None), method):
            missing.append(library + "." + method)
    for enum, value in (("MaterialSamplerType", "SAMPLERTYPE_COLOR"),
                        ("TextureCompressionSettings", "TC_DEFAULT")):
        if not hasattr(getattr(ue, enum, None), value):
            missing.append(enum + "." + value)
    if config and set(texture_files(config)) & {"roughness", "metallic"}:
        if not hasattr(ue, "MaterialExpressionComponentMask"):
            missing.append("MaterialExpressionComponentMask")
        for enum, value in (("MaterialSamplerType", "SAMPLERTYPE_MASKS"),
                            ("TextureCompressionSettings", "TC_MASKS"), ("MaterialProperty", "MP_METALLIC")):
            if not hasattr(getattr(ue, enum, None), value):
                missing.append(enum + "." + value)
    if config and 'normal' in texture_files(config):
        if not hasattr(ue,'MaterialExpressionConstant3Vector'):
            missing.append('MaterialExpressionConstant3Vector')
        for enum,value in (("MaterialSamplerType","SAMPLERTYPE_NORMAL"),
                           ("TextureCompressionSettings","TC_NORMALMAP"),("MaterialProperty","MP_NORMAL")):
            if not hasattr(getattr(ue,enum,None),value):
                missing.append(enum+'.'+value)
    report.update(missing_api=missing,
                  ready_for_creation_api=report["ready_for_creation_api"] and not missing)
    return report


def create_graph(ue, material, texture, config):
    base = common()
    material.set_editor_property("blend_mode", ue.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("shading_model", ue.MaterialShadingModel.MSM_DEFAULT_LIT)
    material.set_editor_property("translucency_lighting_mode", ue.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    material.set_editor_property("two_sided", True)
    material.set_editor_property("use_material_attributes", False)
    graph = base.Graph(ue, material)
    p = {name: graph.scalar(name, value) for name, value in config["scalars"].items()}
    textures = texture if isinstance(texture, dict) else {"color": texture}
    color = graph.node("MaterialExpressionTextureSampleParameter2D", parameter_name="ConceptColor",
                       texture=textures["color"], const_coordinate=0,
                       sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_COLOR)
    def mask(role):
        sampled = graph.node("MaterialExpressionTextureSampleParameter2D", parameter_name="Concept" + role.title(),
                             texture=textures[role], const_coordinate=0,
                             sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_MASKS)
        return graph.operation("ComponentMask", ("Input", sampled), r=True, g=False, b=False, a=False)
    roughness = p["Roughness"]
    if "roughness" in textures:
        roughness = graph.operation("Saturate", ("Input", graph.operation("Multiply",
                                    ("A", mask("roughness")), ("B", p["Roughness"]))))
    if "metallic" in textures:
        graph.property(mask("metallic"), "MP_METALLIC")
    if "normal" in textures:
        sampled=graph.node("MaterialExpressionTextureSampleParameter2D",parameter_name="SurfaceNormalDX",
                           texture=textures['normal'],const_coordinate=0,
                           sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_NORMAL)
        strength=graph.node("MaterialExpressionScalarParameter",parameter_name="NormalStrength",
                            default_value=config['normal_strength'],slider_min=0.0,slider_max=1.0,group="CreatureTrial")
        flat=graph.node("MaterialExpressionConstant3Vector",constant=ue.LinearColor(0,0,1,0))
        graph.property(graph.operation('LinearInterpolate',('A',flat),('B',sampled),('Alpha',strength)), 'MP_NORMAL')
    # RGB를 그대로 쓴다. 알파/밝기로 구멍·새 무늬·내부 장기를 추정하지 않는다.
    outline = graph.operation("Multiply", ("A", graph.node("MaterialExpressionFresnel")),
                              ("B", p["SilhouetteOpacity"]))
    opacity = graph.operation("LinearInterpolate", ("A", outline), ("B", p["MembraneOpacity"]),
                              ("Alpha", p["PreviewReveal"]))
    faint = graph.color("SilhouetteColor", "#040E1A")
    visible_color = graph.operation("LinearInterpolate", ("A", faint), ("B", color),
                                    ("Alpha", p["PreviewReveal"]))
    glow = graph.operation("Multiply", ("A", color), ("B", graph.operation("Multiply",
                           ("A", p["EmissionStrength"]), ("B", p["PreviewReveal"]))))
    faint_glow = graph.operation("Multiply", ("A", faint), ("B", graph.operation("Multiply",
                                ("A", outline), ("B", p["SilhouetteGlow"]))))
    emission = graph.operation("Add", ("A", glow), ("B", faint_glow))
    for node, output in ((visible_color, "MP_BASE_COLOR"), (emission, "MP_EMISSIVE_COLOR"),
                         (opacity, "MP_OPACITY"), (roughness, "MP_ROUGHNESS")):
        graph.property(node, output)
    ue.MaterialEditingLibrary.layout_material_expressions(material)
    return len(graph.nodes)


def create_assets(ue, folder, config, report, *, texture_paths=None):
    validate_config(config)
    if config["mode"] != "production":
        raise ValueError("모의 묶음으로 실제 에셋을 생성하지 않습니다.")
    root = config["asset_root"]
    files = texture_files(config)
    roles = [role for role in MAP_ASSETS if role in files]
    names = [*[MAP_ASSETS[role] for role in roles], "M_CreatureConcept", "MI_Concept_Initial", "MI_Concept_LookDevOnly"]
    paths = [root + "/" + name for name in names]
    if any(ue.EditorAssetLibrary.does_asset_exist(path) for path in paths):
        raise ValueError("같은 경로에 에셋이 있습니다. 기존 자료를 덮어쓰지 않습니다.")
    tools = ue.AssetToolsHelpers.get_asset_tools()
    textures = {}
    report.update(imported_objects=[], created_objects=[])
    for role, path in zip(roles, paths):
        task = ue.AssetImportTask()
        factory = ue.TextureFactory()
        compression = (ue.TextureCompressionSettings.TC_DEFAULT if role == "color" else
                       ue.TextureCompressionSettings.TC_NORMALMAP if role=='normal' else ue.TextureCompressionSettings.TC_MASKS)
        factory.set_editor_property("create_material", False)
        factory.set_editor_property("compression_settings", compression)
        filename=Path(folder)/files[role] if texture_paths is None else texture_paths[role]
        for key, value in {"filename": str(filename),
                           "destination_path": root, "destination_name": MAP_ASSETS[role], "automated": True,
                           "replace_existing": False, "replace_existing_settings": False,
                           "save": False, "async_": False, "factory": factory}.items():
            task.set_editor_property(key, value)
        report["import_attempted"] = True
        tools.import_asset_tasks([task])
        imported = [str(item) for item in task.get_editor_property("imported_object_paths")]
        report["imported_objects"].extend(imported)
        if len(imported) != 1 or imported[0].split(".")[0] != path:
            raise RuntimeError("맵 가져오기 결과를 확인하지 못했습니다: " + role + ". 자동 재시도하지 않습니다.")
        texture = ue.EditorAssetLibrary.load_asset(path)
        if not isinstance(texture, ue.Texture2D):
            raise RuntimeError("가져온 파일이 Texture2D가 아닙니다: " + role)
        texture.set_editor_property("srgb", role == "color")
        texture.set_editor_property("compression_settings", compression)
        texture.set_editor_property("virtual_texture_streaming", False)
        if role=='normal':
            texture.set_editor_property('flip_green_channel',False)
        textures[role] = texture
        report["created_objects"].append(path)
    material_index = len(roles)
    material = tools.create_asset(names[material_index], root, ue.Material, ue.MaterialFactoryNew())
    if material is None:
        raise RuntimeError("컨셉 머티리얼을 만들지 못했습니다.")
    report["created_objects"].append(paths[material_index])
    report["node_count"] = create_graph(ue, material, textures, config)
    errors = ue.MaterialEditingLibrary.recompile_material(material)
    if errors is None or isinstance(errors, (str, bytes)):
        raise RuntimeError("컴파일 결과를 확인하지 못했습니다.")
    report["compiler_errors"] = [str(error) for error in errors]
    if report["compiler_errors"]:
        raise RuntimeError("컨셉 머티리얼 컴파일 오류가 있습니다. 저장하지 않습니다.")
    assets = [*[textures[role] for role in roles], material]
    for name, path, reveal in zip(names[material_index + 1:], paths[material_index + 1:], (0.0, 1.0)):
        instance = tools.create_asset(name, root, ue.MaterialInstanceConstant, ue.MaterialInstanceConstantFactoryNew())
        if instance is None:
            raise RuntimeError("컨셉 머티리얼 인스턴스를 만들지 못했습니다.")
        report["created_objects"].append(path)
        ue.MaterialEditingLibrary.set_material_instance_parent(instance, material)
        if not ue.MaterialEditingLibrary.set_material_instance_scalar_parameter_value(instance, "PreviewReveal", reveal):
            raise RuntimeError("제작용 드러남 값을 설정하지 못했습니다.")
        ue.MaterialEditingLibrary.update_material_instance(instance)
        assets.append(instance)
    for path, asset in zip(paths, assets):
        if not ue.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("일부 새 에셋 저장에 실패했습니다. 결과를 확인하세요.")
        report["saved_assets"].append(path)
    report.update(status="created_needs_human_review", compile_result="no_errors_reported_by_editor",
                  scene_assignment="not_performed", concept_match="not_tested",
                  internal_light_geometry="not_created", ir_input="not_connected")


def run(folder, action):
    folder = Path(folder).resolve()
    report = {"schema": 1, "kind": "concept-uv-color-v1", "action": action,
              "status": "started", "saved_assets": [], "visual_review": "not_tested"}
    try:
        config = verify_bundle(folder)
        import unreal
        report.update(environment_report(unreal, config), kind=config["kind"])
        if not report["ready_for_creation_api"]:
            raise RuntimeError("Windows UE 5.8.3 또는 필수 API를 확인하지 못했습니다.")
        if action == "inspect":
            report["status"] = "environment_checked_no_assets_created"
        elif action == "create":
            create_assets(unreal, folder, config, report)
        else:
            raise ValueError("실행 종류를 확인하세요.")
    except Exception as error:
        report.update(status="failed_needs_human_review", error_type=type(error).__name__, message=str(error))
    target = folder / ("result_" + action + "_" + uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print("Creature Agent: " + report["status"] + " / " + str(target))
    return report
