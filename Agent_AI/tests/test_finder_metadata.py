"""Finder 메타데이터만 제외하고 실제 자료/ZIP 변조 검사는 유지한다."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from storage import finder_metadata
from guided_workflow import checked_delivery
from prepared_material import export_prepared_bundle
from pipeline import fingerprint
from delivery import _verifier
import delivery
import test_prepared_material as prepared


class FinderMetadataTests(unittest.TestCase):
    def setUp(self):
        self.fixture=prepared.PreparedMaterialTests();self.fixture.setUp()
        self.flow=self.fixture.flow
    def tearDown(self):self.fixture.tearDown()
    def export(self):
        _,archive=export_prepared_bundle(self.flow,actor='모의',evidence='시험')
        self.current=archive.parent;self.archive=archive;return archive
    def legacy(self):
        self.export()
        # 이전 코드가 .DS_Store를 포함시킨 전달 ZIP을 임시 작업에서 재현한다.
        self.metadata=self.current/'.DS_Store';self.metadata.write_bytes(b'original finder metadata')
        index_path=self.current/'전달_목록.json';index=json.loads(index_path.read_text())
        index['files']['.DS_Store']=fingerprint(self.metadata)
        index_path.write_text(json.dumps(index,ensure_ascii=False))
        with zipfile.ZipFile(self.archive,'w',zipfile.ZIP_DEFLATED) as z:
            for name in [*index['files'],'전달_목록.json']:
                z.write(self.current/name,self.flow.folder.name+'/'+name)
    def test_new_exports_exclude_nested_finder_files(self):
        original=delivery._copy
        def copy(source,destination):
            original(source,destination)
            if destination.name=='prepared_config.json':
                stage=destination.parent.parent
                (stage/'.DS_Store').write_bytes(b'finder')
                (stage/'textures/.DS_Store').write_bytes(b'finder nested')
        with patch('delivery._copy',side_effect=copy):self.export()
        index=json.loads((self.current/'전달_목록.json').read_text())
        self.assertFalse(any(finder_metadata(n) for n in index['files']))
        with zipfile.ZipFile(self.archive) as z:self.assertFalse(any(Path(n).name=='.DS_Store' for n in z.namelist()))
        self.assertEqual(checked_delivery(self.flow),self.archive)
    def test_legacy_folder_metadata_change_and_removal_do_not_modify_zip(self):
        self.legacy();before=fingerprint(self.archive)
        self.metadata.write_bytes(b'finder updated view')
        self.assertEqual(checked_delivery(self.flow),self.archive)
        _verifier(self.current).verify_delivery(self.current)
        self.metadata.unlink()
        self.assertEqual(checked_delivery(self.flow),self.archive)
        self.assertEqual(fingerprint(self.archive),before)
    def test_actual_texture_change_is_still_rejected(self):
        self.legacy();self.metadata.write_bytes(b'finder changed')
        index=json.loads((self.current/'전달_목록.json').read_text())
        name=index['maps']['color'];(self.current/name).write_bytes(b'changed real texture')
        with self.assertRaises(ValueError):checked_delivery(self.flow)
    def test_zip_content_is_still_checked_including_legacy_recorded_metadata(self):
        self.legacy()
        with zipfile.ZipFile(self.archive) as z:files={n:z.read(n) for n in z.namelist()}
        files[self.flow.folder.name+'/.DS_Store']=b'changed ZIP entry'
        with zipfile.ZipFile(self.archive,'w') as z:
            for name,data in files.items():z.writestr(name,data)
        with self.assertRaisesRegex(ValueError,'ZIP'):checked_delivery(self.flow)
    def test_parent_traversal_is_not_exempted_by_metadata_filename(self):
        self.export();path=self.current/'전달_목록.json';index=json.loads(path.read_text())
        index['files']['../.DS_Store']={'sha256':'fake','bytes':0};path.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError,'경로'):checked_delivery(self.flow)
        with self.assertRaisesRegex(ValueError,'경로'):_verifier(self.current).verify_delivery(self.current)
    def test_only_exact_safe_metadata_names_are_exempt(self):
        for name in ('.DS_Store','textures/.DS_Store'):self.assertTrue(finder_metadata(name))
        for name in ('../.DS_Store','/.DS_Store','.DS_Store/model.fbx','map.DS_Store.png','._texture.png'):
            self.assertFalse(finder_metadata(name))


if __name__=='__main__':unittest.main()
