"""확정 에셋 경로: 원본 보존, 슬롯 연결, 승인/구독 분리, 독립 ZIP과 UE 노드 계약."""
from copy import deepcopy
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from confirmed_assets import (ConfirmedCreature, default_proposals, digest, inventory, propose_bindings,
                              propose_looks, save, safe_file, validate_looks, validate_swim, linked_movement)
from confirmed_delivery import export_confirmed, checked_export, TEMPLATE

spec=importlib.util.spec_from_file_location('confirmed_ue',TEMPLATE)
ue_builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(ue_builder)


def metadata():
    return {'bones':143,'skins':1,'animations':[{'name':'Unreal Take','begin':0,'end':0,'duration':0}],
            'meshes':[{'name':'Jelly','vertices':1432,'faces':2044,'slots':['Outside','Inside','Tentacles'],
                       'uv_sets':1,'bounds_min':[-10,-10,0],'bounds_max':[10,10,30]}]}


class Object:
    def __init__(self,**kw):self.props=kw;self.modified=False
    def set_editor_property(self,k,v):self.props[k]=v
    def get_editor_property(self,k):return self.props[k]
    def modify(self):self.modified=True


def fake_ue():
    objects={};nodes=[];connections=[];properties=[];scalars=[];vectors=[]
    names=['Custom','TextureSampleParameter2D','PreSkinnedLocalPosition','Transform','Time','TextureCoordinate',
           'ComponentMask','ScalarParameter','VectorParameter','LinearInterpolate','Multiply','Add','OneMinus']
    types={n:type(n,(Object,),{}) for n in names}
    def node(mat,kind,*coords):
        obj=kind();nodes.append(obj);return obj
    pins={'LinearInterpolate':{'A','B','Alpha'},'Multiply':{'A','B'},'Add':{'A','B'},'Transform':{'Input'},'ComponentMask':{'Input'},'OneMinus':{'Input'}}
    def connect(source,output,target,key):
        kind=type(target).__name__
        valid={i.props['input_name'] for i in target.props['inputs']} if kind=='Custom' else pins.get(kind,set())
        if key not in valid:raise AssertionError((kind,key))
        if output and type(source).__name__!='TextureSampleParameter2D':raise AssertionError(output)
        connections.append((source,output,target,key));return True
    def create(name,root,kind,factory):
        obj=kind();objects[root+'/'+name]=obj;return obj
    def import_tasks(tasks):
        for task in tasks:
            p=task.props['destination_path']+'/'+task.props['destination_name'];objects[p]=Object()
            task.props['imported_object_paths']=[p]
    ue=SimpleNamespace(**{'MaterialExpression'+n:kind for n,kind in types.items()})
    ue.LinearColor=lambda *args:args;ue.CustomInput=Object
    ue.Material=type('Material',(Object,),{});ue.MaterialInstanceConstant=type('MI',(Object,),{})
    ue.MaterialFactoryNew=Object;ue.MaterialInstanceConstantFactoryNew=Object;ue.AssetImportTask=Object
    ue.MaterialProperty=SimpleNamespace(**{k:k for k in ['MP_BASE_COLOR','MP_EMISSIVE_COLOR','MP_OPACITY','MP_ROUGHNESS','MP_METALLIC','MP_WORLD_POSITION_OFFSET']})
    ue.CustomMaterialOutputType=SimpleNamespace(CMOT_FLOAT1=1,CMOT_FLOAT3=3)
    ue.MaterialVectorCoordTransformSource=SimpleNamespace(TRANSFORMSOURCE_LOCAL=1)
    ue.MaterialVectorCoordTransform=SimpleNamespace(TRANSFORM_WORLD=2)
    ue.MaterialSamplerType=SimpleNamespace(SAMPLERTYPE_COLOR=1,SAMPLERTYPE_MASKS=2)
    ue.BlendMode=SimpleNamespace(BLEND_TRANSLUCENT=1);ue.MaterialShadingModel=SimpleNamespace(MSM_DEFAULT_LIT=1)
    ue.TranslucencyLightingMode=SimpleNamespace(TLM_SURFACE_PER_PIXEL_LIGHTING=1)
    ue.TextureCompressionSettings=SimpleNamespace(TC_MASKS=1)
    ue.SystemLibrary=SimpleNamespace(get_engine_version=lambda:'5.8.3-test')
    ue.EditorAssetLibrary=SimpleNamespace(does_directory_exist=lambda root:any(n.startswith(root+'/') for n in objects),
        load_asset=lambda name:objects.get(name),save_loaded_asset=lambda obj:True)
    ue.AssetToolsHelpers=SimpleNamespace(get_asset_tools=lambda:SimpleNamespace(create_asset=create,import_asset_tasks=import_tasks))
    def scalar(mi,k,v):scalars.append((mi,k,v));return True
    def vector(mi,k,v):vectors.append((mi,k,v));return True
    ue.MaterialEditingLibrary=SimpleNamespace(create_material_expression=node,connect_material_expressions=connect,
        connect_material_property=lambda n,output,key:properties.append((n,key)) or True,
        layout_material_expressions=lambda m:None,recompile_material=lambda m:None,
        set_material_instance_parent=lambda mi,m:mi.props.update(parent=m),set_material_instance_scalar_parameter_value=scalar,
        set_material_instance_vector_parameter_value=vector,update_material_instance=lambda m:None)
    ue.log=lambda msg:None
    ue._test=SimpleNamespace(objects=objects,nodes=nodes,connections=connections,properties=properties,scalars=scalars,vectors=vectors)
    return ue


def selected_actor(ue,slots):
    ue.SkeletalMeshComponent=type('SkeletalComponent',(Object,),{})
    ue.StaticMeshComponent=type('StaticComponent',(Object,),{})
    ue.AnimSequence=type('AnimSequence',(Object,),{})
    ue.EditorActorSubsystem=Object;ue.AnimationMode=SimpleNamespace(ANIMATION_SINGLE_NODE=1)
    ue.SingleAnimationPlayData=Object;ue.ScopedEditorTransaction=lambda label:nullcontext()
    mesh=Object(skeleton='same skeleton')
    mesh.get_path_name=lambda:'/Game/Jelly.Jelly'
    mesh.get_bounds=lambda:SimpleNamespace(origin=SimpleNamespace(x=0,y=0,z=50),box_extent=SimpleNamespace(x=10,y=10,z=50))
    comp=ue.SkeletalMeshComponent(skeletal_mesh_asset=mesh)
    comp.get_material_slot_names=lambda:slots
    comp.set_material=lambda i,m:comp.props.update({'material_'+str(i):m})
    actor=SimpleNamespace(get_components_by_class=lambda cls:[comp] if isinstance(comp,cls) else [])
    ue.get_editor_subsystem=lambda cls:SimpleNamespace(get_selected_level_actors=lambda:[actor])
    return comp,mesh


class ConfirmedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name);self.root=self.base/'Agent_AI'
        self.source=self.root/'확정생물/04_JellyfishMoon/원본';self.source.mkdir(parents=True)
        (self.source/'Jelly.fbx').write_bytes(b'confirmed FBX fixture')
        (self.source/'Textures').mkdir()
        for slot in ('Outside','Inside','Tentacles'):
            for role in ('BaseColor','Emission','Opacity'):
                (self.source/'Textures'/f'{slot}_{role}.png').write_bytes((slot+role).encode())
        self.before=inventory(self.source)
        self.creature=ConfirmedCreature(self.root,self.source.parent.name)
        self.creature.register(self.source,lambda p:metadata())

    def tearDown(self):
        self.assertEqual(inventory(self.source),self.before)
        self.temp.cleanup()

    def ready(self,swim=None):
        self.creature.approve('bindings',propose_bindings(self.creature.checked()),'테스트 작업자')
        self.creature.approve('looks',default_proposals(),'테스트 작업자')
        self.creature.approve('swim',swim or {'mode':'none'},'테스트 작업자')

    def test_registration_does_not_fabricate_generation_or_animation(self):
        data=self.creature.checked()
        self.assertEqual(data['metadata']['animations'][0]['duration'],0)
        self.assertEqual(data['looks'],[]);self.assertIsNone(data['swim'])
        self.assertFalse((self.root/'작업').exists())
        self.assertEqual({p.name for p in self.creature.folder.iterdir()},{'등록.json','원본'})

    def test_agent_provenance_uses_fbx_hash_not_name(self):
        state=self.root/'작업/other_001/흐름/state.json'
        save(state,{'model':{'entrypoint':{'sha256':digest(self.source/'Jelly.fbx')}}})
        other=ConfirmedCreature(self.root,'registered_again');data=other.register(self.source,lambda p:metadata())
        self.assertEqual(data['origin'],'agent_created');self.assertEqual(data['agent_links'][0]['work'],'other_001')
        self.assertEqual(json.loads(state.read_text())['model']['entrypoint']['sha256'],digest(self.source/'Jelly.fbx'))

    def test_source_change_blocks_reuse(self):
        p=self.source/'Jelly.fbx';p.write_bytes(b'changed')
        try:
            with self.assertRaisesRegex(ValueError,'변경'):self.creature.checked()
        finally:p.write_bytes(b'confirmed FBX fixture')

    def test_finder_metadata_is_not_production_source(self):
        (self.source/'.DS_Store').write_bytes(b'finder')
        self.assertEqual(self.creature.checked()['files'],self.before)
        (self.source/'.DS_Store').write_bytes(b'changed finder')
        self.creature.checked()

    def test_symlink_and_escape_are_rejected(self):
        with self.assertRaises(ValueError):safe_file(self.source,'../outside')
        link=self.source/'link.png';link.symlink_to(self.source/'Textures/Outside_BaseColor.png')
        try:
            with self.assertRaises(ValueError):self.creature.checked()
        finally:link.unlink()

    def test_invalid_ai_code_and_nonfinite_settings_rejected(self):
        looks=default_proposals();looks[0]['code']='malicious code'
        with self.assertRaises(ValueError):validate_looks(looks)
        looks=default_proposals();looks[0]['scale']=float('nan')
        with self.assertRaises(ValueError):validate_looks(looks)
        looks=default_proposals();looks[0]['name']=looks[1]['name']
        with self.assertRaises(ValueError):validate_looks(looks)

    def test_three_slot_binding_and_explicit_channel(self):
        bindings=propose_bindings(self.creature.checked());self.assertEqual(len(bindings),3)
        self.assertIn('Outside',bindings[0]['base'])
        bindings[0]['opacity_channel']='A';self.creature.approve('bindings',bindings,'테스트')
        bindings[0]['opacity_channel']='guess'
        with self.assertRaises(ValueError):self.creature.approve('bindings',bindings,'테스트')

    def test_material_only_requires_explicit_choice_and_approval(self):
        with self.assertRaises((ValueError,TypeError)):export_confirmed(self.creature,'테스트')
        self.assertEqual(self.creature.checked()['exports'],[])

    def test_boneless_existing_animation_blocked_but_shader_supported(self):
        m=metadata();m['bones']=0;m['skins']=0
        with self.assertRaises(ValueError):validate_swim({'mode':'existing_animation','asset':'/Game/Swim.Swim'},m)
        shader={'mode':'shader','axis':'Z','anchor':'max','amplitude':.02,'frequency':.3,'cycles':1}
        self.assertEqual(validate_swim(shader,m),shader)

    def test_zip_is_independent_and_reusable_no_fbx_duplicate(self):
        self.ready();path=export_confirmed(self.creature,'테스트')
        self.assertEqual(export_confirmed(self.creature,'테스트'),path)
        item=self.creature.checked()['exports'][-1]
        self.assertEqual(checked_export(self.creature,item),path)
        with zipfile.ZipFile(path) as z:
            self.assertFalse(any(n.lower().endswith('.fbx') or '.DS_Store' in n for n in z.namelist()))
            dest=self.base/'unpacked';z.extractall(dest)
        config=ue_builder.checked_bundle(dest)
        self.assertEqual(len(config['bindings']),3);self.assertEqual(len(config['looks']),4)
        self.assertEqual(config['fbx_sha256'],digest(self.source/'Jelly.fbx'))

    def test_zip_and_map_tampering_blocked(self):
        self.ready();path=export_confirmed(self.creature,'테스트');item=self.creature.checked()['exports'][-1]
        original=path.read_bytes();path.write_bytes(original+b'extra')
        with self.assertRaises(ValueError):checked_export(self.creature,item)
        path.write_bytes(original)
        folder=self.creature.folder/item['folder'];png=next((folder/'Textures').glob('*.png'));png.write_bytes(b'tampered')
        with self.assertRaises(ValueError):checked_export(self.creature,item)

    def test_new_approved_look_invalidates_old_delivery(self):
        self.ready();export_confirmed(self.creature,'테스트');item=self.creature.checked()['exports'][-1]
        looks=default_proposals();looks[0]['color']='#123456';self.creature.approve('looks',looks,'테스트')
        with self.assertRaises(ValueError):checked_export(self.creature,item)
        self.assertEqual(len(self.creature.checked()['approvals']),4)

    def test_changed_binding_invalidates_old_delivery(self):
        self.ready();export_confirmed(self.creature,'테스트');item=self.creature.checked()['exports'][-1]
        bindings=self.creature.checked()['bindings'];bindings[0]['opacity_channel']='A'
        self.creature.approve('bindings',bindings,'테스트')
        with self.assertRaises(ValueError):checked_export(self.creature,item)

    def test_multi_mesh_is_not_silently_flattened(self):
        data=self.creature.checked();data['metadata']['meshes'].append(deepcopy(data['metadata']['meshes'][0]));save(self.creature.path,data)
        self.assertEqual(propose_bindings(self.creature.checked()),[])
        with self.assertRaises(ValueError):self.creature.approve('bindings',[],'테스트')

    def test_explicit_mesh_selection_invalidates_prior_slot_and_swim_settings(self):
        self.ready();data=self.creature.checked();data['metadata']['meshes'].append(deepcopy(data['metadata']['meshes'][0]));save(self.creature.path,data)
        self.creature.approve('mesh_index',1,'테스트')
        current=self.creature.checked();self.assertIsNone(current['bindings']);self.assertIsNone(current['swim'])
        self.assertEqual(len(propose_bindings(current)),3)
        self.assertEqual(current['looks'],default_proposals())

    def test_package_manifest_escape_is_rejected(self):
        self.ready();path=export_confirmed(self.creature,'테스트');folder=path.with_suffix('')
        save(folder/'manifest.json',{'files':{'../outside':'fakehash'}})
        with self.assertRaises(ValueError):ue_builder.checked_bundle(folder)

    def test_fake_ue_three_slots_four_looks_and_no_scene_replacement(self):
        self.ready();path=export_confirmed(self.creature,'테스트');folder=path.with_suffix('')
        ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):
            ue_builder.create(folder,ue)
            with self.assertRaises(ValueError):ue_builder.create(folder,ue)
        mats=[p for p in ue._test.objects if '/M_Slot_' in p]
        mis=[p for p in ue._test.objects if '/MI_' in p]
        self.assertEqual(len(mats),3);self.assertEqual(len(mis),24)
        reveal=[v for mi,k,v in ue._test.scalars if k=='Reveal']
        self.assertEqual(reveal.count(0),12);self.assertEqual(reveal.count(1),12)
        self.assertNotIn('MP_WORLD_POSITION_OFFSET',[p for n,p in ue._test.properties])
        self.assertTrue(any(type(n).__name__=='Custom' and 'float2 q' in n.props['code'] for n in ue._test.nodes))

    def test_shader_adds_runtime_time_and_wpo_per_slot(self):
        swim={'mode':'shader','axis':'Y','anchor':'min','amplitude':.02,'frequency':.3,'cycles':1}
        self.ready(swim);path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):ue_builder.create(path.with_suffix(''),ue)
        self.assertEqual([p for n,p in ue._test.properties].count('MP_WORLD_POSITION_OFFSET'),3)
        self.assertEqual(sum(type(n).__name__=='Time' for n in ue._test.nodes),3)

    def test_zero_duration_animation_stops_before_actor_change(self):
        self.ready({'mode':'existing_animation','asset':'/Game/Swim.Swim'})
        path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):
            ue_builder.create(path.with_suffix(''),ue)
            comp,mesh=selected_actor(ue,['Outside','Inside','Tentacles'])
            animation=ue.AnimSequence(skeleton='same skeleton');animation.get_play_length=lambda:0
            ue._test.objects['/Game/Swim.Swim']=animation
            with self.assertRaisesRegex(ValueError,'0초'):
                ue_builder.apply_to_selected(path.with_suffix(''),ue,'PearlSpots','/Game/Jelly.Jelly')
        self.assertFalse(comp.modified);self.assertNotIn('material_0',comp.props)

    def test_existing_animation_is_serialized_for_runtime(self):
        self.ready({'mode':'existing_animation','asset':'/Game/Swim.Swim'})
        path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):
            ue_builder.create(path.with_suffix(''),ue);comp,mesh=selected_actor(ue,['Outside','Inside','Tentacles'])
            animation=ue.AnimSequence(skeleton='same skeleton');animation.get_play_length=lambda:2
            ue._test.objects['/Game/Swim.Swim']=animation
            ue_builder.apply_to_selected(path.with_suffix(''),ue,'PearlSpots','/Game/Jelly.Jelly')
        self.assertEqual(comp.props['animation_mode'],1)
        self.assertIs(comp.props['animation_data'].props['anim_to_play'],animation)
        self.assertTrue(comp.props['animation_data'].props['saved_playing'])

    def test_shader_uses_real_ue_bounds_after_mesh_match(self):
        self.ready({'mode':'shader','axis':'Z','anchor':'max','amplitude':.02,'frequency':.3,'cycles':1})
        path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):
            ue_builder.create(path.with_suffix(''),ue);comp,mesh=selected_actor(ue,['Outside','Inside','Tentacles'])
            with self.assertRaises(ValueError):ue_builder.apply_to_selected(path.with_suffix(''),ue,'PearlSpots','/Game/Other.Other')
            self.assertFalse(comp.modified)
            ue_builder.apply_to_selected(path.with_suffix(''),ue,'PearlSpots','/Game/Jelly.Jelly')
        highs=[v for mi,k,v in ue._test.vectors if k=='BoundsHigh']
        self.assertEqual(highs,[(10,10,100,1)]*3)
        self.assertNotIn('animation_data',comp.props)

    def test_slot_mismatch_does_not_assign_materials(self):
        self.ready();path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):
            ue_builder.create(path.with_suffix(''),ue);comp,mesh=selected_actor(ue,['WrongSlot'])
            with self.assertRaisesRegex(ValueError,'슬롯'):ue_builder.apply_to_selected(path.with_suffix(''),ue,'PearlSpots','/Game/Jelly.Jelly')
        self.assertFalse(comp.modified)

    def test_old_movement_is_hash_checked_and_preserved_as_reference(self):
        work=self.root/'작업/old_001';move=work/'움직임/설명.md';move.parent.mkdir(parents=True);move.write_text('촉수가 늦게 따른다.')
        state={'model':{'entrypoint':{'sha256':digest(self.source/'Jelly.fbx')}},'selected':{'id':1},'prompt':{'id':2},'revision':3}
        source={k:state[k] for k in ('selected','prompt','revision')};save(work/'움직임/movement.json',{'source':source})
        state['movement']={'text':{'path':'움직임/설명.md','sha256':digest(move)},
                           'data':{'path':'움직임/movement.json','sha256':digest(work/'움직임/movement.json')}}
        save(work/'흐름/state.json',state)
        creature=ConfirmedCreature(self.root,'linked');creature.register(self.source,lambda p:metadata())
        self.assertEqual(linked_movement(creature)[0]['text'],'촉수가 늦게 따른다.')
        move.write_text('changed')
        with self.assertRaises(ValueError):linked_movement(creature)

    def test_alpha_uses_alpha_output_and_data_sampler(self):
        self.ready();data=self.creature.checked();b=data['bindings'];b[0]['opacity_channel']='A'
        self.creature.approve('bindings',b,'테스트');path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):ue_builder.create(path.with_suffix(''),ue)
        self.assertTrue(any(output=='A' for n,output,target,key in ue._test.connections))
        samples=[n for n in ue._test.nodes if type(n).__name__=='TextureSampleParameter2D' and n.props['parameter_name']=='opacity']
        self.assertTrue(all(n.props['sampler_type']==2 for n in samples))

    def test_same_png_roles_import_separate_sampler_semantics(self):
        self.ready();bindings=self.creature.checked()['bindings'];bindings[0]['opacity']=bindings[0]['base']
        self.creature.approve('bindings',bindings,'테스트');path=export_confirmed(self.creature,'테스트');ue=fake_ue()
        with patch.object(ue_builder.platform,'system',return_value='Windows'):ue_builder.create(path.with_suffix(''),ue)
        samples=[n for n in ue._test.nodes if type(n).__name__=='TextureSampleParameter2D']
        base=next(n for n in samples if n.props['parameter_name']=='base')
        opacity=next(n for n in samples if n.props['parameter_name']=='opacity')
        self.assertTrue(base.props['texture'].props['srgb']);self.assertFalse(opacity.props['texture'].props['srgb'])

    def test_registered_console_resume_and_cancel_need_no_login_or_key(self):
        from confirmed_console import confirmed_menu
        inputs=iter(['1','0','0']);logs=[];before=self.creature.path.read_bytes()
        app=SimpleNamespace(root=self.root,ask=lambda q:next(inputs),write=logs.append)
        confirmed_menu(app)
        self.assertEqual(self.creature.path.read_bytes(),before)
        self.assertTrue(any('다음: 맵 연결' in line for line in logs))

    def test_binding_fast_path_requires_explicit_opacity_channels(self):
        from confirmed_console import bindings_menu
        inputs=iter(['1','A','R','G','확인']);logs=[]
        app=SimpleNamespace(ask=lambda q:next(inputs),write=logs.append,actor_name='테스트')
        bindings_menu(app,self.creature)
        self.assertEqual([x['opacity_channel'] for x in self.creature.checked()['bindings']],['A','R','G'])

    def test_ai_is_subscription_text_only_no_automatic_adoption(self):
        calls=[]
        class Credentials:
            registered=True
            def secret_values(self):return []
        class Client:
            subscription=True;credentials=Credentials()
            def prepare(self,*args):pass
            def request(self,route,payload,identifier):
                calls.append(payload)
                answer={'reply':'네 가지 무늬 제안','draft_prompt':json.dumps(default_proposals()),'questions':[]}
                return {'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(answer)}]}]},'test-call'
        looks,reply=propose_looks(self.creature,Client(),'은은한 무늬 네 개')
        self.assertEqual(len(calls),1);self.assertNotIn('input_image',json.dumps(calls))
        self.assertEqual(len(looks),4);self.assertEqual(self.creature.checked()['looks'],[])
        self.assertFalse((self.root/'실행기록/openai_trial_v1.json').exists())

    def test_failed_ai_is_not_retried_and_code_never_executed(self):
        class Credentials:
            registered=True
            def secret_values(self):return []
        class Client:
            subscription=True;credentials=Credentials();calls=0
            def prepare(self,*args):pass
            def request(self,*args):self.calls+=1;raise RuntimeError('failure')
        client=Client()
        with self.assertRaises(ValueError):propose_looks(self.creature,client,'네 가지')
        self.assertEqual(client.calls,1)
        record=json.loads(next((self.creature.folder/'제안기록').glob('*.json')).read_text())
        self.assertEqual(record['status'],'failed')


if __name__=='__main__':unittest.main()
