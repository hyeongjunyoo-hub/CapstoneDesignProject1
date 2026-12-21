"""자료 통합은 원본/이전 승인 바이트를 보존하고 새 무늬만 명시적으로 초기화한다."""
import json
from pathlib import Path
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from asset_layout import confirmed_sources, reference_library
from asset_migration import migrate_assets, migration_plan, reset_additional_looks, share_payload_duplicates
from confirmed_assets import ConfirmedCreature,digest,inventory,save,default_proposals


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name);self.root=self.base/'Agent_AI'
        self.old=self.base/'DeepSea_Creatures/07_DeepCreature_007';self.old.mkdir(parents=True)
        (self.old/'model.fbx').write_bytes(b'original fbx');(self.old/'map.png').write_bytes(b'original pixels')
        self.references=self.base/unicodedata.normalize('NFD','생물레퍼런스이미지');self.references.mkdir()
        (self.references/'reference.jpg').write_bytes(b'original reference')
        self.art=self.base/'그림';self.art.mkdir();(self.art/'old.png').write_bytes(b'historical reference')
        self.creature=ConfirmedCreature(self.root,self.old.name)
        self.creature.register(self.old,lambda p:{'meshes':[{'slots':['Outer'],'uv_sets':1}],'bones':0,'skins':0,'animations':[]})
        self.creature.approve('looks',default_proposals(),'fixture human')
        self.source_files=inventory(self.old);self.before=self.creature.load()
        proposal=self.creature.folder/'제안기록/proposal.json';save(proposal,{'status':'proposed','looks':default_proposals()})
        (self.root/'작업/original_007').mkdir(parents=True);(self.root/'작업/original_007/state.json').write_text('preserved historical state')

    def tearDown(self):self.temp.cleanup()

    def test_move_inside_preserves_originals_history_and_approvals(self):
        result=migrate_assets(self.root);self.assertEqual(result['status'],'completed')
        new=self.creature.folder/'원본'
        self.assertFalse(self.old.exists());self.assertFalse(self.references.exists());self.assertFalse(self.art.exists())
        self.assertEqual(inventory(new),self.source_files)
        d=self.creature.checked();self.assertEqual(d['source'],str(new));self.assertEqual(d['looks'],self.before['looks'])
        self.assertEqual(d['approvals'],self.before['approvals'])
        self.assertEqual((self.root/'보관/이전_그림/old.png').read_bytes(),b'historical reference')
        self.assertEqual((reference_library(self.root)/'reference.jpg').read_bytes(),b'original reference')
        self.assertEqual(confirmed_sources(self.root),[self.creature.folder])
        self.assertEqual((self.root/'작업/original_007/state.json').read_text(),'preserved historical state')

    def test_second_migration_is_noop(self):
        migrate_assets(self.root);before=self.creature.path.read_bytes()
        self.assertEqual(migrate_assets(self.root)['status'],'already_consolidated')
        self.assertEqual(self.creature.path.read_bytes(),before)

    def test_collision_blocks_before_any_move(self):
        target=self.creature.folder/'원본';target.mkdir();(target/'user.fbx').write_bytes(b'other')
        before=self.creature.path.read_bytes()
        with self.assertRaises(ValueError):migrate_assets(self.root)
        self.assertTrue(self.references.is_dir());self.assertEqual(inventory(self.old),self.source_files)
        self.assertEqual(self.creature.path.read_bytes(),before)

    def test_changed_original_blocks_move(self):
        (self.old/'model.fbx').write_bytes(b'changed')
        with self.assertRaises(ValueError):migration_plan(self.root)
        self.assertTrue(self.references.exists())

    def test_move_failure_rolls_back_payload_and_record(self):
        before=self.creature.path.read_bytes();rename=Path.rename
        def fail_once(path,target):
            if path.resolve()==self.references.resolve():raise OSError('fixture interruption')
            return rename(path,target)
        with patch.object(Path,'rename',fail_once):
            with self.assertRaises(OSError):migrate_assets(self.root)
        self.assertEqual(inventory(self.old),self.source_files);self.assertEqual(self.creature.path.read_bytes(),before)

    def test_reset_only_new_looks_keeps_original_approval_and_usage(self):
        migrate_assets(self.root)
        history=self.creature.checked()['approvals'];originals=inventory(self.creature.folder/'원본')
        folder=reset_additional_looks(self.creature,expected_sha256=digest(self.creature.path))
        data=self.creature.checked();self.assertEqual(data['looks'],[]);self.assertEqual(data['approvals'],history)
        self.assertEqual(inventory(self.creature.folder/'원본'),originals)
        self.assertTrue((folder/'proposal.json').is_file());self.assertTrue((folder/'등록_초기화전.json').is_file())
        self.assertFalse((self.creature.folder/'제안기록').exists())
        self.assertIsNone(reset_additional_looks(self.creature,expected_sha256=digest(self.creature.path)))

    def test_reset_blocks_zip_unknown_files_and_stale_confirmation(self):
        with self.assertRaises(ValueError):reset_additional_looks(self.creature,expected_sha256='wrong')
        p=self.creature.folder/'제안기록/manual.png';p.write_bytes(b'user file')
        with self.assertRaises(ValueError):reset_additional_looks(self.creature,expected_sha256=digest(self.creature.path))
        p.unlink();data=self.creature.load();data['exports']=[{'zip':'some.zip'}];save(self.creature.path,data)
        with self.assertRaises(ValueError):reset_additional_looks(self.creature,expected_sha256=digest(self.creature.path))

    def test_legacy_images_not_default_and_outside_models_not_listed(self):
        self.assertEqual(confirmed_sources(self.root),[])
        self.assertEqual(reference_library(self.root),self.root/'생물레퍼런스이미지')
        self.assertNotEqual(reference_library(self.root),self.art)

    def test_storage_sharing_preserves_bytes_paths_and_independent_editing(self):
        a=self.old/'a.fbx';b=self.old/'b.fbx';a.write_bytes(b'payload'*20000);b.write_bytes(a.read_bytes())
        before=inventory(self.old)
        plan=share_payload_duplicates([self.old],dry_run=True)
        result=share_payload_duplicates([self.old])
        self.assertEqual(inventory(self.old),before)
        self.assertNotEqual(a.stat().st_ino,b.stat().st_ino)
        b.write_bytes(b'edited copy');self.assertEqual(a.read_bytes(),b'payload'*20000)
        if result['supported']:self.assertEqual(plan['shared_files'],1)


if __name__=='__main__':unittest.main()
