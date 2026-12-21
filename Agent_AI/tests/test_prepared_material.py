"""정리 UV와 다른 원본 맵 혼용 방지·슬롯 이름 연결·UE 실패를 오프라인 검증."""

import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from blender_prepare import prepare_job, prepare_texture_job, finish_job, write_json, run_job, SCHEMA
from pipeline import fingerprint
from prepared_material import prepared_sources, export_prepared_bundle, builder
from delivery import publish_combined_delivery, _verifier
import test_concept_material as concept_fixture
from test_concept_material import ConceptUE, Object, png


class StaticMesh(Object):
    def __init__(self,slots):
        super().__init__('mesh');self.slots=slots;self.assignments=[]
    def get_editor_property(self,key):
        assert key=='static_materials'
        return [SimpleNamespace(get_editor_property=lambda _,name=name:name) for name in self.slots]
    def set_material(self,index,value):self.assignments.append((index,value))


class PreparedUE(ConceptUE):
    def __init__(self,slots,**kwargs):
        super().__init__(**kwargs)
        self.slots=slots
        self.MaterialExpressionConstant3Vector=type('MaterialExpressionConstant3Vector',(),{})
        self.MaterialSamplerType.SAMPLERTYPE_NORMAL='normal'
        self.TextureCompressionSettings.TC_NORMALMAP='normalmap'
        self.MaterialProperty.MP_NORMAL='MP_NORMAL'
        self.StaticMesh=StaticMesh
        self.FbxFactory=lambda:Object('fbx_factory')
        self.FBXImportType=SimpleNamespace(FBXIT_STATIC_MESH='static_mesh')
        self.FBXNormalImportMethod=SimpleNamespace(FBXNIM_IMPORT_NORMALS='import_normals')
        self.FbxImportUI=lambda:SimpleNamespace(set_editor_property=lambda k,v:None,
                                                get_editor_property=lambda k:Object('static_options'))
    def expression(self,material,klass,x,y):
        if klass.__name__=='MaterialExpressionConstant3Vector':
            node=Object('Constant3Vector');self.nodes.append(node);return node
        return super().expression(material,klass,x,y)
    def create(self,name,folder,klass,factory):
        value=super().create(name,folder,klass,factory)
        if name=='M_InternalTissue':self.material=value
        return value
    def import_tasks(self,tasks):
        if Path(tasks[0].props['filename']).suffix!='.fbx':return super().import_tasks(tasks)
        self.import_calls+=1
        task=tasks[0];self.import_log.append(dict(task.props))
        path=task.props['destination_path']+'/'+task.props['destination_name']
        task.props['imported_object_paths']=[path+'.'+task.props['destination_name']]
        self.assets[path]=StaticMesh(self.slots)


class PreparedMaterialTests(unittest.TestCase):
    def setUp(self):
        self.fixture=concept_fixture.ConceptMaterialTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.root=self.fixture.root
        self.current=self.flow.folder/'Blender_정리/현재_결과'
        self.current.mkdir(parents=True)
        raw=self.root/'raw';raw.mkdir();(raw/'input.fbx').write_bytes(b'fixture original')
        job=prepare_job(raw,self.root/'jobs',options={},actor='모의 사용자',context={'work':'job'})
        for name in ('model.fbx','model.blend','report.md'):(job/name).write_bytes(b'fixture prepared '+name.encode())
        self.profile={'kind':'prepared-outer-and-tissue-v1','outer':'Outer_00','outer_slot':'M_Outer',
                      'tissue':'Interior_Tissue_Candidate','tissue_slot':'M_Tissue','tissue_color':'#d3b395','normal_strength':0.0}
        records=[]
        for role in ('color','roughness','metallic','normal'):
            name='textures/baked/'+role+'.png';path=job/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(png((30,70,100)))
            records.append({'role':role,'file':name,'normal_convention':'DirectX tangent / Green -Y' if role=='normal' else None})
        result={'schema':SCHEMA,'job_id':job.name,'status':'needs_review','material_profile':self.profile,
                'after':[{'uv':[{'nonfinite_triangles':0}]}],'textures':records,
                'outputs':['model.fbx','model.blend','report.md',*[r['file'] for r in records]]}
        write_json(job/'result.json',result);finish_job(job)
        import shutil
        shutil.copytree(job,self.current,dirs_exist_ok=True)
        self.flow.receive_model(self.current/'model.fbx',[],'fixture prepared','모의 사용자','시험',replace_existing=True)
        self.fixture.observations['meshes']*=2
        self.fixture.inspect()

    def tearDown(self):self.fixture.tearDown()

    def exported(self):
        folder,archive=export_prepared_bundle(self.flow,actor='모의 사용자',evidence='오프라인 전달 시험',standalone=True)
        config=builder.verify_bundle(folder)
        return folder,archive,config

    def test_export_keeps_exact_model_uv_maps_and_original_decisions(self):
        before=self.flow.status();folder,archive,config=self.exported();after=self.flow.status()
        for key in ('model','report','selected','attempts','stage'):self.assertEqual(before[key],after[key])
        self.assertEqual((folder/'prepared_model.fbx').read_bytes(),(self.current/'model.fbx').read_bytes())
        self.assertEqual(config['outer_config']['normal_strength'],0)
        self.assertEqual(config['outer_config']['scalars']['EmissionStrength'],0)
        self.assertEqual(config['outer_config']['scalars']['PreviewReveal'],0)
        with zipfile.ZipFile(archive) as stream:self.assertEqual(len(stream.namelist()),len(builder.FILES)+1)

    def test_unregistered_other_model_blocks_without_export(self):
        other=self.root/'other.fbx';other.write_bytes(b'other geometry and UV')
        self.flow.receive_model(other,[],'fixture','모의','시험',replace_existing=True);self.fixture.inspect()
        with self.assertRaisesRegex(ValueError,'등록 모델이 다릅니다'):self.exported()
        self.assertFalse((self.flow.folder/'머티리얼_내보내기').exists())

    def test_mutated_bake_or_result_is_not_exported(self):
        (self.current/'textures/baked/color.png').write_bytes(png((1,2,3)))
        with self.assertRaises(ValueError):self.exported()

    def test_normal_map_and_two_materials_have_separate_defaults(self):
        folder,_,config=self.exported();config['outer_config']['mode']='production'
        ue=PreparedUE(['M_Tissue','M_Outer']);report={'saved_assets':[]}
        builder.create_assets(ue,folder,config,report)
        root=config['outer_config']['asset_root']
        normal=ue.assets[root+'/T_SurfaceNormalDX']
        self.assertFalse(normal.props['srgb']);self.assertFalse(normal.props['flip_green_channel'])
        self.assertEqual(normal.props['compression_settings'],'normalmap')
        self.assertEqual(len(ue.saved),10)
        self.assertEqual(ue.assets[root+'/MI_Tissue_Initial'].props['PreviewReveal'],0)
        self.assertEqual(ue.assets[root+'/MI_Tissue_LookDevOnly'].props['PreviewReveal'],1)
        builder.import_model(ue,folder,config,report)
        mesh=ue.assets[root+'/SM_Creature_LookDevOnly']
        self.assertIs(mesh.assignments[0][1],ue.assets[root+'/MI_Tissue_LookDevOnly'])
        self.assertIs(mesh.assignments[1][1],ue.assets[root+'/MI_Concept_LookDevOnly'])
        self.assertFalse(ue.import_log[-1]['save']);self.assertFalse(ue.import_log[-1]['replace_existing'])

    def test_unknown_slot_does_not_partially_assign(self):
        mesh=StaticMesh(['M_Outer','wrong'])
        with self.assertRaises(RuntimeError):builder.assign_materials(mesh,{'profile':self.profile},{'outer':1,'tissue':2})
        self.assertFalse(mesh.assignments)

    def test_demo_compile_failure_and_existing_assets_do_not_overwrite(self):
        folder,_,config=self.exported();ue=PreparedUE(['M_Outer','M_Tissue'])
        with self.assertRaises(ValueError):builder.create_assets(ue,folder,config,{'saved_assets':[]})
        self.assertEqual(ue.import_calls,0)
        config['outer_config']['mode']='production'
        ue=PreparedUE(['M_Outer','M_Tissue'],compile_errors=['fixture failure'])
        with self.assertRaises(RuntimeError):builder.create_assets(ue,folder,config,{'saved_assets':[]})
        self.assertFalse(ue.saved)
        ue=PreparedUE(['M_Outer','M_Tissue']);ue.assets[config['outer_config']['asset_root']+'/M_InternalTissue']=Object()
        with self.assertRaises(ValueError):builder.create_assets(ue,folder,config,{'saved_assets':[]})
        self.assertEqual(ue.import_calls,0)

    def test_texture_request_stages_target_and_changed_target_blocks_execution(self):
        raw=self.root/'newmaps';raw.mkdir();(raw/'mesh.fbx').write_bytes(b'new textured fixture')
        (raw/'BaseColor.png').write_bytes(png((30,100,200)))
        job=prepare_texture_job(raw,self.current,self.root/'requests',actor='모의',context={'work':'job'})
        request=json.loads((job/'request.json').read_text())
        self.assertEqual(request['options']['mode'],'texture_transfer')
        self.assertEqual((job/'target/model.blend').read_bytes(),(self.current/'model.blend').read_bytes())
        (self.current/'model.blend').write_bytes(b'changed after request')
        with patch('blender_prepare.subprocess.Popen') as popen:
            with self.assertRaises(ValueError):run_job(job)
            popen.assert_not_called()

    def test_combined_zip_has_blend_reports_and_exactly_one_fbx_without_nested_zip(self):
        before=self.flow.status()
        folder,_,_=self.exported()
        root=self.current;module=_verifier(root)
        _,_,metadata=module.verify_delivery(root)
        archive=root/'job_전달.zip'
        self.assertTrue(archive.is_file())
        self.assertFalse(list((root/'언리얼').glob('*.fbx')))
        with zipfile.ZipFile(archive) as stream:
            names=stream.namelist()
            self.assertEqual([p for p in names if p.endswith('.fbx')],['job/model.fbx'])
            self.assertFalse(any(p.endswith('.zip') for p in names))
            for name in ('model.blend','report.md','검수/기본구조.json','언리얼/02_create_material.py'):
                self.assertIn('job/'+name,names)
            self.assertEqual(stream.read('job/model.fbx'),(folder/'prepared_model.fbx').read_bytes())
        after=self.flow.status()
        for key in ('model','report','selected','attempts','stage'):
            self.assertEqual(before[key],after[key])
        self.assertIn('통합 ZIP',(self.flow.folder/'파일_안내.md').read_text())

    def test_combined_ue_uses_shared_canonical_model_and_maps(self):
        self.exported();root=self.current
        prepared,config,metadata=_verifier(root).verify_delivery(root)
        config['outer_config']['mode']='production'
        ue=PreparedUE(['M_Tissue','M_Outer']);report={'saved_assets':[]}
        paths={role:root/path for role,path in metadata['maps'].items()}
        prepared.create_assets(ue,root/'언리얼',config,report,texture_paths=paths)
        self.assertEqual({Path(p['filename']) for p in ue.import_log},set(paths.values()))
        prepared.import_model(ue,root/'언리얼',config,report,model_path=root/'model.fbx')
        self.assertEqual(ue.import_log[-1]['filename'],str(root/'model.fbx'))
        self.assertEqual(report['slot_assignment'],['tissue','outer'])

    def test_combined_manifest_rejects_path_escape_and_modified_model(self):
        self.exported();root=self.current;verifier=_verifier(root)
        path=root/'전달_목록.json';metadata=json.loads(path.read_text())
        metadata['maps']['color']='../outside.png';write_json(path,metadata)
        with self.assertRaises(ValueError):verifier.verify_delivery(root)
        metadata['maps']['color']='textures/baked/color.png';write_json(path,metadata)
        (root/'model.fbx').write_bytes(b'wrong geometry/UV')
        with self.assertRaises(ValueError):verifier.verify_delivery(root)

    def test_repackage_preserves_user_notes_but_removes_obsolete_generated_zip(self):
        folder,_,_=self.exported()
        old_archive=(self.current/'job_전달.zip').read_bytes()
        (self.current/'사용자메모.txt').write_text('수동 확인 메모')
        before=self.flow.status()
        publish_combined_delivery(self.flow,folder)
        archives=list((self.flow.folder/'Blender_정리/실행기록/이전_현재결과').glob('*/사용자메모.txt'))
        self.assertEqual(len(archives),1)
        self.assertEqual(archives[0].read_text(),'수동 확인 메모')
        self.assertFalse((archives[0].parent/'job_전달.zip').exists())
        self.assertFalse((self.current/'사용자메모.txt').exists())
        self.assertEqual(before,self.flow.status())

    def test_outer_only_result_also_creates_unified_zip_and_correct_slot(self):
        result_path=self.current/'result.json';result=json.loads(result_path.read_text())
        result['material_profile'].update(tissue=None,tissue_slot=None,uv_layout_quality='rendered_candidate_not_full_uv_audit')
        write_json(result_path,result)
        manifest_path=self.current/'manifest.json';manifest=json.loads(manifest_path.read_text())
        manifest['result']=fingerprint(result_path);write_json(manifest_path,manifest)
        self.fixture.observations['meshes']=self.fixture.observations['meshes'][:1];self.fixture.inspect()
        folder,_,config=self.exported();config['outer_config']['mode']='production'
        self.assertTrue((self.current/'job_전달.zip').is_file())
        ue=PreparedUE(['M_Outer']);report={'saved_assets':[]}
        builder.create_assets(ue,folder,config,report)
        self.assertEqual(len(report['saved_assets']),7)
        self.assertFalse(any('/M_InternalTissue' in path for path in ue.assets))
        builder.import_model(ue,folder,config,report)
        self.assertEqual(report['slot_assignment'],['outer'])

    def test_new_result_needing_input_shows_reason_without_falling_back_to_legacy_export(self):
        from prepared_material import has_prepared_material
        result_path=self.current/'result.json';result=json.loads(result_path.read_text())
        result.pop('material_profile')
        result['delivery_readiness']={'status':'needs_input','reasons':['Meshy 색상 맵 필요']}
        write_json(result_path,result)
        manifest_path=self.current/'manifest.json';manifest=json.loads(manifest_path.read_text())
        manifest['result']=fingerprint(result_path);write_json(manifest_path,manifest)
        self.assertTrue(has_prepared_material(self.flow))
        before=self.flow.status()
        with self.assertRaisesRegex(ValueError,'Meshy 색상 맵 필요'):self.exported()
        self.assertEqual(before,self.flow.status())
        self.assertFalse((self.flow.folder/'머티리얼_내보내기').exists())

    def test_agent_material_menu_creates_and_displays_combined_archive(self):
        from agent import ConsoleApp
        answers=iter(['1','확인']);output=[]
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(answers),write=output.append)
        app.actor_name='오프라인 시험'
        app.export_material(self.flow)
        archive=self.current/'job_전달.zip'
        self.assertTrue(archive.is_file())
        self.assertTrue(any(str(archive) in line for line in output))

    def test_default_export_creates_no_standalone_payload_and_identical_repeat_reuses_zip(self):
        folder,archive=export_prepared_bundle(self.flow,actor='모의',evidence='첫 내보내기')
        self.assertFalse((self.flow.folder/'머티리얼_내보내기').exists())
        configs=list((self.flow.folder/'Blender_정리/실행기록/재질_설정').iterdir())
        self.assertEqual(len(configs),1)
        self.assertFalse(list(configs[0].glob('*.fbx')))
        self.assertFalse(list(configs[0].glob('*.png'))) # 설정은 기존 원본을 참조한다.
        before=fingerprint(archive);mtime=archive.stat().st_mtime_ns
        paths=set(self.flow.folder.rglob('*'));exports=len(self.flow.status()['material_exports'])
        folder2,archive2=export_prepared_bundle(self.flow,actor='다른 모의',evidence='동일 요청 반복')
        self.assertEqual(archive2,archive);self.assertEqual(fingerprint(archive2),before)
        self.assertEqual(archive2.stat().st_mtime_ns,mtime)
        self.assertEqual(set(self.flow.folder.rglob('*')),paths)
        self.assertEqual(len(self.flow.status()['material_exports']),exports)

    def test_changed_zip_is_not_silently_reused_or_overwritten(self):
        _,archive=export_prepared_bundle(self.flow,actor='모의',evidence='시험')
        with zipfile.ZipFile(archive,'a') as stream:stream.writestr('user_note.txt','keep')
        modified=fingerprint(archive)
        with self.assertRaisesRegex(ValueError,'ZIP이 변경'):
            export_prepared_bundle(self.flow,actor='모의',evidence='반복')
        self.assertEqual(fingerprint(archive),modified)

    def test_same_model_registration_does_not_add_folder_or_reset_inspection(self):
        before=self.flow.status();folders=list((self.flow.folder/'반환모델_원본').iterdir())
        result=self.flow.receive_model(self.current/'model.fbx',[],'fixture','모의','반복 등록',replace_existing=True)
        after=self.flow.status();self.assertTrue(result['reused'])
        self.assertEqual(list((self.flow.folder/'반환모델_원본').iterdir()),folders)
        for key in ('stage','model','report','selected','attempts'):self.assertEqual(after[key],before[key])

    def test_legacy_payload_compaction_keeps_recorded_zip_manifest_and_current(self):
        from storage import optimize_history
        folder,archive,_=self.exported();before=self.flow.status()
        archive_digest=fingerprint(archive);manifest_digest=fingerprint(folder/'manifest.json')
        current_digest=fingerprint(self.current/'model.blend')
        result=optimize_history(self.flow.folder,compact_legacy=True)
        self.assertGreater(result['removed_files'],0)
        self.assertFalse((folder/'prepared_model.fbx').exists())
        self.assertEqual(fingerprint(archive),archive_digest)
        self.assertEqual(fingerprint(folder/'manifest.json'),manifest_digest)
        self.assertEqual(fingerprint(self.current/'model.blend'),current_digest)
        self.assertEqual(self.flow.status(),before)

    def test_console_registers_only_runtime_files_and_second_accept_does_not_copy(self):
        from agent import ConsoleApp
        answers=iter(['','확인','','확인']);output=[]
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(answers),write=output.append)
        app.actor_name='모의 사용자'
        app.accept_blender_result(self.flow)
        files=self.flow.status()['model']['files']
        self.assertEqual(len(files),5) # FBX + 맵4개. .blend/보고서는 현재 결과에만 보관.
        self.assertFalse(any(f['path'].endswith('.blend') for f in files))
        folders=list((self.flow.folder/'반환모델_원본').iterdir())
        app.accept_blender_result(self.flow)
        self.assertEqual(list((self.flow.folder/'반환모델_원본').iterdir()),folders)
        self.assertTrue(any('새 사본을 만들지 않았습니다' in line for line in output))
