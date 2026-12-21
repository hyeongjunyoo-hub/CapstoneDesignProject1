import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from confirmed_assets import ConfirmedCreature,digest,inventory,save,default_proposals
from confirmed_console import guided_step,creature_menu
from test_rigging import valid_result,settings


class ConfirmedStepsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.c=ConfirmedCreature(self.tmp.name,'Test');source=self.c.folder/'원본';source.mkdir(parents=True)
        (source/'model.fbx').write_bytes(b'test');(source/'fixture_texture.png').write_bytes(b'test-map')
        self.c.register(source,inspector=lambda p:{'bones':0,'skins':0,'animations':[],
            'meshes':[{'slots':['Body'],'uv_sets':1}]})
        self.c.approve('looks',default_proposals(),'fixture')
        self.bindings=[{'slot':'Body','base':'fixture_texture.png','emission':None,'opacity':None,
                        'opacity_channel':'R','roughness':None,'metallic':None}]
        self.job=self.c.folder/'rig';self.job.mkdir();(self.job/'result').mkdir()
        for name in ['유영_미리보기.html','model.blend','rigged.fbx']:(self.job/'result'/name).write_text('fixture')
        data=self.c.checked();self.req={'at':'test','settings':settings(),'source':data['source'],
            'source_files':data['files'],'mode':'rig','creature':'Test'}
        save(self.job/'request.json',self.req);save(self.job/'result.json',valid_result())
        save(self.job/'execution.json',{'status':'needs_review','files':inventory(self.job/'result'),
            'result_sha256':digest(self.job/'result.json'),'request_sha256':digest(self.job/'request.json')})
        (self.c.folder/'mask.png').write_bytes(b'mask');(self.c.folder/'boundary.html').write_text('fixture')
        data=self.c.checked();data['surface_regions']={'mask':'mask.png','mask_sha256':digest(self.c.folder/'mask.png'),
            'source_fbx_sha256':data['files']['model.fbx'],'review_html':'boundary.html',
            'shell_tints':{look['name']:'#AABBCC' for look in data['looks']}}
        save(self.c.path,data)
        self.candidate=(self.job,self.req,valid_result())
        preview=patch('confirmed_preview.current_preview',return_value=True);preview.start();self.addCleanup(preview.stop)

    def test_one_button_reaches_boundary_rig_review_and_zip(self):
        # 1 → 맵1/확인 → 1/경계확인 → 1/리깅확인 → 1/ZIP확인 → 0.
        answers=iter(['1','1','확인','1','확인','1','확인','1','확인','0'])
        output=[];app=SimpleNamespace(actor_name='fixture',ask=lambda _:next(answers),write=output.append)
        with patch('rigging.latest',return_value=self.candidate),patch('rig_console.latest',return_value=self.candidate),\
             patch('rig_console.show_local'),patch('rig_delivery.export_rig',return_value=Path('/tmp/test.zip')) as export,\
             patch('confirmed_console.swim_menu',side_effect=AssertionError('legacy swim must not run')):
            creature_menu(app,self.c)
            export.assert_called_once_with(self.c,self.job,'fixture')
        self.assertTrue((self.job/'review.json').exists())
        self.assertEqual(self.c.checked()['surface_regions']['approved_by'],'fixture')
        self.assertIsNone(self.c.checked()['swim'])
        self.assertFalse(any('완료되지 않았습니다' in row for row in output))

    def test_cancel_does_not_advance_boundary(self):
        self.c.approve('bindings',self.bindings,'fixture')
        answers=iter(['1','','0'])
        app=SimpleNamespace(actor_name='fixture',ask=lambda _:next(answers),write=lambda _:None)
        before=digest(self.c.path)
        with patch('rigging.latest',return_value=self.candidate),patch('rig_console.show_local'):
            creature_menu(app,self.c)
            self.assertEqual(guided_step(self.c)[0],'regions')
        self.assertEqual(digest(self.c.path),before)
        self.assertFalse((self.job/'review.json').exists())

    def test_button_five_routes_missing_rig_checks(self):
        self.c.approve('bindings',self.bindings,'fixture')
        answers=iter(['5','','0'])
        output=[];app=SimpleNamespace(actor_name='fixture',ask=lambda _:next(answers),write=output.append)
        with patch('rigging.latest',return_value=self.candidate),patch('rig_console.show_local'),\
             patch('confirmed_console.export_menu',side_effect=AssertionError('legacy export must not run')):
            creature_menu(app,self.c)
        self.assertTrue(any('다음 단계: 등껍질·살 경계 확인' in row for row in output))

    def test_bad_review_or_technical_failure_never_becomes_ready(self):
        from region_materials import approve_regions
        self.c.approve('bindings',self.bindings,'fixture');approve_regions(self.c,'fixture')
        with patch('rigging.latest',return_value=self.candidate):
            self.assertEqual(guided_step(self.c)[0],'rig_review')
            save(self.job/'review.json',{'actor':'fixture','execution_sha256':'changed'})
            with self.assertRaises(ValueError):guided_step(self.c)
        result=valid_result();result['textures_self_contained']=False
        with patch('rigging.latest',return_value=(self.job,self.req,result)):
            self.assertEqual(guided_step(self.c)[0],'rig_problem')

    def test_existing_skeleton_enters_shape_workflow(self):
        data=self.c.checked();data.pop('surface_regions');data['metadata']['bones']=1;save(self.c.path,data)
        self.c.approve('bindings',self.bindings,'fixture')
        with patch('rigging.latest',return_value=None):
            self.assertEqual(guided_step(self.c)[0],'rig_prepare')


if __name__=='__main__':unittest.main()

class CompletedDeliveryTests(unittest.TestCase):
    setUp=ConfirmedStepsTests.setUp
    def ready(self):
        from region_materials import approve_regions
        from rigging import approve_result
        self.c.approve('bindings',self.bindings,'fixture');approve_regions(self.c,'fixture')
        for name in ['path_samples.json','report.md']:(self.job/'result'/name).write_text('fixture')
        execution=json.loads((self.job/'execution.json').read_text())
        execution['files']=inventory(self.job/'result');save(self.job/'execution.json',execution)
        approve_result(self.job,'fixture')
        from rig_delivery import export_rig
        return export_rig(self.c,self.job,'fixture')

    def test_completed_menu_repeated_one_and_five_never_export_or_confirm(self):
        path=self.ready();before=inventory(self.c.folder)
        answers=iter(['1','1','5','0']);output=[]
        def ask(prompt):
            self.assertEqual(prompt,'선택:');return next(answers)
        app=SimpleNamespace(actor_name='fixture',ask=ask,write=output.append)
        with patch('rigging.latest',return_value=self.candidate),patch('rig_console.latest',return_value=self.candidate),\
             patch('rig_delivery.export_rig',side_effect=AssertionError('completed export must not run')):
            self.assertEqual(guided_step(self.c)[0],'rig_done');creature_menu(app,self.c)
        self.assertEqual(sum(str(path) in row for row in output),3)
        self.assertEqual(inventory(self.c.folder),before)

    def test_changed_looks_requires_new_export(self):
        self.ready();data=self.c.checked();data['looks'][0]['strength']=0.3;save(self.c.path,data)
        with patch('rigging.latest',return_value=self.candidate):
            self.assertEqual(guided_step(self.c)[0],'rig_export')

    def test_tampered_zip_blocks_completion(self):
        path=self.ready();path.write_bytes(b'corrupted')
        with patch('rigging.latest',return_value=self.candidate):
            with self.assertRaisesRegex(ValueError,'ZIP'):guided_step(self.c)

class PreviewDeliveryTests(unittest.TestCase):
    setUp=ConfirmedStepsTests.setUp
    ready=CompletedDeliveryTests.ready

    def previews(self):
        data=self.c.checked();folder=self.c.folder/'비교후보/current';folder.mkdir(parents=True)
        save(self.c.folder/'비교후보/현재_머티리얼.json',{'folder':'비교후보/current',
            'source_fbx_sha256':data['files']['model.fbx'],'looks':data['looks']})
        save(folder/'request.json',{'source_files':data['files'],'looks':data['looks'],
            'regions':{'mask':str(self.c.folder/'mask.png'),'shell_tints':data['surface_regions']['shell_tints']}})
        for look in data['looks']:
            for mode in ('opaque','jelly'):(folder/(look['name']+'_'+mode+'.png')).write_bytes(b'preview-fixture')
        return folder

    def test_portable_gallery_and_eight_images_are_hashed_and_reused(self):
        import re,zipfile
        from rig_delivery import export_rig
        from rig_delivery_status import current_rig_zip
        self.previews();path=self.ready()
        with zipfile.ZipFile(path) as z:
            images=[n for n in z.namelist() if n.startswith('무늬4종_비교/')]
            self.assertEqual(len(images),8)
            page=z.read('먼저읽기.html').decode()
            for target in re.findall(r'(?:src|href)="([^"]+)"',page):
                self.assertIn(target,z.namelist())
            for look in self.c.checked()['looks']:self.assertIn(look['name'],page)
            self.assertIn('MI_LookDev_',page)
        self.assertEqual(current_rig_zip(self.c,self.job),path)
        self.assertEqual(export_rig(self.c,self.job,'fixture'),path)

    def test_changed_preview_invalidates_completion_and_wrong_looks_block(self):
        from rig_delivery_status import current_rig_zip
        from rig_material_preview import preview_files
        folder=self.previews();self.ready()
        next(folder.glob('*_jelly.png')).write_bytes(b'updated-preview')
        self.assertIsNone(current_rig_zip(self.c,self.job))
        request=json.loads((folder/'request.json').read_text());request['looks']=[];save(folder/'request.json',request)
        with self.assertRaisesRegex(ValueError,'설정'):preview_files(self.c,self.c.checked())
