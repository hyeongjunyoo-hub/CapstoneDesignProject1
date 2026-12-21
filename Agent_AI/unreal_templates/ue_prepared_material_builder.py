"""정리본 전용 UV 맵·외피/조직 머티리얼. 기존 씬을 변경하지 않는 UE 전달 작업자."""

import hashlib
import importlib.util
import json
from pathlib import Path
import re
from uuid import uuid4

FILES={'prepared_config.json','prepared_model.fbx','concept_reference.png','concept_color.png',
       'concept_roughness.png','concept_metallic.png','surface_normal_directx.png',
       'ue_material_builder.py','ue_concept_material_builder.py','ue_prepared_material_builder.py',
       '01_check_environment.py','02_create_material.py','03_import_model_and_assign.py','사용방법.md'}


def outer_builder():
    spec=importlib.util.spec_from_file_location('prepared_outer_builder',Path(__file__).with_name('ue_concept_material_builder.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate_config(config):
    if config.get('schema')!=1 or config.get('kind')!='prepared-outer-and-tissue-v1':
        raise ValueError('정리본 전용 머티리얼 묶음이 아닙니다.')
    outer_builder().validate_config(config['outer_config'])
    if config['outer_config']['id']!=config.get('id'):
        raise ValueError('내외부 묶음 식별값이 다릅니다.')
    profile=config.get('profile',{})
    if not isinstance(profile.get('outer_slot'),str) or not profile['outer_slot']:
        raise ValueError('외피/조직 슬롯 이름을 확인하세요.')
    if profile.get('tissue_slot') is not None and (not isinstance(profile['tissue_slot'],str) or not profile['tissue_slot']):
        raise ValueError('내부 조직 슬롯 이름을 확인하세요.')
    if profile['outer_slot']==profile['tissue_slot'] or not re.fullmatch(r'#[0-9a-fA-F]{6}',profile.get('tissue_color','')):
        raise ValueError('조직 구분과 색상을 확인하세요.')
    if set(outer_builder().texture_files(config['outer_config']))!={'color','roughness','metallic','normal'}:
        raise ValueError('정리본의 베이크 맵 4개가 필요합니다.')
    return config


def verify_bundle(folder):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'manifest.json').read_text())
    if set(manifest.get('files',{}))!=FILES:
        raise ValueError('묶음 파일 목록이 다릅니다.')
    for name,digest in manifest['files'].items():
        path=folder/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('묶음 파일이 변경됐습니다: '+name)
    return validate_config(json.loads((folder/'prepared_config.json').read_text()))


def environment_report(ue,config):
    report=outer_builder().environment_report(ue,config['outer_config'])
    missing=list(report['missing_api'])
    for name in ('StaticMesh','FbxImportUI','FbxFactory','FBXImportType','FBXNormalImportMethod'):
        if not hasattr(ue,name):missing.append(name)
    report.update(missing_api=missing,ready_for_creation_api=report['ready_for_creation_api'] and not missing)
    return report


def create_tissue_graph(ue,material,config):
    base=outer_builder().common()
    material.set_editor_property('blend_mode',ue.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property('shading_model',ue.MaterialShadingModel.MSM_DEFAULT_LIT)
    material.set_editor_property('translucency_lighting_mode',ue.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    material.set_editor_property('two_sided',True)
    graph=base.Graph(ue,material)
    color=graph.color('TissueColor',config['profile']['tissue_color'])
    reveal=graph.scalar('PreviewReveal',0.0)
    opacity=graph.node('MaterialExpressionScalarParameter',parameter_name='TissueOpacity',default_value=0.8,
                       slider_min=0.0,slider_max=1.0,group='CreatureTrial')
    glow=graph.node('MaterialExpressionScalarParameter',parameter_name='TissueEmission',default_value=0.0,
                    slider_min=0.0,slider_max=10.0,group='CreatureTrial')
    graph.property(color,'MP_BASE_COLOR')
    graph.property(graph.operation('Multiply',('A',opacity),('B',reveal)),'MP_OPACITY')
    graph.property(graph.operation('Multiply',('A',color),('B',graph.operation('Multiply',('A',glow),('B',reveal)))),'MP_EMISSIVE_COLOR')
    graph.property(graph.constant(0.45),'MP_ROUGHNESS')
    ue.MaterialEditingLibrary.layout_material_expressions(material)
    return len(graph.nodes)


def create_assets(ue,folder,config,report,*,texture_paths=None):
    validate_config(config)
    root=config['outer_config']['asset_root']
    names=['M_InternalTissue','MI_Tissue_Initial','MI_Tissue_LookDevOnly']
    if any(ue.EditorAssetLibrary.does_asset_exist(root+'/'+name) for name in names):
        raise ValueError('같은 조직 경로가 이미 있습니다. 덮어쓰지 않습니다.')
    outer_builder().create_assets(ue,folder,config['outer_config'],report,texture_paths=texture_paths)
    if not config['profile'].get('tissue_slot'):
        report['internal_light_geometry']='not_requested'
        return
    tools=ue.AssetToolsHelpers.get_asset_tools()
    material=tools.create_asset(names[0],root,ue.Material,ue.MaterialFactoryNew())
    if material is None:raise RuntimeError('조직 머티리얼 생성 실패')
    report['created_objects'].append(root+'/'+names[0])
    report['tissue_node_count']=create_tissue_graph(ue,material,config)
    errors=ue.MaterialEditingLibrary.recompile_material(material)
    if errors is None or isinstance(errors,(str,bytes)) or list(errors):
        raise RuntimeError('조직 머티리얼 컴파일 확인 실패. 자동 재시도하지 않습니다.')
    assets=[material]
    for name,reveal in zip(names[1:],(0.0,1.0)):
        instance=tools.create_asset(name,root,ue.MaterialInstanceConstant,ue.MaterialInstanceConstantFactoryNew())
        if instance is None:raise RuntimeError('조직 인스턴스 생성 실패')
        report['created_objects'].append(root+'/'+name)
        ue.MaterialEditingLibrary.set_material_instance_parent(instance,material)
        if not ue.MaterialEditingLibrary.set_material_instance_scalar_parameter_value(instance,'PreviewReveal',reveal):
            raise RuntimeError('조직 드러남 값 연결 실패')
        ue.MaterialEditingLibrary.update_material_instance(instance)
        assets.append(instance)
    for name,asset in zip(names,assets):
        if not ue.EditorAssetLibrary.save_loaded_asset(asset,False):raise RuntimeError('조직 에셋 저장 실패')
        report['saved_assets'].append(root+'/'+name)
    report.update(status='created_needs_human_review',internal_light_geometry='included_candidate_in_fbx',
                  glow_mask='not_inferred',scene_assignment='not_performed')


def assign_materials(mesh,config,materials):
    """인덱스를 추정하지 않는다. FBX 슬롯 이름 전체가 일치할 때만 연결한다."""
    slots=list(mesh.get_editor_property('static_materials'))
    expected={config['profile']['outer_slot']:'outer'}
    if config['profile'].get('tissue_slot'):expected[config['profile']['tissue_slot']]='tissue'
    resolved=[]
    for slot in slots:
        names={str(slot.get_editor_property(key)) for key in ('material_slot_name','imported_material_slot_name')}
        matches=names & set(expected)
        if len(matches)!=1:raise RuntimeError('FBX 슬롯 이름 불일치. 임의 인덱스로 연결하지 않습니다.')
        resolved.append(expected[matches.pop()])
    if len(resolved)!=len(expected) or set(resolved)!=set(expected.values()):
        raise RuntimeError('요청한 외피/조직 슬롯을 확인하지 못했습니다.')
    for index,role in enumerate(resolved):mesh.set_material(index,materials[role])
    return resolved


def import_model(ue,folder,config,report,*,model_path=None):
    outer=config['outer_config']
    if outer['mode']!='production':raise ValueError('모의 묶음으로 실제 FBX를 가져오지 않습니다.')
    root=outer['asset_root'];name='SM_Creature_LookDevOnly';path=root+'/'+name
    if ue.EditorAssetLibrary.does_asset_exist(path):raise ValueError('같은 모델이 이미 있습니다. 덮어쓰지 않습니다.')
    materials={role:ue.EditorAssetLibrary.load_asset(root+'/'+asset) for role,asset in
               (('outer','MI_Concept_LookDevOnly'),('tissue','MI_Tissue_LookDevOnly'))
               if role=='outer' or config['profile'].get('tissue_slot')}
    if not all(materials.values()):raise ValueError('02_create_material.py를 먼저 실행하세요.')
    options=ue.FbxImportUI()
    for key,value in {'import_mesh':True,'import_as_skeletal':False,'import_materials':False,
                       'import_textures':False,'import_animations':False,
                       'automated_import_should_detect_type':False,
                       'mesh_type_to_import':ue.FBXImportType.FBXIT_STATIC_MESH}.items():
        options.set_editor_property(key,value)
    data=options.get_editor_property('static_mesh_import_data')
    for key,value in {'combine_meshes':True,'generate_lightmap_u_vs':False,'auto_generate_collision':False,
                       'normal_import_method':ue.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS}.items():
        data.set_editor_property(key,value)
    task=ue.AssetImportTask()
    for key,value in {'filename':str(Path(folder)/'prepared_model.fbx' if model_path is None else model_path),'destination_path':root,
            'destination_name':name,'automated':True,'replace_existing':False,'replace_existing_settings':False,
            'save':False,'async_':False,'factory':ue.FbxFactory(),'options':options}.items():task.set_editor_property(key,value)
    ue.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    imported=list(task.get_editor_property('imported_object_paths'))
    report['imported_model_paths']=[str(p) for p in imported]
    if len(imported)!=1 or str(imported[0]).split('.')[0]!=path:
        raise RuntimeError('FBX 가져오기 결과 불일치. 자동 재시도/대체하지 않습니다.')
    mesh=ue.EditorAssetLibrary.load_asset(path)
    if not isinstance(mesh,ue.StaticMesh):raise RuntimeError('가져온 결과가 StaticMesh가 아닙니다.')
    report['slot_assignment']=assign_materials(mesh,config,materials)
    if not ue.EditorAssetLibrary.save_loaded_asset(mesh,False):raise RuntimeError('모델 저장 실패')
    report['saved_assets'].append(path)
    report.update(status='lookdev_model_imported_needs_review',scene_assignment='not_performed',
                  preview_reveal=1,production_instances_reveal=0)


def run(folder,action):
    folder=Path(folder).resolve()
    report={'kind':'prepared-outer-and-tissue-v1','action':action,'saved_assets':[],
            'status':'started','visual_review':'not_tested','automatic_retries':0}
    try:
        config=verify_bundle(folder)
        import unreal
        report.update(environment_report(unreal,config))
        if not report['ready_for_creation_api']:raise RuntimeError('대상 Windows UE/필수 API 확인 실패')
        if action=='inspect':report['status']='environment_checked_no_assets_created'
        elif action=='create':create_assets(unreal,folder,config,report)
        elif action=='import':import_model(unreal,folder,config,report)
        else:raise ValueError('실행 종류 오류')
    except Exception as error:
        report.update(status='failed_needs_human_review',error_type=type(error).__name__,message=str(error))
    target=folder/('result_'+action+'_'+uuid4().hex+'.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('Creature Agent: '+report['status']+' / '+str(target))
    return report
