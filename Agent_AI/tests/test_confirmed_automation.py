import json,sys,zipfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_confirmed_steps as fixtures
from test_rigging import settings
from confirmed_assets import digest,save,inventory
from confirmed_console import guided_step,advance
from rigging import validate_settings,prepare
from confirmed_storage import optimize,verified_zip,policy


class AutomationTests(unittest.TestCase):
    setUp=fixtures.ConfirmedStepsTests.setUp
    ready=fixtures.CompletedDeliveryTests.ready

    def test_new_modes_valid_and_existing_requires_real_clip(self):
        for mode in ('fins_tail','fins_only','body_wave','bell_pulse'):
            s=settings();s['motion']=mode
            if mode=='fins_only':s['tail_degrees']=0
            validate_settings(s)
        s=settings();s.update(motion='existing',animation_name='missing')
        with self.assertRaises(ValueError):prepare(self.c,'rig','fixture',s)

    def test_main_one_requires_comparison_before_export(self):
        from region_materials import approve_regions
        from rigging import approve_result
        self.c.approve('bindings',self.bindings,'fixture');approve_regions(self.c,'fixture');approve_result(self.job,'fixture')
        with patch('rigging.latest',return_value=self.candidate),patch('confirmed_preview.current_preview',return_value=False):
            self.assertEqual(guided_step(self.c)[0],'rig_preview')
            app=SimpleNamespace(actor_name='fixture',ask=lambda _: '',write=lambda _:None)
            with patch('confirmed_preview.render_previews') as render:advance(app,self.c);render.assert_not_called()

    def test_shape_choice_confirmation_and_cancel(self):
        from rig_console import prepare_menu
        answers=iter(['4','1','5','4','확인']);app=SimpleNamespace(actor_name='fixture',ask=lambda _:next(answers),write=lambda _:None)
        with patch('rig_console.latest',return_value=self.candidate),patch('rig_console.show_local'),\
             patch('rig_console.prepare',return_value=self.job) as prep,patch('rig_console.run',return_value=self.candidate[2]):
            prepare_menu(app,self.c)
        self.assertEqual(prep.call_args.args[3]['motion'],'bell_pulse')
        answers=iter(['3','1','5','4','']);app.ask=lambda _:next(answers)
        with patch('rig_console.latest',return_value=self.candidate),patch('rig_console.show_local'),patch('rig_console.prepare') as prep:
            prepare_menu(app,self.c);prep.assert_not_called()

    def test_delivery_is_minimal_and_editing_files_stay_local(self):
        p=self.ready()
        with zipfile.ZipFile(p) as z:
            self.assertIn('Model/rigged.fbx',z.namelist());self.assertIn('먼저읽기.html',z.namelist())
            self.assertFalse(any(x.endswith('.blend') or x.startswith('ReferenceTextures/') or 'travel_' in x or 'pose_' in x for x in z.namelist()))
        self.assertTrue((self.job/'result/model.blend').exists())

    def test_retention_keeps_two_zips_and_source_and_changed_cache(self):
        from rig_delivery import export_rig
        first=self.ready();original=inventory(self.c.checked()['source'])
        # 사용자 수정된 압축 해제본은 ZIP과 함께 보호한다.
        (first.with_suffix('')/'user_notes.txt').write_text('manual')
        data=self.c.checked();data['looks'][0]['strength']=.32;save(self.c.path,data)
        second=export_rig(self.c,self.job,'fixture')
        data=self.c.checked();data['looks'][0]['strength']=.33;save(self.c.path,data)
        third=export_rig(self.c,self.job,'fixture')
        self.assertTrue(first.exists());self.assertTrue((first.with_suffix('')/'user_notes.txt').exists())
        self.assertTrue(second.exists() and third.exists());self.assertEqual(inventory(self.c.checked()['source']),original)
        self.assertFalse(second.with_suffix('').exists())
        records=json.loads((self.c.folder/'리깅_전달기록.json').read_text())
        self.assertEqual(verified_zip(self.c,next(r for r in records.values() if r['zip'].endswith(second.name))),second)

    def test_retention_removes_only_verified_managed_old_zip_and_respects_pin(self):
        from rig_delivery import export_rig
        first=self.ready();cfg=policy(self.c);cfg['pinned']=[first.relative_to(self.c.folder).as_posix()];save(self.c.folder/'용량관리.json',cfg)
        for strength in (.31,.32,.33):
            d=self.c.checked();d['looks'][0]['strength']=strength;save(self.c.path,d);last=export_rig(self.c,self.job,'fixture')
        self.assertTrue(first.exists());self.assertTrue(first.with_suffix('').exists())
        records=json.loads((self.c.folder/'리깅_전달기록.json').read_text());self.assertEqual(len(records),3)
        before=inventory(self.c.folder);optimize(self.c,last,dry_run=True);self.assertEqual(inventory(self.c.folder),before)


    def test_old_frame_caches_pruned_but_edit_files_and_validation_survive(self):
        import shutil,os
        from confirmed_storage import optimize_preview_caches
        from rigging import checked
        jobs=[]
        for i in range(3):
            job=self.c.folder/'리깅_유영'/str(i);shutil.copytree(self.job,job)
            os.utime(job/'request.json',(100+i,100+i))
            (job/'result/pose_00.png').write_bytes(b'frame');(job/'result/travel_00.png').write_bytes(b'frame')
            e=json.loads((job/'execution.json').read_text());e['files']=inventory(job/'result');save(job/'execution.json',e)
            jobs.append(job)
        result=optimize_preview_caches(self.c)
        self.assertEqual(len(result['items']),3)
        self.assertFalse((jobs[0]/'result/pose_00.png').exists())
        self.assertTrue((jobs[0]/'result/model.blend').exists());checked(jobs[0])
        self.assertTrue((jobs[1]/'result/pose_00.png').exists())
        (jobs[0]/'result/rigged.fbx').write_text('tamper')
        with self.assertRaises(ValueError):checked(jobs[0])

    def test_clip_names_map_fbx_base_layer_without_loose_substring_match(self):
        from rigging import clip_name_matches
        self.assertTrue(clip_name_matches('Bone014|Unreal Take|Base Layer','Unreal Take'))
        self.assertTrue(clip_name_matches('Fish|Fish|swim_A1','Fish|swim_A1'))
        self.assertFalse(clip_name_matches('Fish|swim_A10','Fish|swim_A1'))

    def test_failed_comparison_request_does_not_automatically_retry(self):
        from confirmed_preview import render_previews
        self.ready()
        process=SimpleNamespace(returncode=1,poll=lambda:1)
        with patch('confirmed_preview.current_preview',return_value=False),patch('confirmed_preview.find_blender',return_value=Path('/fake/blender')),patch('confirmed_preview.subprocess.Popen',return_value=process) as popen:
            with self.assertRaises(RuntimeError):render_previews(self.c,self.job)
            with self.assertRaises(ValueError):render_previews(self.c,self.job)
            self.assertEqual(popen.call_count,1)

    def test_old_comparison_cache_is_bounded_and_manual_gallery_is_protected(self):
        import hashlib,os
        from confirmed_storage import optimize_material_previews
        folders=[]
        for i in range(3):
            request={'looks':self.c.checked()['looks'],'index':i}
            key=hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest()[:32]
            folder=self.c.folder/'비교후보'/('auto_'+key);(folder/'images').mkdir(parents=True)
            save(folder/'request.json',request);os.utime(folder/'request.json',(100+i,100+i))
            for look in request['looks']:
                for mode in ('opaque','jelly'):(folder/'images'/(look['name']+'_'+mode+'.png')).write_bytes(b'image')
            (folder/'비교.html').write_text('gallery')
            save(folder/'execution.json',{'status':'complete','files':inventory(folder/'images'),'gallery_sha256':digest(folder/'비교.html')});folders.append(folder)
        (folders[0]/'비교.html').write_text('user edit')
        self.assertEqual(optimize_material_previews(self.c)['items'],[])
        (folders[0]/'비교.html').write_text('gallery')
        self.assertEqual(len(optimize_material_previews(self.c)['items']),1)
        self.assertFalse((folders[0]/'images').exists());self.assertTrue((folders[1]/'images').exists())

if __name__=='__main__':unittest.main()
