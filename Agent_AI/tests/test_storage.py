"""저장 경량화의 원본/수동 수정/현재 결과 보호 및 독립 편집 검증."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from storage import snapshot_copy,digest,optimize_history
from blender_prepare import checked_result,reusable_result
from pipeline import Workflow
import test_work_layout as layout_fixture
from work_layout import publish_result,index_input_textures


class SnapshotTests(unittest.TestCase):
    def test_editing_snapshot_never_edits_original(self):
        with tempfile.TemporaryDirectory() as folder:
            a=Path(folder)/'a';b=Path(folder)/'b';a.write_bytes(b'x'*65536)
            before=digest(a);snapshot_copy(a,b)
            with b.open('r+b') as f:f.write(b'edit')
            self.assertEqual(digest(a),before)
            self.assertNotEqual(a.stat().st_ino,b.stat().st_ino)
    def test_changed_source_does_not_overwrite_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            a=Path(folder)/'a';b=Path(folder)/'b';a.write_bytes(b'new');b.write_bytes(b'keep')
            with self.assertRaises(ValueError):snapshot_copy(a,b,expected={'sha256':'wrong','bytes':3})
            self.assertEqual(b.read_bytes(),b'keep')


class StorageHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=layout_fixture.WorkLayoutTests();self.fixture.setUp()
        self.work=self.fixture.work
    def tearDown(self):self.fixture.tearDown()
    def test_modified_and_state_referenced_files_survive_past_output_compaction(self):
        old=self.fixture.completed_job();flow=Workflow(self.work,mode='demo');flow.draft('offline')
        with flow.edit() as state:
            state['protected_fixture']=flow.artifact(old/'model.fbx');flow.save(state,'offline_fixture')
        (old/'model.blend').write_bytes(b'manual edit')
        before=flow.status()
        publish_result(self.fixture.completed_job(),self.work)
        self.assertTrue((old/'model.fbx').is_file())
        self.assertEqual((old/'model.blend').read_bytes(),b'manual edit')
        self.assertFalse((old/'previews/opaque.png').exists())
        self.assertEqual(flow.status(),before)
        self.assertTrue((old/'manifest.before_storage_optimization.json').is_file())
        with self.assertRaisesRegex(ValueError,'경량 보관'):checked_result(old)
    def test_last_immutable_result_and_current_remain_available(self):
        source=self.fixture.completed_job();current=publish_result(source,self.work)
        self.assertTrue((source/'model.blend').is_file())
        before=digest(current/'model.fbx');optimize_history(self.work)
        self.assertEqual(digest(current/'model.fbx'),before);checked_result(current)
    def test_identical_blender_request_reuses_existing_and_changed_setting_does_not(self):
        source=self.fixture.completed_job();current=publish_result(source,self.work)
        options=json.loads((source/'manifest.json').read_text())['options']
        self.assertEqual(reusable_result(self.fixture.source,self.work,options=options),current)
        import shutil
        registered=self.fixture.root/'registered_runtime';registered.mkdir()
        shutil.copy2(current/'model.fbx',registered/'model.fbx')
        shutil.copytree(current/'textures',registered/'textures')
        self.assertEqual(reusable_result(registered/'model.fbx',self.work,options=options),current)
        self.assertIsNone(reusable_result(self.fixture.source,self.work,options={**options,'target_faces':999}))
        (current/'model.fbx').write_bytes(b'user edit')
        self.assertIsNone(reusable_result(self.fixture.source,self.work,options=options))

    def test_latest_result_remains_registerable_when_duplicate_input_is_removed(self):
        import shutil
        original=self.work/'반환모델_원본/fixture'
        shutil.copytree(self.fixture.source.parent,original)
        self.fixture.source=original/self.fixture.source.name
        job=self.fixture.completed_job();index_input_textures(job,self.work)
        publish_result(job,self.work)
        self.assertFalse((job/'input'/self.fixture.source.name).exists())
        self.assertEqual((self.work/'텍스처/입력_현재').resolve(),original)
        self.assertEqual(json.loads((job/'manifest.json').read_text())['storage_status'],'outputs_preserved_inputs_compacted')
        checked_result(job)
