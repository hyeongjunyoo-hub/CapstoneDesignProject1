import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from confirmed_assets import ConfirmedCreature, digest, inventory, save
from rigging import (validate_settings,prepare,run,checked,technical_ready,approve_result)
from rig_delivery import export_rig
from swim_math import path_sample,fin_angle


def settings():
    return {'front':'-Y','up':'+Z','motion':'fins_tail','period':4,
            'fin_degrees':12,'tail_degrees':4,'fin_start':.3,'shell_start':.55,
            'path_radius':2,'path_seconds':24}


def valid_result():
    return {'mode':'rig','textures_self_contained':True,'signature':{'uv':['uvhash']},'rig':{'bones':15},
      'checks':{'topology_unchanged':True,'all_vertices_weighted':True,'finite_weights':True,
        'finite_deformation':True,'loop_max_distance':0,'deformation_max_distance':.1},
      'roundtrip':{'meshes':1,'armatures':1,'bones':15,'has_action':True,'has_skin':True,
                   'uv_layers':1,'normalized_skin':True,'duration_seconds':4,'loop_max_distance':0}}


class RigTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);source=self.root/'확정생물/Test/원본';source.mkdir(parents=True)
        (source/'model.fbx').write_bytes(b'fixture')
        (source/'fixture_texture.png').write_bytes(b'unit-test-map')
        self.creature=ConfirmedCreature(self.root,'Test')
        metadata={'meshes':[{'slots':['Body'],'uv_sets':1}], 'bones':0,'skins':0,'animations':[]}
        self.creature.register(source,inspector=lambda p:metadata)

    def job(self):
        job=prepare(self.creature,'rig','test',settings());result=valid_result()
        (job/'result').mkdir();(job/'result/rigged.fbx').write_bytes(b'rig')
        for name in ['model.blend','path_samples.json','유영_미리보기.html','report.md']:
            (job/'result'/name).write_text('unit-test-result')
        save(job/'result.json',result)
        save(job/'execution.json',{'status':'needs_review','files':inventory(job/'result'),
             'request_sha256':digest(job/'request.json'),'result_sha256':digest(job/'result.json')})
        return job

    def test_direction_and_finite_settings(self):
        validate_settings(settings())
        for key,value in [('up','+Y'),('period',float('nan')),('fin_start',True),('motion','guess')]:
            value_settings=settings();value_settings[key]=value
            with self.assertRaises(ValueError):validate_settings(value_settings)

    def test_no_second_execution(self):
        job=self.job()
        execution=json.loads((job/'execution.json').read_text());execution['status']='failed'
        save(job/'execution.json',execution)
        with self.assertRaisesRegex(ValueError,'이미 실행'):run(job)

    def test_same_valid_job_reused_without_process(self):
        job=self.job()
        with patch('rigging.subprocess.Popen',side_effect=AssertionError('must not launch')):
            self.assertEqual(run(job),valid_result())
        self.assertEqual(prepare(self.creature,'rig','other',settings()),job)

    def test_incomplete_period_does_not_create_loop_jump(self):
        for key,value in [('period',4.123),('path_seconds',23)]:
            candidate=settings();candidate[key]=value
            with self.assertRaises(ValueError):validate_settings(candidate)

    def test_rig_menu_cancellation_does_not_execute(self):
        from rig_console import menu
        from types import SimpleNamespace
        replies=iter(['1','0'])
        app=SimpleNamespace(write=lambda s:None,ask=lambda s:next(replies))
        with patch('rig_console.latest',return_value=None),patch('confirmed_console.approved',return_value=None),patch('rig_console.run') as execute:
            menu(app,self.creature)
            execute.assert_not_called()

    def test_request_and_output_tamper(self):
        job=self.job();(job/'result/rigged.fbx').write_bytes(b'changed')
        with self.assertRaises(ValueError):checked(job)
        job=self.job();request=json.loads((job/'request.json').read_text());request['actor']='other'
        save(job/'request.json',request)
        with self.assertRaises(ValueError):checked(job)

    def test_source_change_blocks_review(self):
        job=self.job();data=self.creature.load();(Path(data['source'])/'model.fbx').write_bytes(b'changed')
        with self.assertRaises(ValueError):approve_result(job,'test')

    def test_failed_skin_and_loop_block_acceptance(self):
        result=valid_result();self.assertTrue(technical_ready(result))
        for category,key,value in [('roundtrip','normalized_skin',False),('checks','loop_max_distance',.2),
                                   ('checks','deformation_max_distance',0),('roundtrip','has_action',False)]:
            candidate=copy.deepcopy(result);candidate[category][key]=value
            self.assertFalse(technical_ready(candidate))

    def test_export_needs_review_and_maps(self):
        job=self.job()
        with self.assertRaises((ValueError,OSError)):export_rig(self.creature,job,'test')
        approve_result(job,'test')
        with self.assertRaises(ValueError):export_rig(self.creature,job,'test')

    def test_zip_reuse_and_tamper_block(self):
        import zipfile
        self.creature.approve('bindings',[{'slot':'Body','base':'fixture_texture.png',
            'emission':None,'opacity':None,'opacity_channel':'R','roughness':None,'metallic':None}],'test')
        job=self.job();approve_result(job,'test')
        path=export_rig(self.creature,job,'test')
        self.assertEqual(export_rig(self.creature,job,'test'),path)
        with zipfile.ZipFile(path) as archive:
            self.assertIn('Model/rigged.fbx',archive.namelist())
            self.assertIn('rigged_swim_builder.py',archive.namelist())
        path.write_bytes(path.read_bytes()+b'tampered')
        with self.assertRaises(ValueError):export_rig(self.creature,job,'test')

    def test_unreal_bundle_reader_blocks_escape_and_map_changes(self):
        import runpy
        from rig_delivery import TEMPLATE
        api=runpy.run_path(str(TEMPLATE))
        folder=self.root/'bundle';folder.mkdir();save(folder/'bundle.json',{'test':True})
        save(folder/'manifest.json',{'files':inventory(folder)})
        self.assertEqual(api['checked_bundle'](folder),{'test':True})
        save(folder/'bundle.json',{'test':False})
        with self.assertRaises(ValueError):api['checked_bundle'](folder)
        save(folder/'manifest.json',{'files':{'../outside':'hash'}})
        with self.assertRaises(ValueError):api['checked_bundle'](folder)

    def test_source_unchanged_during_preparation(self):
        original=self.creature.checked();job=prepare(self.creature,'rig','test',settings())
        self.assertEqual(original,self.creature.checked())
        self.assertEqual(inventory(job/'input'),original['files'])

    def test_existing_skeleton_is_not_overwritten(self):
        data=self.creature.load();data['metadata']['bones']=3;save(self.creature.path,data)
        before=inventory(self.creature.checked()['source'])
        job=prepare(self.creature,'rig','test',settings())
        self.assertEqual(inventory(job/'input'),before)
        self.assertEqual(inventory(self.creature.checked()['source']),before)

    def test_pose_and_travel_loop_and_positive_speed(self):
        import math
        for segment in range(5):
            self.assertAlmostEqual(fin_angle(0,4,segment,1,12),fin_angle(4,4,segment,1,12))
        a,yaw=path_sample(0,4,2,24);b,other=path_sample(24,4,2,24)
        self.assertLess(sum((x-y)**2 for x,y in zip(a,b)),1e-20)
        self.assertAlmostEqual(other-yaw,2*math.pi)
        angles=[path_sample(i/24,4,2,24)[1] for i in range(577)]
        self.assertTrue(all(b>a for a,b in zip(angles,angles[1:])))


if __name__=='__main__':unittest.main()
