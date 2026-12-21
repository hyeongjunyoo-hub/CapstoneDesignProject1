"""개체별 결과 배치·현재본 갱신·사용자 파일과 선택 기록 보존 확인."""

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from blender_prepare import prepare_job, finish_job, SCHEMA, fingerprint
from work_layout import ensure_layout, publish_result, choose_work, index_input_textures
from workspace import initialize
from pipeline import Workflow
from blender_console import standalone, latest_result


class WorkLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name).resolve()
        (self.root/'양식').mkdir()
        template=Path(__file__).resolve().parents[1]/'양식/생물_작업기록.md'
        shutil.copy2(template,self.root/'양식/생물_작업기록.md')
        initialize('candidate_001',root=self.root)
        self.work=self.root/'작업/candidate_001'
        source=self.root/'source'
        source.mkdir()
        self.source=source/'model.fbx'
        self.source.write_bytes(b'offline model fixture')
        (source/'body_texture.png').write_bytes(b'offline texture fixture')

    def tearDown(self):
        self.temp.cleanup()

    def completed_job(self,work=None):
        work=work or self.work
        job=prepare_job(self.source,work/'Blender_정리/실행기록',options={},actor='모의 확인자',
                        context={'work':work.name})
        names=['model.fbx','model.blend','report.md','textures/baked/normal.png','previews/opaque.png']
        for name in names:
            path=job/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(('offline output '+job.name+name).encode())
        result={'schema':SCHEMA,'job_id':job.name,'status':'needs_review','outputs':names,
                'operations':[],'interior':{'status':'not_requested'},'errors':[]}
        (job/'result.json').write_text(json.dumps(result))
        finish_job(job)
        return job

    def test_new_work_has_all_categories_under_selected_work(self):
        for name in ['이미지_원본','이미지_수정본','검수','Blender_정리/실행기록','텍스처']:
            self.assertTrue((self.work/name).is_dir())
        self.assertTrue((self.work/'파일_안내.md').is_file())
        self.assertIn('아직 없음',(self.work/'파일_안내.md').read_text())
        self.assertFalse((self.root/'Blender_작업').exists())

    def test_publish_keeps_relative_bundle_and_texture_link(self):
        job=self.completed_job()
        current=publish_result(job,self.work)
        self.assertEqual(current,self.work/'Blender_정리/현재_결과')
        for path in ['model.blend','model.fbx','textures/baked/normal.png','previews/opaque.png']:
            self.assertEqual(fingerprint(current/path),fingerprint(job/path))
        link=self.work/'텍스처/Blender_현재'
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(),current/'textures')
        self.assertEqual(json.loads((current/'manifest.json').read_text())['quality_decision'],'사람 확인 필요')
        self.assertIn('[model.fbx]',(self.work/'파일_안내.md').read_text())

    def test_republish_preserves_previous_current_and_manual_edits(self):
        first=self.completed_job()
        current=publish_result(first,self.work)
        (current/'model.fbx').write_bytes(b'preserve user edited version')
        second=self.completed_job()
        publish_result(second,self.work)
        archives=list((self.work/'Blender_정리/실행기록/이전_현재결과').iterdir())
        self.assertEqual(len(archives),1)
        self.assertEqual((archives[0]/'model.fbx').read_bytes(),b'preserve user edited version')
        self.assertEqual(fingerprint(current/'model.fbx'),fingerprint(second/'model.fbx'))
        self.assertFalse((first/'model.fbx').exists())
        self.assertEqual(json.loads((first/'manifest.json').read_text())['storage_status'],'metadata_only')

    def test_tampered_source_does_not_replace_current(self):
        current=publish_result(self.completed_job(),self.work)
        before=fingerprint(current/'model.fbx')
        bad=self.completed_job()
        (bad/'model.fbx').write_bytes(b'tampered')
        with self.assertRaises(ValueError):
            publish_result(bad,self.work)
        self.assertEqual(fingerprint(current/'model.fbx'),before)

    def test_other_work_result_not_published_here(self):
        initialize('creature_002',root=self.root)
        other=self.root/'작업/creature_002'
        with self.assertRaises(ValueError):
            publish_result(self.completed_job(other),self.work)
        self.assertFalse((self.work/'Blender_정리/현재_결과').exists())

    def test_work_selection_does_not_change_saved_stage_or_decisions(self):
        flow=Workflow(self.work,mode='demo')
        flow.draft('offline prompt')
        before=fingerprint(self.work/'흐름/state.json')
        selected=choose_work(root=self.root,read=lambda _:'1',write=lambda _:None,mode='demo')
        self.assertEqual(selected.folder,self.work)
        self.assertEqual(fingerprint(self.work/'흐름/state.json'),before)

    def test_cancel_and_new_work_selection(self):
        self.assertIsNone(choose_work(root=self.root,read=lambda _:'0',write=lambda _:None))
        answers=iter(['N','candidate_004'])
        selected=choose_work(root=self.root,read=lambda _:next(answers),write=lambda _:None,mode='demo')
        self.assertEqual(selected.folder,self.root/'작업/candidate_004')
        self.assertFalse((selected.folder/'흐름/state.json').exists())
        self.assertTrue((selected.folder/'Blender_정리/실행기록').is_dir())

    def test_standalone_requires_work_selection_before_processing(self):
        with patch('blender_console.prepare_interactive') as prepare:
            standalone(root=self.root,read=lambda _:'1',write=lambda _:None)
        self.assertEqual(prepare.call_args.kwargs['flow'].folder,self.work)

    def test_input_texture_view_stays_with_work_and_preserves_older_input(self):
        first=self.completed_job()
        index_input_textures(first,self.work)
        second=self.completed_job()
        index_input_textures(second,self.work)
        self.assertEqual((self.work/'텍스처/입력_현재').resolve(),second/'input')
        self.assertTrue((first/'input/body_texture.png').is_file())
        with self.assertRaises(ValueError):
            index_input_textures(self.root/'source',self.work)

    def test_latest_result_prefers_current_over_newer_failed_run(self):
        current=publish_result(self.completed_job(),self.work)
        failed=self.completed_job()
        (failed/'result.json').unlink()
        output=[]
        latest_result(self.work/'Blender_정리',output.append)
        self.assertTrue(any(str(current) in line for line in output))
        self.assertFalse(any(str(failed) in line for line in output))

    def test_existing_user_texture_directory_not_overwritten(self):
        existing=self.work/'텍스처/Blender_현재'
        existing.mkdir()
        (existing/'user.txt').write_text('keep')
        publish_result(self.completed_job(),self.work)
        self.assertEqual((existing/'user.txt').read_text(),'keep')


if __name__=='__main__':
    unittest.main()
