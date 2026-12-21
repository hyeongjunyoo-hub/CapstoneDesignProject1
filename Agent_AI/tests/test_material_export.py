"""실제 UE·네트워크·키 없이 묶음 보존과 생성 실패 처리를 시험한다."""

import ast
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from material_export import builder, default_settings, export_bundle
from pipeline import Workflow


PINS = {"WorldPosition": set(), "TransformPosition": {"Input"}, "VectorParameter": set(),
        "ScalarParameter": set(), "DotProduct": {"A", "B"}, "Multiply": {"A", "B"}, "Add": {"A", "B"},
        "Sine": {"Input"}, "Power": {"Base", "Exp"}, "Constant": set(), "Saturate": {"Input"},
        "Subtract": {"A", "B"}, "LinearInterpolate": {"A", "B", "Alpha"}, "Fresnel": set()}


class Object:
    def __init__(self, kind="asset"):
        self.kind, self.props, self.inputs, self.outputs = kind, {}, {}, {}

    def set_editor_property(self, name, value):
        self.props[name] = value


class FakeUE:
    """노드 수식·실패 분기용 대역. 실제 에디터 호환성·화면 검증이 아니다."""
    def __init__(self, *, compile_errors=None, connection_ok=True, save_ok=True):
        self.assets, self.saved, self.nodes, self.compile_calls = {}, [], [], 0
        self.errors = [] if compile_errors is None else compile_errors
        self.connection_ok, self.save_ok = connection_ok, save_ok
        for name in builder.REQUIRED_CLASSES:
            setattr(self, name, type(name, (), {}))
        self.LinearColor = lambda *values: values
        self.SystemLibrary = SimpleNamespace(get_engine_version=lambda: "5.8.3-123+++UE5+Release-5.8")
        for name, values in {
            "MaterialProperty": ["MP_BASE_COLOR", "MP_EMISSIVE_COLOR", "MP_OPACITY", "MP_ROUGHNESS"],
            "MaterialPositionTransformSource": ["TRANSFORMPOSSOURCE_WORLD", "TRANSFORMPOSSOURCE_LOCAL"],
            "MaterialShadingModel": ["MSM_DEFAULT_LIT"], "BlendMode": ["BLEND_TRANSLUCENT"],
            "TranslucencyLightingMode": ["TLM_SURFACE_PER_PIXEL_LIGHTING"],
        }.items():
            setattr(self, name, SimpleNamespace(**{value: value for value in values}))
        self.MaterialEditingLibrary = SimpleNamespace(
            create_material_expression=self.expression, connect_material_expressions=self.connect,
            connect_material_property=self.output, recompile_material=self.compile,
            set_material_instance_parent=lambda instance, parent: instance.props.update(parent=parent),
            set_material_instance_scalar_parameter_value=self.scalar,
            update_material_instance=lambda _: None, layout_material_expressions=lambda _: None)
        self.EditorAssetLibrary = SimpleNamespace(does_asset_exist=lambda path: path in self.assets,
                                                  save_loaded_asset=self.save)
        self.AssetToolsHelpers = SimpleNamespace(get_asset_tools=lambda: SimpleNamespace(create_asset=self.create))

    def expression(self, material, klass, x, y):
        node = Object(klass.__name__.removeprefix("MaterialExpression"))
        if node.kind not in PINS:
            raise AssertionError("예상하지 않은 노드")
        self.nodes.append(node)
        return node

    def connect(self, source, output, target, pin):
        if pin not in PINS[target.kind] or not self.connection_ok:
            return False
        target.inputs[pin] = source
        return True

    def output(self, node, output, name):
        self.material.outputs[name] = node
        return True

    def compile(self, material):
        self.compile_calls += 1
        return self.errors

    def create(self, name, folder, klass, factory):
        obj = Object()
        self.assets[folder + "/" + name] = obj
        if name == "M_CreatureTrial":
            self.material = obj
        return obj

    def scalar(self, instance, name, value):
        instance.props[name] = value
        return True

    def save(self, asset, only_dirty):
        if self.save_ok:
            self.saved.append(asset)
        return self.save_ok


def evaluate(node, reveal):
    props = node.props
    inputs = {key: evaluate(value, reveal) for key, value in node.inputs.items()}
    if node.kind == "ScalarParameter":
        return reveal if props["parameter_name"] == "PreviewReveal" else props["default_value"]
    if node.kind == "VectorParameter":
        return props["default_value"][:3]
    if node.kind == "Constant":
        return props["r"]
    if node.kind == "WorldPosition":
        return (6.25, 0.0, 0.0)
    if node.kind == "TransformPosition":
        return inputs["Input"]
    if node.kind == "Fresnel":
        return 0.5

    def binary(a, b, operation):
        if isinstance(a, tuple) or isinstance(b, tuple):
            a = a if isinstance(a, tuple) else (a,) * 3
            b = b if isinstance(b, tuple) else (b,) * 3
            return tuple(operation(x, y) for x, y in zip(a, b))
        return operation(a, b)

    if node.kind == "DotProduct":
        return sum(a * b for a, b in zip(inputs["A"], inputs["B"]))
    if node.kind == "Sine":
        return math.sin(inputs["Input"] * 2 * math.pi / props["period"])
    if node.kind == "Saturate":
        return max(0.0, min(1.0, inputs["Input"]))
    if node.kind == "Power":
        return inputs["Base"] ** inputs["Exp"]
    if node.kind == "LinearInterpolate":
        return binary(inputs["A"], inputs["B"], lambda a, b: a + (b - a) * inputs["Alpha"])
    operations = {"Multiply": lambda a, b: a * b, "Add": lambda a, b: a + b, "Subtract": lambda a, b: a - b}
    return binary(inputs["A"], inputs["B"], operations[node.kind])


class MaterialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.flow = Workflow(self.folder, mode="demo")

    def tearDown(self):
        self.temp.cleanup()

    def config(self):
        # 임시 폴더·모의 UE 전용 구성이다. 실제 작업의 확인 기록을 만들지 않는다.
        folder, _ = export_bundle(self.flow, create_enabled=True, actor="모의 검토자", evidence="시험 설정 검토")
        config = builder.verify_bundle(folder)
        config["mode"] = "production"
        return config

    def test_bundle_allowlist_integrity_and_no_art_state_change(self):
        self.flow.draft("PROMPT_BODY_MUST_NOT_BE_IN_BUNDLE")
        before = self.flow.status()
        (self.folder / "api_key.txt").write_text("SECRET_MUST_NOT_BE_IN_BUNDLE")
        folder, archive = export_bundle(self.flow)
        config = builder.verify_bundle(folder)
        self.assertFalse(config["create_enabled"])
        after = self.flow.status()
        for field in ("stage", "revision", "prompt", "images", "attempts"):
            self.assertEqual(before[field], after[field])
        self.assertNotIn("concept_confirmation", after)
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(len(bundle.namelist()), 6)
            for name in bundle.namelist():
                self.assertEqual(Path(name).parts[0], config["id"])
                self.assertNotIn("..", Path(name).parts)
                text = bundle.read(name).decode("utf-8")
                self.assertNotIn("PROMPT_BODY_MUST_NOT_BE_IN_BUNDLE", text)
                self.assertNotIn("SECRET_MUST_NOT_BE_IN_BUNDLE", text)
                if name.endswith(".py"):
                    ast.parse(text, feature_version=(3, 11))
        second, _ = export_bundle(self.flow)
        self.assertNotEqual(folder, second)

    def test_creation_confirmation_required_and_demo_cannot_create(self):
        with self.assertRaises(ValueError):
            export_bundle(self.flow, create_enabled=True)
        folder, _ = export_bundle(self.flow, create_enabled=True, actor="모의 검토자", evidence="시험 설정 확인")
        ue = FakeUE()
        with self.assertRaises(ValueError):
            builder.create_assets(ue, builder.verify_bundle(folder), {})
        self.assertEqual(ue.assets, {})

    def test_probe_cannot_create_even_in_production_config(self):
        config = self.config()
        config["create_enabled"] = False
        ue = FakeUE()
        with self.assertRaises(ValueError):
            builder.create_assets(ue, config, {})
        self.assertEqual(ue.assets, {})

    def test_invalid_parameters_and_paths_fail_before_export_or_mutation(self):
        for change in (lambda s: s["scalars"].update(PreviewReveal=1),
                       lambda s: s["scalars"].update(EmissionStrength=float("nan")),
                       lambda s: s["scalars"].update(MembraneOpacity=True),
                       lambda s: s.update(palette=["#FFFFFF"] * 8)):
            settings = default_settings()
            change(settings)
            with self.assertRaises(ValueError):
                export_bundle(self.flow, settings=settings)
        config = self.config()
        config["asset_root"] = "/Game/ExistingAssets"
        ue = FakeUE()
        with self.assertRaises(ValueError):
            builder.create_assets(ue, config, {})
        self.assertEqual(ue.assets, {})

    def test_changed_config_or_script_is_rejected(self):
        for name in ("material_config.json", "02_create_material.py", "ue_material_builder.py"):
            folder, _ = export_bundle(self.flow)
            (folder / name).write_text("changed")
            with self.assertRaises(ValueError):
                builder.verify_bundle(folder)

    def test_environment_probe_checks_os_patch_and_api_without_mutations(self):
        ue = FakeUE()
        with patch.object(builder.platform, "system", return_value="Windows"):
            self.assertTrue(builder.environment_report(ue)["ready_for_creation_api"])
            ue.SystemLibrary.get_engine_version = lambda: "5.8.2"
            self.assertFalse(builder.environment_report(ue)["ready_for_creation_api"])
            ue.SystemLibrary.get_engine_version = lambda: "5.8.3"
            del ue.MaterialExpressionSine
            self.assertIn("MaterialExpressionSine", builder.environment_report(ue)["missing_api"])
        with patch.object(builder.platform, "system", return_value="Darwin"):
            self.assertFalse(builder.environment_report(FakeUE())["ready_for_creation_api"])
        self.assertEqual(ue.assets, {})

    def test_graph_has_faint_initial_and_separate_visible_preview(self):
        config = self.config()
        ue, report = FakeUE(), {}
        builder.create_assets(ue, config, report)
        self.assertEqual(report["status"], "created_needs_human_review")
        self.assertEqual(len(ue.saved), 3)
        self.assertEqual(ue.assets[config["asset_root"] + "/MI_Creature_Initial"].props["PreviewReveal"], 0)
        self.assertEqual(ue.assets[config["asset_root"] + "/MI_Creature_LookDevOnly"].props["PreviewReveal"], 1)
        opacity = ue.material.outputs["MP_OPACITY"]
        self.assertAlmostEqual(evaluate(opacity, 0), 0.02)
        self.assertGreater(evaluate(opacity, 1), evaluate(opacity, 0))
        emission = ue.material.outputs["MP_EMISSIVE_COLOR"]
        self.assertGreater(max(evaluate(emission, 1)), max(evaluate(emission, 0)) * 100)
        self.assertEqual(len([node for node in ue.nodes if node.props.get("parameter_name", "").startswith("RampColor")]), 8)

    def test_existing_asset_blocks_all_creation_and_saves(self):
        config = self.config()
        ue = FakeUE()
        original = Object()
        ue.assets[config["asset_root"] + "/MI_Creature_Initial"] = original
        with self.assertRaises(ValueError):
            builder.create_assets(ue, config, {})
        self.assertEqual(list(ue.assets.values()), [original])
        self.assertEqual(ue.saved, [])

    def test_connection_compile_or_save_failure_never_reports_success(self):
        config = self.config()
        for ue in (FakeUE(connection_ok=False), FakeUE(compile_errors=["mock shader error"]), FakeUE(save_ok=False)):
            report = {}
            with self.assertRaises(RuntimeError):
                builder.create_assets(ue, config, report)
            self.assertNotIn("status", report)
            self.assertEqual(ue.saved, [])
        self.assertEqual(ue.compile_calls, 1)

    def test_execution_report_keeps_environment_only_and_failure_explicit(self):
        folder, _ = export_bundle(self.flow)
        with patch.dict(sys.modules, {"unreal": FakeUE()}), patch.object(builder.platform, "system", return_value="Windows"):
            with patch("builtins.print"):
                inspect = builder.run(folder, "inspect")
                create = builder.run(folder, "create")
        self.assertEqual(inspect["status"], "environment_checked_no_assets_created")
        self.assertEqual(create["status"], "failed_needs_human_review")
        self.assertEqual(create["saved_assets"], [])
        self.assertEqual(len(list(folder.glob("result_*.json"))), 2)

    def test_console_probe_and_cancel_need_no_credentials_or_api(self):
        answers = iter(["2"])
        app = ConsoleApp(root=self.folder, mode="demo", read=lambda _: next(answers), write=lambda _: None)
        app.export_material(self.flow)
        before = copy.deepcopy(self.flow.status())
        answers = iter(["3", "", ""])
        app.read = lambda _: next(answers)
        app.export_material(self.flow)
        self.assertEqual(self.flow.status(), before)
        self.assertFalse((self.folder / "실행기록").exists())


if __name__ == "__main__":
    unittest.main()
