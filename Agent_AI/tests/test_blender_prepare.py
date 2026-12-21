"""실제 원본·인증·네트워크 없이 Blender 요청 경계와 사용자 입력을 검증한다."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from blender_prepare import (SCHEMA, prepare_job, input_inventory, finish_job, run_job,
                             isolated_environment, validate_options, fingerprint, write_json, checked_result)
from blender_console import prepare_interactive, pasted_path
from pipeline import Workflow


class BlenderPrepareTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.source=self.root/'source area'
        self.source.mkdir()
        self.model=self.source/"model's test.fbx"
        self.model.write_bytes(b'synthetic FBX container; no actual model')
        (self.source/'maps').mkdir()
        (self.source/'maps/basecolor.png').write_bytes(b'synthetic image bytes')
        self.destination=self.root/'output'
        folder=self.root/'작업/candidate_001'
        folder.mkdir(parents=True)
        self.flow=Workflow(folder,mode='demo')

    def tearDown(self):
        self.temp.cleanup()

    def job(self,**options):
        return prepare_job(self.source,self.destination,options=options,actor='모의 확인자')

    def result(self,job):
        for filename in ['model.blend','model.fbx','report.md']:
            (job/filename).write_bytes(b'fixture output')
        data={'schema':SCHEMA,'job_id':job.name,'status':'needs_review',
              'outputs':['model.blend','model.fbx','report.md']}
        write_json(job/'result.json',data)
        return data

    def test_staging_preserves_sources_structure_and_excludes_unselected_files(self):
        (self.source/'unrelated.py').write_text('not sent to Blender')
        originals={p:fingerprint(p) for p in self.source.rglob('*') if p.is_file()}
        job=self.job(mode='remesh',interior=True)
        self.assertEqual((job/'input'/self.model.name).read_bytes(),self.model.read_bytes())
        self.assertTrue((job/'input/maps/basecolor.png').is_file())
        self.assertFalse((job/'input/unrelated.py').exists())
        self.assertEqual(originals,{p:fingerprint(p) for p in originals})
        manifest=json.loads((job/'manifest.json').read_text())
        self.assertEqual(manifest['automatic_retries'],0)
        self.assertEqual(manifest['quality_decision'],'사람 확인 필요')

    def test_each_request_has_new_folder(self):
        first,second=self.job(),self.job()
        self.assertNotEqual(first,second)
        self.assertTrue((first/'request.json').is_file())

    def test_ambiguous_folder_requires_specific_fbx(self):
        (self.source/'other.fbx').write_bytes(b'other')
        with self.assertRaises(ValueError):
            input_inventory(self.source)
        self.assertEqual(input_inventory(self.model)[0],self.model.resolve())

    def test_missing_wrong_extension_and_symlink_rejected(self):
        for value in [self.root/'missing.fbx',self.source/'maps/basecolor.png']:
            with self.assertRaises(ValueError):
                input_inventory(value)
        link=self.source/'maps/external.png'
        link.symlink_to(self.model)
        with self.assertRaises(ValueError):
            input_inventory(self.source)

    def test_output_cannot_be_inside_source_folder(self):
        with self.assertRaises(ValueError):
            prepare_job(self.source,self.source/'out',options={},actor='모의')

    def test_unknown_unsafe_options_rejected(self):
        for option in [{'mode':'voxel'},{'target_faces':True},{'target_faces':0},
                       {'resolution':99999},{'interior':1},{'axis':'foo'},
                       {'interior_width':float('nan')},{'execute':'arbitrary code'}]:
            with self.subTest(option=option),self.assertRaises(ValueError):
                validate_options(option)

    def test_secrets_and_python_startup_not_forwarded(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'FAKE_SECRET','CHATGPT_TOKEN':'FAKE_TOKEN',
                                    'PYTHONPATH':'/fake/private/modules','DYLD_INSERT_LIBRARIES':'fake'}):
            env=isolated_environment()
        for key in ['OPENAI_API_KEY','CHATGPT_TOKEN','PYTHONPATH','DYLD_INSERT_LIBRARIES']:
            self.assertNotIn(key,env)

    def test_finish_keeps_human_review_and_records_checksums(self):
        job=self.job()
        self.result(job)
        finish_job(job)
        manifest=json.loads((job/'manifest.json').read_text())
        self.assertEqual(manifest['status'],'needs_review')
        self.assertTrue(manifest['original_preserved'])
        self.assertEqual(manifest['outputs']['model.fbx'],fingerprint(job/'model.fbx'))

    def test_no_result_or_wrong_job_or_missing_output_not_success(self):
        job=self.job()
        with self.assertRaises(ValueError):
            finish_job(job)
        data=self.result(job)
        data['job_id']='another-job'
        write_json(job/'result.json',data)
        with self.assertRaises(ValueError):
            finish_job(job)
        data['job_id']=job.name
        write_json(job/'result.json',data)
        (job/'model.fbx').unlink()
        with self.assertRaises(ValueError):
            finish_job(job)

    def test_path_escape_and_symlink_output_not_accepted(self):
        job=self.job()
        data=self.result(job)
        data['outputs'].append('../outside')
        write_json(job/'result.json',data)
        with self.assertRaises(ValueError):
            finish_job(job)
        data['outputs'].pop()
        (job/'model.fbx').unlink()
        (job/'model.fbx').symlink_to(job/'model.blend')
        write_json(job/'result.json',data)
        with self.assertRaises(ValueError):
            finish_job(job)

    def test_mutated_source_blocks_execution_and_finalization(self):
        job=self.job()
        self.result(job)
        self.model.write_bytes(b'changed externally')
        with self.assertRaises(ValueError):
            finish_job(job)
        with patch('blender_prepare.subprocess.Popen') as popen:
            with self.assertRaises(ValueError):
                run_job(job)
            popen.assert_not_called()

    def test_subprocess_crash_no_retry_and_repeated_request_blocked(self):
        job=self.job()
        class Failed:
            returncode=139
            def poll(self): return 139
        with patch('blender_prepare.subprocess.Popen',return_value=Failed()) as popen:
            with self.assertRaises(RuntimeError):
                run_job(job,executable='/usr/bin/true')
            self.assertEqual(popen.call_count,1)
            self.assertEqual(popen.call_args.kwargs['env'],isolated_environment())
            with self.assertRaises(ValueError):
                run_job(job,executable='/usr/bin/true')
            self.assertEqual(popen.call_count,1)
        self.assertEqual(json.loads((job/'manifest.json').read_text())['status'],'failed')

    def test_cancelled_input_never_copies_or_runs(self):
        # 리메시 목표/고급 설정/컨셉/최종 실행에서 취소.
        answers=iter(['2',str(self.source),'','','',''])
        with patch('blender_console.prepare_job') as prepare,patch('blender_console.run_job') as run:
            prepare_interactive(read=lambda _:next(answers),write=lambda _:None,root=self.root,flow=self.flow)
        prepare.assert_not_called()
        run.assert_not_called()

    def test_pasted_shell_quoted_path_resolved_without_shell(self):
        import shlex
        self.assertEqual(pasted_path(shlex.quote(str(self.model))),self.model)

    def test_changed_result_cannot_be_registered(self):
        job=self.job()
        self.result(job)
        finish_job(job)
        self.assertEqual(checked_result(job)[0],job/'model.fbx')
        (job/'model.fbx').write_bytes(b'changed after verification')
        with self.assertRaises(ValueError):
            checked_result(job)

    def test_confirmed_local_input_calls_runner_without_external_service(self):
        answers=iter(['2',str(self.source),'','','','확인'])
        with patch('blender_console.run_job') as runner,patch('blender_console.find_blender',return_value=Path('/usr/bin/true')),patch(
                'blender_console.publish_result',side_effect=lambda job,work:job):
            job=prepare_interactive(read=lambda _:next(answers),write=lambda _:None,root=self.root,
                                    human=lambda _:('모의 확인자','모의 선택'),flow=self.flow)
        runner.assert_called_once()
        self.assertTrue((job/'input'/self.model.name).is_file())
        request=json.loads((job/'request.json').read_text())
        self.assertEqual(request['options']['mode'],'remesh')
        self.assertFalse(request['options']['interior'])
        self.assertTrue(job.is_relative_to(self.flow.folder/'Blender_정리/실행기록'))
        self.assertFalse((self.root/'Blender_작업').exists())

    def test_local_entrypoint_does_not_request_login_or_keys(self):
        import subprocess
        script=Path(__file__).resolve().parents[1]/'agent.py'
        result=subprocess.run([sys.executable,'-B',str(script),'--blender'],input='0\n',text=True,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('구독 로그인·API 키 필요 없음',result.stdout)
        self.assertNotIn('Continue with ChatGPT',result.stdout)
        self.assertNotIn('API 키 (숨김 입력',result.stdout)

    def test_timeout_terminates_only_the_launched_process_without_retry(self):
        job=self.job()
        class Hanging:
            returncode=None
            terminated=False
            def poll(self): return self.returncode
            def terminate(self): self.terminated=True; self.returncode=-15
            def wait(self,timeout=None): return self.returncode
        process=Hanging()
        with patch('blender_prepare.subprocess.Popen',return_value=process) as start,patch(
                'blender_prepare.time.monotonic',side_effect=[0,100]):
            with self.assertRaises(TimeoutError):
                run_job(job,executable='/usr/bin/true',timeout=1)
        self.assertTrue(process.terminated)
        self.assertEqual(start.call_count,1)
        self.assertEqual(json.loads((job/'manifest.json').read_text())['failure_type'],'TimeoutError')

    def test_baked_names_are_reusable_by_existing_texture_export(self):
        from concept_material import discover_meshy_maps
        from test_openai import png_fixture
        for ending in ['texture','texture_roughness','texture_metallic']:
            (self.source/f'surface_00_{ending}.png').write_bytes(png_fixture())
        maps=discover_meshy_maps(self.source/'surface_00_texture.png')
        self.assertEqual(set(maps),{'color','roughness','metallic'})


if __name__=='__main__':
    unittest.main()
