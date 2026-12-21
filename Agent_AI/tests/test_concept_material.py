"""컨셉-모델-색상 텍스처 연결·보존·취소·UE 실패 분기의 오프라인 시험."""

import copy
import importlib.util
import json
from pathlib import Path
import shlex
import shutil
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from concept_material import concept_sources, discover_meshy_maps, export_concept_bundle, inspect_color_png
from pipeline import Workflow
from test_material_export import FakeUE, Object


def png(rgb):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0 if len(rgb) == 1 else 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + bytes(rgb))) + chunk(b"IEND", b""))


class ImportTask(Object):
    def get_editor_property(self, name):
        return self.props[name]


class Texture(Object):
    pass


class ConceptUE(FakeUE):
    def __init__(self, *, import_ok=True, **kwargs):
        super().__init__(**kwargs)
        self.import_ok, self.import_calls, self.import_log = import_ok, 0, []
        self.AssetImportTask = lambda: ImportTask("import")
        self.TextureFactory = lambda: Object("factory")
        self.Texture2D = Texture
        self.MaterialExpressionTextureSampleParameter2D = type("MaterialExpressionTextureSampleParameter2D", (), {})
        self.MaterialExpressionComponentMask = type("MaterialExpressionComponentMask", (), {})
        self.MaterialProperty.MP_METALLIC = "MP_METALLIC"
        self.MaterialSamplerType = SimpleNamespace(SAMPLERTYPE_COLOR="color", SAMPLERTYPE_MASKS="masks")
        self.TextureCompressionSettings = SimpleNamespace(TC_DEFAULT="default", TC_MASKS="masks")
        self.AssetTools = SimpleNamespace(import_asset_tasks=self.import_tasks)
        self.AssetToolsHelpers = SimpleNamespace(get_asset_tools=lambda: SimpleNamespace(
            create_asset=self.create, import_asset_tasks=self.import_tasks))
        self.EditorAssetLibrary.load_asset = lambda path: self.assets.get(path)

    def expression(self, material, klass, x, y):
        if klass.__name__ in {"MaterialExpressionTextureSampleParameter2D", "MaterialExpressionComponentMask"}:
            node = Object(klass.__name__.removeprefix("MaterialExpression"))
            self.nodes.append(node)
            return node
        return super().expression(material, klass, x, y)

    def connect(self, source, output, target, pin):
        if target.kind == "ComponentMask":
            if pin != "Input" or not self.connection_ok:
                return False
            target.inputs[pin] = source
            return True
        return super().connect(source, output, target, pin)

    def create(self, name, folder, klass, factory):
        obj = super().create(name, folder, klass, factory)
        if name == "M_CreatureConcept":
            self.material = obj
        return obj

    def import_tasks(self, tasks):
        self.import_calls += 1
        task = tasks[0]
        self.import_log.append(dict(task.props))
        self.assert_import_policy = {name: task.props[name] for name in (
            "replace_existing", "replace_existing_settings", "save", "async_")}
        path = task.props["destination_path"] + "/" + task.props["destination_name"]
        task.props["imported_object_paths"] = [path + "." + task.props["destination_name"]] if self.import_ok else []
        if self.import_ok:
            self.assets[path] = Texture("texture")


class ConceptMaterialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "job").mkdir()
        self.flow = Workflow(self.root / "job", mode="demo")
        class ImageTool:
            tool_id, mode = "fixture-image", "demo"
            def generate(self, *, prompt, output_dir):
                path = output_dir / "concept.png"
                path.write_bytes(png((20, 70, 150)))
                return [path]
        self.flow.draft("오프라인 컨셉 시험")
        self.flow.confirm_concept("모의 사용자", "시험")
        self.flow.authorize_generation("fixture-image", 1, "1", "모의 사용자", "시험")
        self.flow.generate(ImageTool())
        self.flow.select_image(0, "모의 사용자", "시험")
        model = self.root / "creature.fbx"
        model.write_bytes(b"offline model fixture")
        self.flow.receive_model(model, [], "Meshy", "모의 사용자", "시험")
        self.observations = {"schema": "local-fbx-inspection-v1", "meshes": [{"faces": 1,
            "material_slots": 1, "uv_sets": [{"exists": True, "values": 3,
            "mapped_corners": 3, "invalid_mapping_indices": 0, "nonfinite_values": 0}]}],
            "warnings": ["모의 열린 막 확인 필요"], "loader_warnings": []}
        self.inspect()
        self.color = self.root / "BaseColor.png"
        self.color.write_bytes(png((180, 90, 30)))

    def tearDown(self):
        self.temp.cleanup()

    def inspect(self):
        observations = copy.deepcopy(self.observations)
        class Inspector:
            tool_id, mode = "fixture-inspector", "demo"
            def inspect(self, *, entrypoint):
                return {"observations": observations, "unverified": ["컨셉 일치 미검증"]}
        # 테스트 fixture에서만 새 보고서 준비 단계를 사용한다.
        if self.flow.status()["stage"] != "inspection_ready":
            with self.flow.edit() as state:
                state["stage"] = "inspection_ready"
                self.flow.save(state, "offline_fixture_inspection")
        self.flow.inspect(Inspector())

    def exported(self):
        folder, archive = export_concept_bundle(self.flow, self.color, actor="모의 사용자", evidence="시험 설정 확인")
        spec = importlib.util.spec_from_file_location("fixture_exported_builder", folder / "ue_concept_material_builder.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        return folder, archive, builder

    def meshy_maps(self):
        folder = self.root / "meshy download"
        folder.mkdir()
        for suffix, values in (("", (20, 90, 140)), ("_roughness", (80,)),
                               ("_metallic", (0,)), ("_metallic_roughness", (255, 80, 0))):
            (folder / ("Jelly_texture" + suffix + ".png")).write_bytes(png(values))
        shutil.copyfile(self.flow.checked(self.flow.status()["model"]["entrypoint"]), folder / "download.fbx")
        return folder

    def export_maps(self, location):
        folder, archive = export_concept_bundle(self.flow, location, actor="모의 사용자", evidence="맵 선택 시험")
        spec = importlib.util.spec_from_file_location("fixture_maps_builder", folder / "ue_concept_material_builder.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        return folder, archive, builder

    def production(self):
        folder, archive, builder = self.exported()
        config = builder.verify_bundle(folder)
        config["mode"] = "production"  # 임시 폴더·모의 UE에서만 실제 분기 시험
        return folder, builder, config

    def test_binding_originals_and_existing_inspection_are_preserved(self):
        before = self.flow.status()
        color_bytes = self.color.read_bytes()
        folder, archive, builder = self.exported()
        config = builder.verify_bundle(folder)
        after = self.flow.status()
        for key in ("stage", "revision", "images", "selected", "image_selection", "model", "report", "attempts"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(config["source"]["model"], before["model"]["entrypoint"])
        self.assertEqual(config["source"]["concept"], before["selected"])
        self.assertEqual(config["source"]["structure_warnings"], self.observations["warnings"])
        self.assertEqual((folder / "concept_color.png").read_bytes(), color_bytes)
        self.assertEqual(self.color.read_bytes(), color_bytes)
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(len(bundle.namelist()), 9)
            self.assertTrue(all(Path(name).parts[0] == config["id"] for name in bundle.namelist()))
            self.assertFalse(any(name.endswith(".fbx") for name in bundle.namelist()))

    def test_no_uv_invalid_mapping_or_multiple_slots_blocks_without_state_change(self):
        for key, value in (("uv_sets", []), ("material_slots", 2),
                           ("uv_sets", [{"exists": True, "values": 3, "mapped_corners": 3,
                                         "invalid_mapping_indices": 1, "nonfinite_values": 0}])):
            self.observations["meshes"][0] = {"faces": 1, "material_slots": 1, "uv_sets": [{
                "exists": True, "values": 3, "mapped_corners": 3, "invalid_mapping_indices": 0, "nonfinite_values": 0}]}
            self.observations["meshes"][0][key] = value
            self.inspect()
            before = self.flow.status()
            with self.assertRaises(ValueError):
                export_concept_bundle(self.flow, self.color, actor="모의 사용자", evidence="시험")
            self.assertEqual(before, self.flow.status())
            self.assertFalse((self.flow.folder / "머티리얼_내보내기").exists())

    def test_wrong_png_or_concept_picture_is_not_accepted_as_uv_texture(self):
        before = self.flow.status()
        with self.assertRaises(ValueError):
            export_concept_bundle(self.flow, self.flow.checked(before["selected"]), actor="모의 사용자", evidence="시험")
        self.color.write_bytes(b"not png")
        with self.assertRaises(ValueError):
            export_concept_bundle(self.flow, self.color, actor="모의 사용자", evidence="시험")
        self.assertEqual(before, self.flow.status())

    def test_changed_bound_concept_or_model_is_not_silently_reused(self):
        for field in ("selected", "model"):
            with self.subTest(field=field):
                state = self.flow.status()
                artifact = state["selected"] if field == "selected" else state["model"]["entrypoint"]
                path = self.flow.checked(artifact)
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                with self.assertRaises(ValueError):
                    concept_sources(self.flow)
                path.write_bytes(original)

    def test_changed_bundle_file_is_rejected_including_texture_and_guide(self):
        for name in ("concept_color.png", "concept_reference.png", "사용방법.md", "concept_config.json", "ue_material_builder.py"):
            folder, _, builder = self.exported()
            with (folder / name).open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaises(ValueError):
                builder.verify_bundle(folder)

    def test_texture_drives_color_without_procedural_stripes_or_color_ramp(self):
        folder, builder, config = self.production()
        ue, report = ConceptUE(), {"saved_assets": []}
        builder.create_assets(ue, folder, config, report)
        textures = [n for n in ue.nodes if n.kind == "TextureSampleParameter2D"]
        self.assertEqual(len(textures), 1)
        self.assertEqual(textures[0].props["const_coordinate"], 0)
        self.assertIs(textures[0].props["texture"], ue.assets[config["asset_root"] + "/T_ConceptColor"])
        self.assertFalse(any(n.kind in {"Sine", "WorldPosition"} for n in ue.nodes))
        self.assertFalse(any(n.props.get("parameter_name", "").startswith("RampColor") for n in ue.nodes))
        self.assertEqual(ue.material.outputs["MP_BASE_COLOR"].inputs["B"], textures[0])
        self.assertEqual(ue.assert_import_policy, {"replace_existing": False, "replace_existing_settings": False,
                                                "save": False, "async_": False})
        self.assertEqual(len(ue.saved), 4)
        self.assertEqual(report["concept_match"], "not_tested")

    def test_conflict_demo_import_and_compile_failures_never_pass(self):
        folder, builder, config = self.production()
        ue = ConceptUE()
        config["mode"] = "demo"
        with self.assertRaises(ValueError):
            builder.create_assets(ue, folder, config, {"saved_assets": []})
        self.assertEqual(ue.import_calls, 0)
        config["mode"] = "production"
        ue.assets[config["asset_root"] + "/MI_Concept_Initial"] = Object()
        with self.assertRaises(ValueError):
            builder.create_assets(ue, folder, config, {"saved_assets": []})
        self.assertEqual(ue.import_calls, 0)
        for ue in (ConceptUE(import_ok=False), ConceptUE(compile_errors=["fixture shader error"]),
                   ConceptUE(connection_ok=False), ConceptUE(save_ok=False)):
            report = {"saved_assets": []}
            with self.assertRaises(RuntimeError):
                builder.create_assets(ue, folder, config, report)
            self.assertNotIn("status", report)
            self.assertEqual(ue.saved, [])
            self.assertEqual(ue.import_calls, 1)

    def test_probe_never_imports_and_missing_api_or_version_blocks(self):
        folder, _, builder = self.exported()
        ue = ConceptUE()
        with patch("platform.system", return_value="Windows"), patch.dict(sys.modules, {"unreal": ue}), patch("builtins.print"):
            result = builder.run(folder, "inspect")
            self.assertEqual(result["status"], "environment_checked_no_assets_created")
            self.assertEqual(ue.import_calls, 0)
            del ue.MaterialExpressionTextureSampleParameter2D
            self.assertFalse(builder.environment_report(ue)["ready_for_creation_api"])
        self.assertEqual(ue.assets, {})

    def test_console_selected_texture_and_cancel_do_not_require_credentials(self):
        before = self.flow.status()
        answers = iter(["1", str(self.color), "", ""])
        output = []
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=output.append)
        app.export_material(self.flow)
        self.assertEqual(before, self.flow.status())
        self.assertFalse((self.flow.folder / "머티리얼_내보내기").exists())
        self.assertTrue(any("BaseColor" in line for line in output))

    def test_console_export_reuses_operator_and_records_selected_parameters(self):
        answers = iter(["1", str(self.color), "2", "0.1", "", "확인"])
        questions = []
        def read(question):
            questions.append(question)
            return next(answers)
        app = ConsoleApp(root=self.root, mode="demo", read=read, write=lambda _: None)
        app.actor_name = "모의 사용자"
        before = self.flow.status()
        app.export_material(self.flow)
        after = self.flow.status()
        record = after["material_exports"][-1]
        archive = self.flow.checked(record["archive"])
        with zipfile.ZipFile(archive) as bundle:
            config = json.loads(bundle.read(record["id"] + "/concept_config.json"))
        self.assertEqual(config["scalars"]["EmissionStrength"], 0.1)
        self.assertEqual(config["human"]["actor"], "모의 사용자")
        self.assertEqual(before["stage"], after["stage"])
        self.assertFalse(app.credentials.registered)
        self.assertFalse(any("이름" in question or "팀 의견" in question for question in questions))

    def test_meshy_folder_preserves_separate_and_packed_maps_with_model_binding(self):
        location = self.meshy_maps()
        before = self.flow.status()
        raw = {path.name: path.read_bytes() for path in location.iterdir()}
        folder, archive, builder = self.export_maps(location)
        config = builder.verify_bundle(folder)
        self.assertEqual(config["kind"], "meshy-map-material-v2")
        self.assertEqual(config["scalars"]["Roughness"], 1)
        self.assertEqual(config["source"]["texture_folder_model"]["status"], "same_bytes_as_registered_model")
        for role, item in discover_meshy_maps(location).items():
            self.assertEqual((folder / builder.MAP_FILES[role]).read_bytes(), raw[item["path"].name])
        self.assertEqual(raw, {path.name: path.read_bytes() for path in location.iterdir()})
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(len(bundle.namelist()), 12)
        for key in ("stage", "model", "selected", "report", "attempts"):
            self.assertEqual(before[key], self.flow.status()[key])

    def test_data_maps_are_linear_and_drive_correct_material_inputs(self):
        folder, _, builder = self.export_maps(self.meshy_maps())
        config = builder.verify_bundle(folder)
        config["mode"] = "production"
        ue, report = ConceptUE(), {"saved_assets": []}
        builder.create_assets(ue, folder, config, report)
        self.assertEqual(ue.import_calls, 3)
        self.assertEqual(len(ue.saved), 6)
        root = config["asset_root"]
        for role, asset in builder.MAP_ASSETS.items():
            if role not in builder.texture_files(config):
                continue
            texture = ue.assets[root + "/" + asset]
            self.assertEqual(texture.props["srgb"], role == "color")
            self.assertEqual(texture.props["compression_settings"], "default" if role == "color" else "masks")
        roughness = ue.material.outputs["MP_ROUGHNESS"].inputs["Input"]
        self.assertEqual(roughness.inputs["B"].props["default_value"], 1)
        self.assertEqual(roughness.inputs["A"].inputs["Input"].props["parameter_name"], "ConceptRoughness")
        metallic = ue.material.outputs["MP_METALLIC"]
        self.assertEqual(metallic.props, {"r": True, "g": False, "b": False, "a": False})
        self.assertEqual(metallic.inputs["Input"].props["parameter_name"], "ConceptMetallic")
        self.assertFalse(any("reference" in task["filename"] for task in ue.import_log))

    def test_other_fbx_in_texture_folder_is_rejected_without_export(self):
        location = self.meshy_maps()
        (location / "download.fbx").write_bytes(b"different model")
        before = self.flow.status()
        with self.assertRaisesRegex(ValueError, "FBX가 현재 등록한 모델과 다릅니다"):
            self.export_maps(location)
        self.assertEqual(self.flow.status(), before)
        self.assertFalse((self.flow.folder / "머티리얼_내보내기").exists())

    def test_ambiguous_folder_requires_explicit_color_and_ignores_other_names(self):
        location = self.meshy_maps()
        other = location / "Other_texture.png"
        other.write_bytes(png((2, 3, 4)))
        with self.assertRaisesRegex(ValueError, "하나로 정할 수 없습니다"):
            discover_meshy_maps(location)
        # 명시한 색상과 이름이 맞는 맵만 선택한다.
        maps = discover_meshy_maps(location / "Jelly_texture.png")
        self.assertEqual(set(maps), {"color", "roughness", "metallic", "packed_reference"})
        self.assertEqual(maps["roughness"]["color_type"], 0)
        self.assertEqual(other.read_bytes(), png((2, 3, 4)))

    def test_changed_maps_after_confirmation_block_without_export(self):
        location = self.meshy_maps()
        expected = discover_meshy_maps(location)
        (location / "Jelly_texture_roughness.png").write_bytes(png((90,)))
        before = self.flow.status()
        with self.assertRaisesRegex(ValueError, "확인 후 맵 파일"):
            export_concept_bundle(self.flow, location, actor="모의 사용자", evidence="시험", expected_maps=expected)
        self.assertEqual(before, self.flow.status())

    def test_packed_map_is_preserved_without_guessing_channels(self):
        location = self.meshy_maps()
        for name in ("Jelly_texture_roughness.png", "Jelly_texture_metallic.png"):
            (location / name).unlink()
        folder, _, builder = self.export_maps(location)
        config = builder.verify_bundle(folder)
        config["mode"] = "production"
        ue, report = ConceptUE(), {"saved_assets": []}
        builder.create_assets(ue, folder, config, report)
        self.assertEqual(ue.import_calls, 1)
        self.assertNotIn("MP_METALLIC", ue.material.outputs)
        self.assertEqual(ue.material.outputs["MP_ROUGHNESS"].kind, "ScalarParameter")
        self.assertTrue((folder / "meshy_metallic_roughness_reference.png").is_file())

    def test_data_map_tampering_and_unknown_map_path_are_rejected(self):
        folder, _, builder = self.export_maps(self.meshy_maps())
        (folder / "concept_roughness.png").write_bytes(png((20,)))
        with self.assertRaises(ValueError):
            builder.verify_bundle(folder)
        config = json.loads((folder / "concept_config.json").read_text())
        config["textures"]["roughness"] = {"file": "../other.png"}
        with self.assertRaises(ValueError):
            builder.validate_config(config)

    def test_console_accepts_quoted_folder_and_previews_maps_before_confirmation(self):
        location = self.meshy_maps()
        answers = iter(["1", shlex.quote(str(location)), "", "확인"])
        output = []
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=output.append)
        app.actor_name = "모의 사용자"
        app.export_material(self.flow)
        self.assertTrue(any("파일 내용 일치" in line for line in output))
        record = self.flow.status()["material_exports"][-1]
        with zipfile.ZipFile(self.flow.checked(record["archive"])) as bundle:
            config = json.loads(bundle.read(record["id"] + "/concept_config.json"))
        self.assertEqual(set(config["textures"]), {"color", "roughness", "metallic", "packed_reference"})
        self.assertEqual(config["scalars"]["Roughness"], 1)


if __name__ == "__main__":
    unittest.main()
