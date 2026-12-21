"""Windows UE 5.8.3 에디터용 머티리얼 제작 시험. 단독 배포를 위해 표준 라이브러리만 사용한다."""

import hashlib
import json
import math
from pathlib import Path
import platform
import re
from datetime import datetime, timezone
from uuid import uuid4


ENGINE = "5.8.3"
SCALARS = {
    "BandFrequency": (0.04, 0.001, 1.0), "BandPhase": (0.0, -100.0, 100.0),
    "PatternContrast": (2.0, 0.1, 16.0), "MembraneOpacity": (0.16, 0.0, 1.0),
    "PatternOpacity": (0.3, 0.0, 1.0), "EmissionStrength": (3.0, 0.0, 50.0),
    "Roughness": (0.2, 0.01, 1.0), "SilhouetteOpacity": (0.04, 0.0, 0.2),
    "SilhouetteGlow": (0.03, 0.0, 0.2), "PreviewReveal": (0.0, 0.0, 1.0),
}
PALETTE = ["#000000", "#05101E", "#183E6C", "#425EA8", "#8676C6", "#D4A498", "#F2CA70", "#FFFAEC"]
REQUIRED_CLASSES = ["LinearColor", "Material", "MaterialFactoryNew", "MaterialInstanceConstant", "MaterialInstanceConstantFactoryNew",
    "MaterialExpressionWorldPosition", "MaterialExpressionTransformPosition", "MaterialExpressionVectorParameter",
    "MaterialExpressionScalarParameter", "MaterialExpressionDotProduct", "MaterialExpressionMultiply",
    "MaterialExpressionAdd", "MaterialExpressionSine", "MaterialExpressionPower", "MaterialExpressionConstant",
    "MaterialExpressionSaturate", "MaterialExpressionSubtract", "MaterialExpressionLinearInterpolate", "MaterialExpressionFresnel"]


def defaults():
    return {"pattern": "bands", "scalars": {name: values[0] for name, values in SCALARS.items()},
            "palette": list(PALETTE), "silhouette_color": "#040E1A"}


def validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) != {"pattern", "scalars", "palette", "silhouette_color"}:
        raise ValueError("머티리얼 설정 형식을 확인하세요.")
    if settings["pattern"] != "bands":
        raise ValueError("첫 생성 도구는 띠 무늬 시험만 지원합니다. 전시 무늬 종류 확정은 아닙니다.")
    scalars = settings["scalars"]
    if not isinstance(scalars, dict) or set(scalars) != set(SCALARS):
        raise ValueError("지원하는 머티리얼 조절값과 다릅니다.")
    for name, (_, minimum, maximum) in SCALARS.items():
        value = scalars[name]
        if type(value) not in {int, float} or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(f"{name}은 {minimum}~{maximum} 범위의 숫자여야 합니다.")
    if scalars["PreviewReveal"] != 0:
        raise ValueError("생성 기본값의 PreviewReveal은 0이어야 합니다. 전체 드러남은 제작 검토용 인스턴스에서만 켭니다.")
    if not isinstance(settings["palette"], list) or len(settings["palette"]) != 8:
        raise ValueError("색 램프는 8개 색으로 지정하세요.")
    for color in [*settings["palette"], settings["silhouette_color"]]:
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise ValueError("색은 #RRGGBB 형식이어야 합니다.")
    if settings["palette"][0].lower() != "#000000":
        raise ValueError("색 램프의 첫 색은 기획서 기준 순수 검정이어야 합니다.")
    return settings


def validate_config(config):
    if not isinstance(config, dict) or config.get("schema") != 1 or config.get("target") != {"platform": "Windows", "engine": ENGINE}:
        raise ValueError("Windows UE 5.8.3 대상 설정이 아닙니다.")
    identifier = config.get("id", "")
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("생성 묶음 식별자를 확인하세요.")
    if config.get("asset_root") != "/Game/CreatureAgent/MaterialTrials/" + identifier:
        raise ValueError("새 머티리얼 시험 전용 경로만 허용합니다.")
    if config.get("mode") not in {"demo", "production"} or type(config.get("create_enabled")) is not bool:
        raise ValueError("실행 모드·생성 확인 상태가 올바르지 않습니다.")
    validate_settings(config.get("settings"))
    if config["create_enabled"]:
        human = config.get("human", {})
        if not isinstance(human, dict) or not isinstance(human.get("actor"), str) or not human["actor"].strip() or not isinstance(human.get("evidence"), str) or not human["evidence"].strip():
            raise ValueError("머티리얼 시험 생성 확인 기록이 필요합니다.")
    return config


def verify_bundle(folder):
    folder = Path(folder).resolve()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    expected = {"material_config.json", "ue_material_builder.py", "01_check_environment.py", "02_create_material.py"}
    if set(manifest.get("files", {})) != expected:
        raise ValueError("내보낸 파일 목록과 다릅니다. Agent에서 새 묶음을 내보내세요.")
    for name, digest in manifest["files"].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError("내보낸 파일이 변경됐습니다. Agent에서 설정을 검토하고 새 묶음을 내보내세요.")
    return validate_config(json.loads((folder / "material_config.json").read_text(encoding="utf-8")))


def environment_report(ue):
    engine = str(ue.SystemLibrary.get_engine_version())
    system = platform.system()
    missing = [name for name in REQUIRED_CLASSES if not hasattr(ue, name)]
    required = {
        "MaterialEditingLibrary": ["create_material_expression", "connect_material_expressions", "connect_material_property",
            "recompile_material", "set_material_instance_parent", "set_material_instance_scalar_parameter_value",
            "update_material_instance", "layout_material_expressions"],
        "EditorAssetLibrary": ["does_asset_exist", "save_loaded_asset"],
        "AssetToolsHelpers": ["get_asset_tools"],
    }
    for name, methods in required.items():
        library = getattr(ue, name, None)
        missing.extend(name + "." + method for method in methods if not hasattr(library, method))
    enums = {"MaterialProperty": ["MP_BASE_COLOR", "MP_EMISSIVE_COLOR", "MP_OPACITY", "MP_ROUGHNESS"],
             "MaterialPositionTransformSource": ["TRANSFORMPOSSOURCE_WORLD", "TRANSFORMPOSSOURCE_LOCAL"],
             "MaterialShadingModel": ["MSM_DEFAULT_LIT"], "BlendMode": ["BLEND_TRANSLUCENT"],
             "TranslucencyLightingMode": ["TLM_SURFACE_PER_PIXEL_LIGHTING"]}
    for name, values in enums.items():
        enum = getattr(ue, name, None)
        missing.extend(name + "." + value for value in values if not hasattr(enum, value))
    substrate = "not_reported"
    if hasattr(ue.SystemLibrary, "get_console_variable_int_value"):
        try:
            substrate = ue.SystemLibrary.get_console_variable_int_value("r.Substrate")
        except Exception:
            substrate = "not_reported"
    version = re.match(r"^(\d+\.\d+\.\d+)(?:\D|$)", engine)
    return {"platform": system, "engine_version": engine, "target_engine": ENGINE, "substrate_cvar": substrate,
            "missing_api": missing, "ready_for_creation_api": system == "Windows" and version is not None
            and version.group(1) == ENGINE and not missing, "visual_review": "not_tested",
            "scene_assignment": "not_performed", "ir_input": "not_connected", "performance": "not_tested"}


def linear_color(ue, value):
    rgb = [int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    rgb = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4 for channel in rgb]
    return ue.LinearColor(*rgb, 1.0)


class Graph:
    def __init__(self, ue, material):
        self.ue, self.material, self.nodes = ue, material, []

    def node(self, name, **properties):
        node = self.ue.MaterialEditingLibrary.create_material_expression(
            self.material, getattr(self.ue, name), -1200 + (len(self.nodes) % 6) * 220, (len(self.nodes) // 6) * 180)
        if node is None:
            raise RuntimeError("머티리얼 노드를 만들지 못했습니다: " + name)
        for key, value in properties.items():
            node.set_editor_property(key, value)
        self.nodes.append(node)
        return node

    def connect(self, source, target, input_name):
        if not self.ue.MaterialEditingLibrary.connect_material_expressions(source, "", target, input_name):
            raise RuntimeError("머티리얼 노드 연결에 실패했습니다: " + input_name)

    def operation(self, name, *inputs, **properties):
        node = self.node("MaterialExpression" + name, **properties)
        for key, source in inputs:
            self.connect(source, node, key)
        return node

    def constant(self, value):
        return self.node("MaterialExpressionConstant", r=float(value))

    def scalar(self, name, value):
        _, minimum, maximum = SCALARS[name]
        return self.node("MaterialExpressionScalarParameter", parameter_name=name, default_value=float(value),
                         slider_min=float(minimum), slider_max=float(maximum), group="CreatureTrial")

    def color(self, name, value):
        return self.node("MaterialExpressionVectorParameter", parameter_name=name,
                         default_value=linear_color(self.ue, value), group="CreatureColors")

    def property(self, node, name):
        if not self.ue.MaterialEditingLibrary.connect_material_property(node, "", getattr(self.ue.MaterialProperty, name)):
            raise RuntimeError("머티리얼 출력 연결에 실패했습니다: " + name)


def create_graph(ue, material, settings):
    validate_settings(settings)
    material.set_editor_property("blend_mode", ue.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("shading_model", ue.MaterialShadingModel.MSM_DEFAULT_LIT)
    material.set_editor_property("translucency_lighting_mode", ue.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    material.set_editor_property("two_sided", True)
    material.set_editor_property("use_material_attributes", False)
    graph = Graph(ue, material)
    p = {name: graph.scalar(name, value) for name, value in settings["scalars"].items()}
    world = graph.node("MaterialExpressionWorldPosition")
    local = graph.operation("TransformPosition", ("Input", world),
        transform_source_type=ue.MaterialPositionTransformSource.TRANSFORMPOSSOURCE_WORLD,
        transform_type=ue.MaterialPositionTransformSource.TRANSFORMPOSSOURCE_LOCAL)
    direction = graph.node("MaterialExpressionVectorParameter", parameter_name="BandDirection",
                           default_value=ue.LinearColor(1.0, 0.0, 0.0, 0.0), group="CreatureTrial")
    axis = graph.operation("DotProduct", ("A", local), ("B", direction))
    phase = graph.operation("Add", ("A", graph.operation("Multiply", ("A", axis), ("B", p["BandFrequency"]))), ("B", p["BandPhase"]))
    wave = graph.operation("Sine", ("Input", phase), period=1.0)
    positive = graph.operation("Add", ("A", graph.operation("Multiply", ("A", wave), ("B", graph.constant(0.5)))), ("B", graph.constant(0.5)))
    pattern = graph.operation("Power", ("Base", graph.operation("Saturate", ("Input", positive))), ("Exp", p["PatternContrast"]))
    colors = [graph.color("RampColor" + str(index), color) for index, color in enumerate(settings["palette"])]
    ramp = colors[0]
    scaled = graph.operation("Multiply", ("A", pattern), ("B", graph.constant(len(colors) - 1)))
    for index in range(1, len(colors)):
        alpha = graph.operation("Saturate", ("Input", graph.operation("Subtract", ("A", scaled), ("B", graph.constant(index - 1)))))
        ramp = graph.operation("LinearInterpolate", ("A", ramp), ("B", colors[index]), ("Alpha", alpha))
    fresnel = graph.node("MaterialExpressionFresnel")
    silhouette = graph.color("SilhouetteColor", settings["silhouette_color"])
    faint_alpha = graph.operation("Multiply", ("A", fresnel), ("B", p["SilhouetteOpacity"]))
    bright_alpha = graph.operation("Saturate", ("Input", graph.operation("Add", ("A", p["MembraneOpacity"]),
        ("B", graph.operation("Multiply", ("A", pattern), ("B", p["PatternOpacity"]))))))
    opacity = graph.operation("LinearInterpolate", ("A", faint_alpha), ("B", bright_alpha), ("Alpha", p["PreviewReveal"]))
    base = graph.operation("LinearInterpolate", ("A", silhouette), ("B", ramp), ("Alpha", p["PreviewReveal"]))
    faint_emission = graph.operation("Multiply", ("A", silhouette), ("B", graph.operation("Multiply", ("A", fresnel), ("B", p["SilhouetteGlow"]))))
    bright_emission = graph.operation("Multiply", ("A", ramp), ("B", graph.operation("Multiply", ("A", pattern),
        ("B", graph.operation("Multiply", ("A", p["EmissionStrength"]), ("B", p["PreviewReveal"]))))))
    emission = graph.operation("Add", ("A", faint_emission), ("B", bright_emission))
    for node, name in ((base, "MP_BASE_COLOR"), (emission, "MP_EMISSIVE_COLOR"), (opacity, "MP_OPACITY"), (p["Roughness"], "MP_ROUGHNESS")):
        graph.property(node, name)
    ue.MaterialEditingLibrary.layout_material_expressions(material)
    return len(graph.nodes)


def create_assets(ue, config, report):
    validate_config(config)
    if config["mode"] != "production" or not config["create_enabled"]:
        raise ValueError("이 묶음은 환경 확인용 또는 모의 파일입니다. Agent에서 실제 생성용 묶음을 확인 후 새로 내보내세요.")
    folder = config["asset_root"]
    names = ["M_CreatureTrial", "MI_Creature_Initial", "MI_Creature_LookDevOnly"]
    paths = [folder + "/" + name for name in names]
    if any(ue.EditorAssetLibrary.does_asset_exist(path) for path in paths):
        raise ValueError("같은 생성 경로에 에셋이 있습니다. 기존 파일을 덮어쓰지 않습니다. 새 묶음을 내보내세요.")
    tools = ue.AssetToolsHelpers.get_asset_tools()
    material = tools.create_asset(names[0], folder, ue.Material, ue.MaterialFactoryNew())
    if material is None:
        raise RuntimeError("새 머티리얼을 만들지 못했습니다.")
    report["created_objects"] = [paths[0]]
    report["node_count"] = create_graph(ue, material, config["settings"])
    errors = ue.MaterialEditingLibrary.recompile_material(material)
    if errors is None or isinstance(errors, (str, bytes)):
        raise RuntimeError("컴파일 결과를 확인할 수 없습니다. 저장하지 않습니다.")
    report["compiler_errors"] = [str(error) for error in errors]
    if report["compiler_errors"]:
        raise RuntimeError("머티리얼 컴파일 오류가 있습니다. 새 에셋은 저장하지 않았습니다.")
    instances = []
    for name, path, reveal in zip(names[1:], paths[1:], (0.0, 1.0)):
        instance = tools.create_asset(name, folder, ue.MaterialInstanceConstant, ue.MaterialInstanceConstantFactoryNew())
        if instance is None:
            raise RuntimeError("새 머티리얼 인스턴스를 만들지 못했습니다.")
        report["created_objects"].append(path)
        ue.MaterialEditingLibrary.set_material_instance_parent(instance, material)
        if not ue.MaterialEditingLibrary.set_material_instance_scalar_parameter_value(instance, "PreviewReveal", reveal):
            raise RuntimeError("인스턴스의 제작용 드러남 조절값을 설정하지 못했습니다.")
        ue.MaterialEditingLibrary.update_material_instance(instance)
        instances.append(instance)
    report["saved_assets"] = []
    for asset, path in zip([material, *instances], paths):
        if not ue.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("새 에셋 저장에 실패했습니다. 결과 보고서를 확인하세요.")
        report["saved_assets"].append(path)
    report.update(status="created_needs_human_review", compile_result="no_errors_reported_by_editor",
                  project_settings_changed=False, visual_review="not_tested", performance="not_tested")


def run(folder, action):
    folder = Path(folder).resolve()
    report = {"schema": 1, "action": action, "status": "started", "at": datetime.now(timezone.utc).isoformat(),
              "saved_assets": [], "visual_review": "not_tested"}
    try:
        config = verify_bundle(folder)
        import unreal
        report.update(environment_report(unreal))
        if not report["ready_for_creation_api"]:
            raise RuntimeError("Windows UE 5.8.3 또는 필요한 에디터 API를 확인하지 못했습니다. 에셋을 생성하지 않았습니다.")
        if action == "inspect":
            report["status"] = "environment_checked_no_assets_created"
        elif action == "create":
            create_assets(unreal, config, report)
        else:
            raise ValueError("알 수 없는 실행입니다.")
    except Exception as error:
        report.update(status="failed_needs_human_review", error_type=type(error).__name__, message=str(error))
    target = folder / ("result_" + action + "_" + uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print("Creature Agent: " + report["status"] + " / " + str(target))
    print("실제 생물 적용·조명·부분 드러남·성능은 사람이 확인해야 합니다. 결과를 Agent에 가져와 검토하세요.")
    return report
