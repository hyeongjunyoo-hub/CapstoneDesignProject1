"""실패 진단→해결안→명시 승인→새 요청1회의 경계를 모의 Blender로 검증한다."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from blender_recovery import diagnose_recovery,recovery_interactive
from blender_prepare import input_inventory,validate_options
from blender_console import show_result
from guided_workflow import next_action
from pipeline import fingerprint
import test_prepared_material as prepared


class BlenderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=prepared.PreparedMaterialTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.current=self.fixture.current;self.output=[]
        self.raw=self.fixture.root/'recovery_input';self.raw.mkdir()
        (self.raw/'fixture.fbx').write_bytes(b'synthetic input')
        for name in ('basecolor.png','roughness.png','metallic.png'):
            (self.raw/name).write_bytes(b'synthetic map')
        self.path=self.current/'result.json';self.manifest_path=self.current/'manifest.json'
        result=json.loads(self.path.read_text())
        result['before']=[{'name':'Mesh0','polygons':10000,'quads':9987,'boundary_edges':15,
                           'uv':[{'nonfinite_triangles':0}],'materials':['M']}]
        result['operations']=[{'object':'Outer_00','remesh':{'status':'failed','reason':'Remeshing failed'}}]
        result['errors']=['Outer_00: 리메시 실패. 정리 사본을 보존했으며 자동 Voxel 대체하지 않음.']
        result['delivery_readiness']={'status':'needs_input','reasons':['리메시 실패']}
        self.path.write_text(json.dumps(result))
        manifest=json.loads(self.manifest_path.read_text());manifest['result']=fingerprint(self.path)
        selected=self.flow.status()['selected']
        manifest['concept']={'sha256':selected['sha256'],'bytes':selected['bytes']}
        manifest['source_files']=input_inventory(self.raw)[1]
        self.manifest_path.write_text(json.dumps(manifest))
    def tearDown(self):self.fixture.tearDown()
    def update_result(self,fn):
        result=json.loads(self.path.read_text());fn(result);self.path.write_text(json.dumps(result))
        manifest=json.loads(self.manifest_path.read_text());manifest['result']=fingerprint(self.path)
        self.manifest_path.write_text(json.dumps(manifest))
    def run_recovery(self,answer):
        return recovery_interactive(self.flow,read=lambda _:answer,write=self.output.append,
                                     human=lambda _:('모의','승인'))

    def test_quad_failure_has_readonly_diagnosis_and_next_action(self):
        before=self.flow.status();raw=self.path.read_bytes()
        plan=diagnose_recovery(self.flow)
        self.assertTrue(plan['available']);self.assertEqual(plan['facts']['quads'],9987)
        self.assertEqual(plan['facts']['boundary_edges'],15)
        self.assertEqual(next_action(self.flow)['action'],'recover')
        self.assertEqual(self.flow.status(),before);self.assertEqual(self.path.read_bytes(),raw)

    def test_cancel_has_no_file_creation_execution_or_state_change(self):
        before=self.flow.status();files={str(p) for p in self.flow.folder.rglob('*')}
        with patch('blender_recovery.run_job') as run,patch('blender_recovery.prepare_job') as prepare:
            self.run_recovery('')
        run.assert_not_called();prepare.assert_not_called()
        self.assertEqual(before,self.flow.status());self.assertEqual(files,{str(p) for p in self.flow.folder.rglob('*')})
        self.assertIn('취소','\n'.join(self.output))

    def test_explicit_approval_runs_exactly_once_with_preserve_and_no_interior(self):
        before=self.flow.status();job=self.fixture.root/'new_job';job.mkdir()
        with patch('blender_recovery.find_blender',return_value=Path('/bin/true')), \
             patch('blender_recovery.prepare_job',return_value=job) as prepare, \
             patch('blender_recovery.index_input_textures'), \
             patch('blender_recovery.run_job') as run, \
             patch('blender_recovery.publish_result',return_value=self.current):
            self.run_recovery('확인')
        run.assert_called_once()
        options=prepare.call_args.kwargs['options']
        self.assertEqual(options['mode'],'preserve');self.assertFalse(options['interior'])
        self.assertEqual(prepare.call_args.kwargs['context']['recovery']['approval'],'explicit_user_confirmation')
        self.assertEqual(self.flow.status(),before)
        self.assertIn('목표 면 수를 맞추는 작업은 하지 않습니다','\n'.join(self.output))

    def test_failed_execution_is_not_retried(self):
        with patch('blender_recovery.find_blender',return_value=Path('/bin/true')), \
             patch('blender_recovery.prepare_job',return_value=self.fixture.root/'new_job'), \
             patch('blender_recovery.index_input_textures'), \
             patch('blender_recovery.run_job',side_effect=RuntimeError('synthetic failure')) as run:
            with self.assertRaisesRegex(RuntimeError,'synthetic failure'):self.run_recovery('확인')
        run.assert_called_once()

    def test_changed_source_blocks_plan(self):
        (self.raw/'fixture.fbx').write_bytes(b'changed')
        plan=diagnose_recovery(self.flow)
        self.assertFalse(plan['available']);self.assertTrue(plan['blocked'])
        with patch('blender_recovery.run_job') as run:self.run_recovery('확인')
        run.assert_not_called()

    def test_changed_during_consent_blocks_new_request(self):
        def consent(_):
            (self.raw/'fixture.fbx').write_bytes(b'changed during confirmation');return '확인'
        with patch('blender_recovery.prepare_job') as prepare:
            with self.assertRaisesRegex(ValueError,'바뀌었습니다'):
                recovery_interactive(self.flow,read=consent,write=self.output.append)
        prepare.assert_not_called()

    def test_missing_map_blocks_instead_of_guessing_packed_channels(self):
        (self.raw/'metallic.png').rename(self.raw/'packed_metallic_roughness.png')
        manifest=json.loads(self.manifest_path.read_text());manifest['source_files']=input_inventory(self.raw)[1]
        self.manifest_path.write_text(json.dumps(manifest))
        plan=diagnose_recovery(self.flow)
        self.assertFalse(plan['available']);self.assertTrue(any('분리 맵' in x for x in plan['blocked']))

    def test_nonquad_and_multiple_meshes_not_automatically_repaired(self):
        self.update_result(lambda r:r['before'][0].update(quads=0))
        self.assertFalse(diagnose_recovery(self.flow)['available'])
        self.update_result(lambda r:r['before'].append(r['before'][0].copy()))
        self.assertFalse(diagnose_recovery(self.flow)['available'])

    def test_other_errors_are_not_hidden_by_proposal(self):
        self.update_result(lambda r:r['errors'].append('FBX 재임포트 실패'))
        self.assertFalse(diagnose_recovery(self.flow)['available'])

    def test_unknown_error_with_same_count_as_remesh_failure_is_blocked(self):
        self.update_result(lambda r:r.update(errors=['정체를 알 수 없는 별도 오류']))
        self.assertFalse(diagnose_recovery(self.flow)['available'])

    def test_failed_output_is_not_labelled_delivery_fbx(self):
        show_result(self.current,self.output.append)
        self.assertIn('보존 FBX (실패 확인용)','\n'.join(self.output))
        self.assertNotIn('전달 후보 FBX','\n'.join(self.output))

    def test_preserve_mode_does_not_require_new_polygon_target(self):
        options=validate_options({'mode':'preserve'})
        self.assertFalse(options['interior']);self.assertEqual(options['mode'],'preserve')
