"""새 Meshy 맵을 이미 정리한 동일 개체로 전달. 재리메시/UV 재생성/조직 추가 없음."""

import hashlib
import json
from pathlib import Path
import shutil

import bpy
from bpy_extras import image_utils
from mathutils import Matrix

from blender_prepare import SCHEMA, validate_options, fingerprint
from geometry import bounds, mesh_stats, shape_difference
from surface import restrict_image_loading, connect_known_maps, preserve_images, bake_remesh
from preview import render_previews


def geometry_digest(objects):
    records=[]
    for obj in objects:
        records.append({'object':obj.name,'matrix':[list(r) for r in obj.matrix_world],
                        'vertices':[list(v.co) for v in obj.data.vertices],
                        'faces':[list(p.vertices) for p in obj.data.polygons],
                        'uv':[[list(d.uv) for d in layer.data] for layer in obj.data.uv_layers]})
    return hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest()


def process_transfer(request_path):
    from worker import child, emit, write, signature, roundtrip_check, report_text
    request_path=Path(request_path).resolve()
    request=json.loads(request_path.read_text())
    job=Path(request['job']).resolve()
    if request_path!=job/'request.json' or request['schema']!=SCHEMA or (job/'result.json').exists():
        raise ValueError('새 텍스처 전달 요청이 아닙니다.')
    options=validate_options(request['options'])
    if options['mode']!='texture_transfer' or request.get('target_bundle')!='target':
        raise ValueError('보존할 정리본 사본이 없습니다.')
    manifest=json.loads((job/'manifest.json').read_text())
    for item in manifest['source_files']:
        raw=child(job,item['relative'] if item['relative'].startswith('target/') else 'input/'+item['relative'])
        if fingerprint(raw)!={k:item[k] for k in ('sha256','bytes')}:
            raise ValueError('입력 사본이 변경됐습니다.')
    with (job/'worker_started.json').open('x') as marker:
        json.dump({'job':job.name,'version':bpy.app.version_string,'automatic_retries':0},marker)
    emit('open_existing_cleaned_model')
    bpy.ops.wm.open_mainfile(filepath=str(job/'target/model.blend'),load_ui=False,use_scripts=False)
    bpy.context.preferences.filepaths.save_version=0
    shells=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith('Outer_')]
    tissue=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.name=='Interior_Tissue_Candidate']
    if len(shells)!=1 or len(shells[0].data.materials)!=1 or not shells[0].data.uv_layers:
        raise ValueError('첫 전달은 UV0/슬롯1인 정리 외피1개를 지원합니다.')
    before_digest=geometry_digest(shells+tissue)
    shutil.copytree(job/'target/textures',job/'textures',dirs_exist_ok=True)
    for image in bpy.data.images:
        if not image.filepath or image.name in {'Render Result','Viewer Node'}:
            continue
        resolved=Path(bpy.path.abspath(image.filepath)).resolve()
        if not resolved.is_relative_to(job/'target'):
            raise ValueError('정리본 이미지가 사본 폴더 밖을 가리킵니다.')
        image.filepath='//'+resolved.relative_to(job/'target').as_posix()
    bpy.ops.wm.save_as_mainfile(filepath=str(job/'model.blend'),relative_remap=False)
    existing=set(bpy.context.scene.objects)
    allowed=[child(job,p) for p in request['allowed_images']]
    previous,unresolved=restrict_image_loading(allowed)
    try:
        bpy.ops.import_scene.fbx(filepath=str(child(job,request['input'])),use_image_search=False,
                                 use_anim=False,use_custom_props=False)
    finally:
        image_utils.load_image=previous
    sources=[o for o in bpy.context.scene.objects if o not in existing and o.type=='MESH']
    if len(sources)!=1 or len(sources[0].data.materials)!=1 or not sources[0].data.uv_layers:
        raise ValueError('첫 텍스처 원본은 UV0/슬롯1인 정적 외피1개를 지원합니다.')
    source=sources[0]
    source.name='SOURCE_Textured_Meshy'
    connections=connect_known_maps(sources,allowed)
    # 새 Normal의 Green 방향은 미확인이다. 재질 연결을 해제하고 원본 사본만 전달한다.
    for mat in source.data.materials:
        shader=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
        for link in list(shader.inputs['Normal'].links):
            mat.node_tree.links.remove(link)
    bpy.context.view_layer.update()
    original_stats=mesh_stats(source)
    sl,sh=bounds(sources); tl,th=bounds(shells)
    scale=max(th-tl)/max(sh-sl)
    transform=Matrix.Translation((tl+th)*.5)@Matrix.Scale(scale,4)@Matrix.Translation(-(sl+sh)*.5)
    source.matrix_world=transform@source.matrix_world
    bpy.context.view_layer.update()
    difference=shape_difference(sources,shells)
    textures=preserve_images(job,allowed)
    # 이전 Normal 투사의 접힌 막 아티팩트를 재현하지 않도록 기본 강도0, 파일과 연결은 보존.
    for mat in shells[0].data.materials:
        for node in mat.node_tree.nodes:
            if node.type=='NORMAL_MAP':
                node.inputs['Strength'].default_value=0.0
    emit('transfer_color_roughness_metallic')
    transfer=bake_remesh(source,shells[0],job,0,preserve_uv=True,roles=['color','roughness','metallic'])
    if transfer['status']!='baked_candidate':
        raise ValueError('원본 색상 텍스처를 전달하지 못했습니다.')
    textures.extend(transfer['maps'])
    normal=job/'textures/baked/surface_00_texture_normal_directx.png'
    if normal.exists():
        textures.append({'role':'normal','file':normal.relative_to(job).as_posix(),
                         'color_space':'linear / Non-Color','normal_convention':'DirectX tangent / Green -Y',
                         'source':'기존 리메시 정리본의 기하 Normal 보존','default_strength':0,
                         'note':'접힌 하단의 기존 투사 아티팩트 때문에 기본 비활성. 새 Meshy Normal은 방향 미확인으로 참고 사본만 보관'})
    after_digest=geometry_digest(shells+tissue)
    if after_digest!=before_digest:
        raise ValueError('텍스처 전달 중 정리본 형상/UV가 변경됐습니다.')
    source.hide_render=True
    source.hide_set(True)
    old_result=request['target_result']
    result={'schema':SCHEMA,'job_id':job.name,'status':'needs_review','blender_version':bpy.app.version_string,
            'code_files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')},
            'options':options,'before':[original_stats],'after':[mesh_stats(o) for o in shells],
            'interior_meshes':[mesh_stats(o) for o in tissue],
            'interior':{**old_result['interior'],'preserved_from':request['target_manifest_id']},
            'operations':[{'texture_transfer':transfer,'alignment':{'uniform_scale':scale,'matrix':[list(r) for r in transform],
                 'basis':'텍스처 원본 사본만 기존 정리 외피 bbox 중심/최대 길이에 맞춰 균일 조절. 원본 파일/정리 메시 불변'},
                 'preserved_geometry_uv':{'before':before_digest,'after':after_digest,'exact_match':True},
                 'remesh':'not_repeated','new_meshy_normal':'reference_only_convention_unverified'}],
            'map_connections':connections,'unresolved_image_references':unresolved,
            'textures':textures,'previews':[],'errors':[],'shape_difference':difference,
            'material_profile':{'kind':'prepared-outer-and-tissue-v1','outer':shells[0].name,
                  'outer_slot':shells[0].data.materials[0].name,
                  'tissue':tissue[0].name if tissue else None,
                  'tissue_slot':tissue[0].data.materials[0].name if tissue else None,
                  'tissue_color':old_result['options'].get('tissue_color','#d3b395'),'normal_strength':0.0},
            'unverified':['컨셉과 뒷면/미세 무늬의 일치는 사람 비교 필요',
                '근접 표면으로 재투사한 맵: 접힌 막의 투사 오염·늘어짐·밉맵 품질은 사람 확인 필요',
                '새 Meshy Normal 규약 미확인, 원본 보관만 함. 기존 DirectX Normal은 접힘 아티팩트로 기본 강도0',
                '색상 원본에 포함된 명암/밝은 무늬를 조명/발광/Thickness/Opacity 마스크로 해석하지 않음',
                '실제 크기, 내부 조직 디자인/자가 교차/유영/리깅/Windows UE 표현·성능 미검증']}
    emit('save_export')
    bpy.ops.object.select_all(action='DESELECT')
    for obj in shells+tissue:
        obj.hide_set(False); obj.select_set(True)
    bpy.context.view_layer.objects.active=shells[0]
    expected=signature(shells+tissue)
    bpy.ops.wm.save_as_mainfile(filepath=str(job/'model.blend'))
    bpy.ops.export_scene.fbx(filepath=str(job/'model.fbx'),use_selection=True,object_types={'MESH'},
        bake_anim=False,add_leaf_bones=False,path_mode='RELATIVE',embed_textures=False,
        axis_forward='-Y',axis_up='Z',apply_unit_scale=True,use_mesh_modifiers=True)
    emit('texture_previews')
    if options['render']:
        result['previews']=render_previews(sources,shells,tissue,job,options['resolution'],result['interior'].get('axes'))
    emit('fbx_reimport')
    result['roundtrip']=roundtrip_check(job,expected)
    if not all(result['roundtrip']['checks'].values()):
        result['errors'].append('FBX 재임포트 차이 관측: 사람 확인 필요')
    (job/'report.md').write_text(report_text(result),encoding='utf-8')
    result['outputs']=[p.relative_to(job).as_posix() for p in sorted(job.rglob('*')) if p.is_file() and
        (p.name in {'model.blend','model.fbx','report.md'} and p.parent==job or p.relative_to(job).parts[0] in {'textures','previews'})]
    write(job/'result.json',result)
    emit('finished_needs_human_review')
