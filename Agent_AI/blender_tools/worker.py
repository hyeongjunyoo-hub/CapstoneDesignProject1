"""Blender 고정 작업자. 임의 코드/외부 서비스 없이 선택 파일의 사본만 처리한다."""

import json
import hashlib
from pathlib import Path
import sys
import traceback

import bpy
from mathutils import Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from blender_prepare import SCHEMA, validate_options, checked_result, execution_code_files
from material_profile import connect_material_stage
from geometry import activate, bounds, mesh_stats, clean_mesh, remesh_object, shape_difference
from surface import restrict_image_loading, connect_known_maps, preserve_images, bake_remesh, prepare_existing_surface
from interior import make_interior
from preview import render_previews
from bpy_extras import image_utils


def emit(phase):
    print('CAPSTONE_PHASE '+phase,flush=True)


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def child(job,name):
    path=(job/name).resolve()
    if not path.is_relative_to(job):
        raise ValueError('작업 폴더 밖의 경로입니다.')
    return path


def signature(objects):
    low,high=bounds(objects)
    stats=[mesh_stats(o) for o in objects]
    return {'triangles':sum(s['triangles'] for s in stats), 'objects':len(objects),
            'world_bounds':[list(low),list(high)],
            'uv_layers':sorted(len(o.data.uv_layers) for o in objects),
            'materials':sorted(m.name for o in objects for m in o.data.materials if m),
            'normals':all(len(o.data.corner_normals)==len(o.data.loops) for o in objects)}


def roundtrip_check(job,expected):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    paths=[p for p in (job/'textures').rglob('*') if p.is_file() and p.suffix.lower() in {'.png','.jpg','.jpeg','.tga','.tif','.tiff','.exr','.bmp'}]
    previous,unresolved=restrict_image_loading(paths)
    try:
        bpy.ops.import_scene.fbx(filepath=str(job/'model.fbx'),use_image_search=False,use_anim=False,use_custom_props=False)
    finally:
        image_utils.load_image=previous
    objects=[o for o in bpy.context.scene.objects if o.type=='MESH']
    actual=signature(objects)
    size=max(Vector(expected['world_bounds'][1])-Vector(expected['world_bounds'][0]))
    tolerance=max(1e-7,size*1e-5)
    checks={'triangle_count':actual['triangles']==expected['triangles'],
            'object_count':actual['objects']==expected['objects'],
            'world_bounds':all(abs(a-b)<=tolerance for old,new in zip(expected['world_bounds'],actual['world_bounds'])
                               for a,b in zip(old,new)),
            'uv_layer_counts':actual['uv_layers']==expected['uv_layers'],
            'material_slot_names':actual['materials']==expected['materials'],
            'normal_attributes_present':actual['normals'],
            'texture_references_resolved':not unresolved}
    return {'checks':checks,'expected':expected,'actual':actual,'bounds_numeric_tolerance':tolerance,
            'unresolved_image_references':unresolved,
            'limits':'UV 좌표/노멀 벡터의 완전 일치·실제 엔진 표현은 별도 사람 확인 필요'}


def report_text(result):
    lines=['# Blender 모델 준비 결과','','**최종 판단: 사람 확인 필요**',
           '리메시·내부 조직은 후보이며, 컨셉 일치·리깅·유영·Unreal 검증 완료가 아닙니다.','',
           f"Blender: {result['blender_version']}",f"작업: {result['options']['mode']}; 자동 재시도 0회",'']
    for title,key in [('원본','before'),('처리한 외피','after'),('내부 조직','interior_meshes')]:
        lines.extend([f'## {title}','','| 오브젝트 | 정점 | 삼각형 | UV | 슬롯 | 경계 | 비다양체 |',
                      '|---|---:|---:|---:|---:|---:|---:|'])
        for item in result[key]:
            lines.append(f"| {item['name']} | {item['vertices']} | {item['triangles']} | {len(item['uv'])} | "
                         f"{len(item['materials'])} | {item['boundary_edges']} | {item['nonmanifold_edges']} |")
        lines.append('')
    lines.extend(['## 실제 수행 내역','', '```json',json.dumps(result['operations'],ensure_ascii=False,indent=2),'```','',
                  '## 텍스처 용도·규약','', '```json',json.dumps(result['textures'],ensure_ascii=False,indent=2),'```','',
                  '## 내부 조직 후보','', '```json',json.dumps(result['interior'],ensure_ascii=False,indent=2),'```','',
                  '## 형태 변화: 양방향 표면 샘플 거리','', '```json',json.dumps(result['shape_difference'],ensure_ascii=False,indent=2),'```','',
                  '## FBX 재임포트 확인','', '```json',json.dumps(result['roundtrip'],ensure_ascii=False,indent=2),'```','',
                  '## 미검사·주의',''])
    lines.extend('- '+item for item in result['unverified'])
    if result['errors']:
        lines.extend(['','## 수행하지 못한 작업',''])
        lines.extend('- '+item for item in result['errors'])
    lines.extend(['','## 확인 이미지',''])
    lines.extend(f'- [{Path(p).name}]({p})' for p in result['previews'])
    lines.extend(['','## 보관·단위·편집','',
                  '- SOURCE 원본 메시와 처리 사본을 .blend에 함께 보관했습니다. 원본은 숨김 상태입니다.',
                  '- 내부 곡선 편집 원본이 있으면 숨김 상태로 보관하고 FBX에는 변환한 메시만 넣었습니다.',
                  '- 기존 FBX 임포트 크기/피벗/축 변환을 기준으로 유지했습니다. 실물 목표 크기는 사용자가 확인해야 합니다.',
                  '- FBX 내보내기: -Y Forward / Z Up, 단위 적용, 선택 메시만, 애니메이션/뼈대 생성 없음.',
                  '- Modifier는 저장된 오브젝트 목록 참조. 자동 Solidify·Voxel·구멍 메우기는 실행하지 않았습니다.',
                  '- 색상 PNG는 sRGB, 수치/Normal은 선형입니다. 합본 채널·Opacity·Thickness·Glow는 추정하지 않았습니다.',
                  '- 반투명 이미지는 발광 0의 간단한 Alpha 혼합 시험입니다. 물리적 투과율/두께를 검증한 것이 아닙니다.',
                  '- 기존 UV의 의도된 겹침 여부·미세 늘어짐·밉 여백·자가 교차는 사람 확인 필요입니다.',''])
    return '\n'.join(lines)


def process(request_path):
    request_path=Path(request_path).resolve()
    request=json.loads(request_path.read_text())
    job=Path(request['job']).resolve()
    if request_path != job/'request.json' or request.get('schema')!=SCHEMA:
        raise ValueError('Blender 요청 식별값을 확인하세요.')
    if request.get('options',{}).get('mode')=='texture_transfer':
        from texture_transfer import process_transfer
        return process_transfer(request_path)
    if (job/'result.json').exists():
        raise ValueError('이미 수행한 요청입니다. 자동 재실행하지 않습니다.')
    options=validate_options(request['options'])
    model=child(job,request['input'])
    if not model.is_file() or model.suffix.lower()!='.fbx':
        raise ValueError('선택한 FBX 사본이 없습니다.')
    allowed=[child(job,p) for p in request['allowed_images']]
    if any(not p.is_file() for p in allowed):
        raise ValueError('텍스처 사본이 없습니다.')
    with (job/'worker_started.json').open('x',encoding='utf-8') as marker:
        json.dump({'job':job.name,'version':bpy.app.version_string,'automatic_retries':0},marker)
    result={'schema':SCHEMA,'job_id':job.name,'status':'running','blender_version':bpy.app.version_string,
            'code_files':{name:value['sha256'] for name,value in execution_code_files().items()},
            'options':options,'before':[],'after':[],'interior_meshes':[],'operations':[],
            'textures':[],'previews':[],'errors':[], 'unverified':[
                '컨셉 이미지와 형태·무늬·색상의 일치, 얇은 막/촉수 손실 여부',
                'UV 겹침·늘어짐·밉 여백, 접힌 막의 베이크 투사 오염',
                '자가 교차·법선의 절대 안팎·물리적 두께·스킨/유영 품질',
                '내부 조직은 조절용 후보이며 숨은 장기의 복원/배치 확정이 아님',
                'Windows Unreal 임포트·최종 머티리얼·손전등 반응·성능']}
    emit('import')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version=0
    previous,unresolved=restrict_image_loading(allowed)
    try:
        bpy.ops.import_scene.fbx(filepath=str(model),use_image_search=False,use_anim=False,use_custom_props=False)
    finally:
        image_utils.load_image=previous
    sources=[o for o in bpy.context.scene.objects if o.type=='MESH']
    if not sources or any(o.type=='ARMATURE' for o in bpy.context.scene.objects):
        raise ValueError('첫 경로는 정적 표면 FBX만 지원합니다. 뼈대 모델은 자동 변경하지 않습니다.')
    if any(o.data.shape_keys or o.animation_data for o in sources):
        raise ValueError('Shape Key/애니메이션이 있는 모델은 자동 리메시하지 않습니다.')
    if sum(len(o.data.vertices) for o in sources)>2000000:
        raise ValueError('정점 200만 처리 제한을 넘었습니다. 품질 탈락이 아닙니다.')
    connections=connect_known_maps(sources,allowed)
    result['map_connections']=connections
    result['unresolved_image_references']=unresolved
    result['before']=[mesh_stats(o) for o in sources]
    result['textures']=preserve_images(job,allowed)
    shells=[]
    for i,source in enumerate(sources):
        duplicate=source.copy()
        duplicate.data=source.data.copy()
        duplicate.name=f'Outer_{i:02d}'
        bpy.context.scene.collection.objects.link(duplicate)
        duplicate.hide_set(False)
        duplicate.hide_render=False
        shells.append(duplicate)
        source.name='SOURCE_'+source.name
        source.hide_render=True
        source.hide_set(True)
    # // 텍스처 경로의 기준을 새 작업 폴더로 고정한다.
    bpy.ops.wm.save_as_mainfile(filepath=str(job/'model.blend'))
    emit('geometry')
    total_area=sum(sum(p.area for p in o.data.polygons) for o in shells)
    for i,(source,obj) in enumerate(zip(sources,shells)):
        operation={'object':obj.name}
        if options['mode'] not in {'inspect','preserve'}:
            operation['clean']=clean_mesh(obj)
        if options['mode']=='remesh':
            backup=obj.data.copy()
            target=max(100,round(options['target_faces']*sum(p.area for p in obj.data.polygons)/max(1e-30,total_area)))
            try:
                operation['remesh']=remesh_object(obj,source,target)
            except (ValueError,RuntimeError) as error:
                obj.data=backup
                operation['remesh']={'status':'failed','reason':str(error), 'automatic_retry':False}
                result['errors'].append(f'{obj.name}: 리메시 실패. 정리 사본을 보존했으며 자동 Voxel 대체하지 않음.')
            else:
                emit('texture_bake')
                try:
                    transfer=bake_remesh(source,obj,job,i)
                    operation['texture_transfer']=transfer
                    result['textures'].extend(transfer['maps'])
                    if transfer['status']!='baked_candidate':
                        result['unverified'].append(f'{obj.name}: 원본 UV/텍스처가 없어 컨셉 색·무늬 전달 미완료')
                except (ValueError,RuntimeError) as error:
                    operation['texture_transfer']={'status':'failed','reason':str(error)}
                    result['errors'].append(f'{obj.name}: 텍스처 베이크 실패. 원본 텍스처와 모델은 보존.')
        if options['mode']=='preserve':
            try:
                transfer=prepare_existing_surface(source,obj,job,i,allowed)
                operation['texture_transfer']=transfer
                operation['geometry']='기존 정점/면/UV 유지. 리메시·병합·구멍 메우기 없음'
                result['textures'].extend(transfer['maps'])
            except (ValueError,RuntimeError) as error:
                operation['texture_transfer']={'status':'failed','reason':str(error)}
                result['errors'].append(f'{obj.name}: 기존 면 유지·재질 전달 실패. 원본과 실패 결과는 보존.')
        result['operations'].append(operation)
    result['after']=[mesh_stats(o) for o in shells]
    result['shape_difference']=shape_difference(sources,shells)
    tissue=[]
    if options['interior']:
        emit('interior')
        tissue,result['interior']=make_interior(shells,options)
        if not tissue:
            result['errors'].append('내부 조직 후보를 배치하지 못했습니다. 보고서의 원인을 확인하세요.')
    else:
        result['interior']={'status':'not_requested'}
    result['interior_meshes']=[mesh_stats(o) for o in tissue]
    emit('save_export')
    for obj in sources:
        obj.hide_render=True
        obj.hide_set(True)
    bpy.ops.object.select_all(action='DESELECT')
    for obj in shells+tissue:
        obj.hide_set(False)
        obj.select_set(True)
    bpy.context.view_layer.objects.active=shells[0]
    expected=signature(shells+tissue)
    bpy.ops.wm.save_as_mainfile(filepath=str(job/'model.blend'))
    bpy.ops.export_scene.fbx(filepath=str(job/'model.fbx'),use_selection=True,object_types={'MESH'},
              bake_anim=False,add_leaf_bones=False,path_mode='RELATIVE',embed_textures=False,
              axis_forward='-Y',axis_up='Z',apply_unit_scale=True,use_mesh_modifiers=True)
    if options['render']:
        emit('previews')
        try:
            result['previews']=render_previews(sources,shells,tissue,job,options['resolution'],
                                               result['interior'].get('axes'))
        except (ValueError,RuntimeError) as error:
            result['errors'].append('비교 이미지 렌더 실패: '+str(error))
    emit('fbx_reimport')
    result['roundtrip']=roundtrip_check(job,expected)
    if not all(result['roundtrip']['checks'].values()):
        result['errors'].append('FBX 재임포트에서 차이 관측. 상세 항목 확인 필요.')
    connect_material_stage(result)
    result['status']='needs_review'
    (job/'report.md').write_text(report_text(result),encoding='utf-8')
    result['outputs']=[p.relative_to(job).as_posix() for p in sorted(job.rglob('*')) if p.is_file()
                       and p.name!='.DS_Store'
                       and (p.name in {'model.blend','model.fbx','report.md'} or
                            p.relative_to(job).parts[0] in {'textures','previews'})]
    write(job/'result.json',result)
    emit('finished_needs_human_review')


def fixture(folder):
    folder=Path(folder).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=1)
    obj=bpy.context.object
    obj.name='Synthetic_Texture_Sphere'
    image=bpy.data.images.new('fixture_texture',width=64,height=64)
    values=[]
    for y in range(64):
        for x in range(64):
            checker=(x//8+y//8)%2
            values.extend((0.15+0.65*checker,y/64,0.2,1))
    image.pixels=values
    image.filepath_raw=str(folder/'fixture_texture.png')
    image.file_format='PNG'
    image.save()
    mat=bpy.data.materials.new('M_Synthetic_Checker')
    mat.use_nodes=True
    tex=mat.node_tree.nodes.new('ShaderNodeTexImage')
    tex.image=image
    shader=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color'])
    obj.data.materials.append(mat)
    bpy.ops.export_scene.fbx(filepath=str(folder/'fixture.fbx'),use_selection=True,object_types={'MESH'},bake_anim=False,path_mode='RELATIVE')
    print('CAPSTONE_FIXTURE '+str(folder),flush=True)


def main():
    arguments=sys.argv[sys.argv.index('--')+1:]
    if arguments==['--check']:
        print('CAPSTONE_BLENDER_RESULT '+json.dumps({'schema':'capstone-blender-check-v1',
              'version':bpy.app.version_string,'version_tuple':list(bpy.app.version),
              'background':bpy.app.background,'fbx_import':hasattr(bpy.ops.import_scene,'fbx'),
              'fbx_export':hasattr(bpy.ops.export_scene,'fbx')}),flush=True)
    elif len(arguments)==2 and arguments[0]=='--request':
        process(arguments[1])
    elif len(arguments)==2 and arguments[0]=='--fixture':
        fixture(arguments[1])
    elif len(arguments)==2 and arguments[0]=='--self-check':
        from self_checks import run
        run(arguments[1])
    elif len(arguments)==2 and arguments[0]=='--validate-bundle':
        folder=Path(arguments[1]).resolve()
        checked_result(folder)
        bpy.ops.wm.open_mainfile(filepath=str(folder/'model.blend'),load_ui=False,use_scripts=False)
        images=[]
        for image in bpy.data.images:
            if not image.filepath or image.name in {'Render Result','Viewer Node'}:
                continue
            resolved=Path(bpy.path.abspath(image.filepath)).resolve()
            images.append({'name':image.name,'inside_bundle':resolved.is_relative_to(folder),
                           'exists':resolved.is_file(),'packed':bool(image.packed_file)})
        assert all(item['inside_bundle'] and (item['exists'] or item['packed']) for item in images),images
        print('CAPSTONE_BUNDLE_CHECK '+json.dumps({'folder':str(folder),'images':images,
              'mesh_objects':len([o for o in bpy.context.scene.objects if o.type=='MESH']),
              'read_only':True},ensure_ascii=False),flush=True)
    else:
        raise ValueError('지원하지 않는 Blender 작업입니다.')


if __name__=='__main__':
    main()
