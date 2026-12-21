"""Blender 정리본에 실제로 대응하는 맵·외피/조직 슬롯을 UE 전달 묶음으로 보존."""

import importlib.util
import hashlib
import json
from pathlib import Path
import shutil
from uuid import uuid4
import zipfile

from blender_prepare import checked_result
from concept_material import TEMPLATES, builder as outer_builder, inspect_color_png
from pipeline import fingerprint, human_record, timestamp
from work_layout import current_result, ensure_layout
from storage import snapshot_copy

_spec=importlib.util.spec_from_file_location('prepared_material_template',TEMPLATES/'ue_prepared_material_builder.py')
builder=importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


def has_prepared_material(flow):
    bundle=current_result(flow.folder)
    if not bundle:return False
    path=bundle/'result.json'
    if not path.is_file():return False
    result=json.loads(path.read_text())
    return ('delivery_readiness' in result or
            result.get('material_profile',{}).get('kind')=='prepared-outer-and-tissue-v1')


def prepared_sources(flow,state=None):
    state=flow.status() if state is None else state
    bundle=current_result(flow.folder)
    if not bundle or not all(state.get(k) for k in ('selected','model','report')):
        raise ValueError('이미지 선택·현재 정리본 등록·로컬 검수를 먼저 진행하세요.')
    model,_,manifest=checked_result(bundle)
    if manifest.get('context',{}).get('work')!=flow.folder.name:
        raise ValueError('다른 개체의 Blender 결과입니다.')
    if fingerprint(bundle/'result.json')!=manifest.get('result'):
        raise ValueError('Blender 처리 보고서가 변경됐습니다.')
    result=json.loads((bundle/'result.json').read_text())
    readiness=result.get('delivery_readiness',{})
    if readiness.get('status')=='needs_input':
        raise ValueError('재질·통합 ZIP 준비 보완 필요: '+' / '.join(readiness.get('reasons',[])))
    profile=result.get('material_profile',{})
    if profile.get('kind')!='prepared-outer-and-tissue-v1' or not profile.get('outer_slot'):
        raise ValueError('정리본 재질 연결 정보가 없습니다. 새 버전에서 FBX+텍스처를 선택해 Blender 리메시를 실행하세요.')
    registered=flow.checked(state['model']['entrypoint'])
    if fingerprint(model)!=fingerprint(registered):
        raise ValueError('현재 Blender 결과와 등록 모델이 다릅니다. 작업4→7에서 현재 결과를 등록하고 검수하세요.')
    observations=json.loads(flow.checked(state['report']).read_text())['observations']
    if observations.get('schema')!='local-fbx-inspection-v1' or len(observations.get('meshes',[]))!=(2 if profile.get('tissue_slot') else 1):
        raise ValueError('현재 외피/조직 FBX의 로컬 검수를 확인하세요.')
    if any(mesh.get('material_slots')!=1 for mesh in observations['meshes']):
        raise ValueError('첫 정리본 전달은 외피/조직 각각 슬롯1을 지원합니다.')
    outer=result['after']
    if len(outer)!=1 or not outer[0]['uv'] or outer[0]['uv'][0]['nonfinite_triangles']:
        raise ValueError('외피 UV0을 확인하세요.')
    selected=state['selected']
    image=selected.get('source_image',selected) if selected.get('purpose')=='meshy_input' else selected
    if image not in state.get('images',[]):raise ValueError('컨셉 원본 연결을 확인하세요.')
    inspect_color_png(flow.checked(image))
    maps={}
    for item in result['textures']:
        if item.get('role') in {'color','roughness','metallic','normal'} and item.get('file','').startswith('textures/baked/'):
            role=item['role'];path=bundle/item['file']
            info=inspect_color_png(path,allow_grayscale=role!='color')
            if role=='normal' and not item.get('normal_convention','').startswith('DirectX tangent / Green -Y'):
                raise ValueError('Normal 규약이 확인되지 않았습니다.')
            maps[role]={**info,'metadata':item}
    if set(maps)!={'color','roughness','metallic','normal'}:raise ValueError('정리본 전용 맵4개를 확인하세요.')
    source={'job':flow.folder.name,'revision':state['revision'],'selected':selected,'concept':image,
            'model':state['model']['entrypoint'],'structure_report':state['report'],
            'blender_result':flow.artifact(bundle/'result.json'),'blender_manifest_id':manifest['id'],
            'uv_channel':0,'uv_layout_quality':profile.get('uv_layout_quality','visual_front_angle_checked_not_full_uv_audit'),
            'concept_match':'needs_human_comparison','texture_inputs':{role:{k:v for k,v in info.items() if k!='path'} for role,info in maps.items()}}
    if state.get('movement'):
        # state가 이미 잠긴 export에서도 읽을 수 있도록 재진입 없이 연결값을 검증한다.
        movement = state['movement']
        data = json.loads(flow.checked(movement['data']).read_text(encoding='utf-8'))
        flow.checked(movement['text'])
        expected = {'selected':state['selected'],'prompt':state['prompt'],'revision':state['revision']}
        if data['source'] != expected:raise ValueError('현재 컨셉과 다른 움직임 특성입니다. 제안을 다시 확인하세요.')
        source['movement'] = movement
    return source,profile,maps


def _guide(config):
    p=config['profile'];outer=config['outer_config']
    tissue_line=(f"내부 조직 슬롯 `{p['tissue_slot']}` → M_InternalTissue / MI_Tissue_*." if p.get('tissue_slot')
                 else '내부 조직을 요청하지 않은 외피 단독 정리본입니다. 내부 조직 재질은 생성하지 않습니다.')
    initial_instances='MI_Concept_Initial / MI_Tissue_Initial' if p.get('tissue_slot') else 'MI_Concept_Initial'
    tissue_controls=('내부 조직 후보는 TissueColor / TissueOpacity / TissueEmission으로 별도 조절합니다. TissueEmission 기본0. 외피와 조직은 각각 PreviewReveal을 조절합니다.'
                     if p.get('tissue_slot') else '외피 단독 정리본은 MI_Concept_*의 PreviewReveal로 드러남을 조절합니다.')
    return f'''# candidate 정리본 + 전용 맵 + UE 머티리얼

작업: {outer['source']['job']} / 대상 Windows Unreal Engine 5.8.3

1. 이 폴더 전체를 Windows로 옮깁니다. 예전 FBX/예전 UV용 맵과 섞지 않습니다.
2. UE의 Python Editor Script Plugin·Editor Scripting Utilities를 켭니다.
3. Execute Python Script에서 01_check_environment.py → 02_create_material.py → 03_import_model_and_assign.py 순서로 한 번씩 실행합니다.
4. 새 경로 `{outer['asset_root']}`의 SM_Creature_LookDevOnly를 열어 확인합니다. 기존 씬에 배치하거나 덮어쓰지 않습니다.

03은 제작 확인용 전체 드러남(PreviewReveal=1) 인스턴스를 새 모델에 연결합니다. 전시 기본값용 {initial_instances}은 PreviewReveal=0입니다.
실제 손전등·부분 드러남·상태 전환 블루프린트는 이후 단계입니다. 실패하면 result_*.json을 확인하며 자동 재시도하지 않습니다.
실제 Windows UE 실행/컴파일/화면/성능은 이 Mac에서 검증하지 않았습니다. .uasset 생성 완료 파일이 아니라 에디터에서 생성할 코드와 데이터입니다.

| 파일 | 연결/데이터 |
|---|---|
| prepared_model.fbx | 기존 리메시 외피+내부 조직. 새 Meshy 원본 FBX와 UV가 다름 |
| concept_color.png | Base Color RGB, sRGB. 새 Meshy 색상을 정리본 UV로 재투사. 추가 조명/발광 베이크 없음. 원본에 이미 들어간 명암은 보존 |
| concept_roughness.png | Roughness R, 선형/Masks, 배율1 |
| concept_metallic.png | Metallic R, 선형/Masks |
| surface_normal_directx.png | 기존 정리본의 기하 Normal, 선형/Normalmap, DirectX tangent Green -Y. UE Green 반전 끔 |
| concept_reference.png | 비교용 컨셉. UV 텍스처로 연결하지 않음 |

외피 슬롯 `{p['outer_slot']}` → M_CreatureConcept / MI_Concept_*.
{tissue_line}
슬롯 순서가 바뀌어도 이름으로 연결하며 불일치 시 중단합니다. 내부 조직에는 외피 UV 색상 맵을 잘못 씌우지 않습니다.

외피 불투명도 {outer['scalars']['MembraneOpacity']}, 거칠기 배율1, 발광0이 조절 시작값입니다. {p.get('normal_note','NormalStrength=0은 기존 접힘 투사 얼룩 때문에 기본 비활성입니다. 0~1로 비교할 수 있습니다.')}
외부 원본 Normal의 Green 규약이 검증되지 않았으면 임의로 해석하지 않습니다. 이 묶음에는 Blender에서 베이크한 정리본 UV용 DirectX Normal을 사용합니다.
{tissue_controls}
Opacity/Coverage/Thickness/Glow 마스크는 생성·추정하지 않았습니다. 채널 패킹 없음. 실제 두께 데이터 없음.
반투명/투과/외피와 조직의 겹침·뒷면·미세한 UV 이음새·정적 크기·최종 품질은 팀 확인이 필요합니다.

공식 API 참고: [StaticMesh.set_material](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/StaticMesh), [FBX static mesh import](https://dev.epicgames.com/documentation/unreal-engine/API/Editor/UnrealEd/UFbxStaticMeshImportData), [Texture Green 채널](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/Texture?application_version=5.5).
'''


def export_prepared_bundle(flow,*,actor,evidence,expected_source=None,standalone=False):
    human=human_record(actor,evidence)
    with flow.edit() as state:
        source,profile,maps=prepared_sources(flow,state)
        if expected_source is not None and source!=expected_source:raise ValueError('확인 후 입력이 바뀌었습니다.')
        signature_payload={'source':source,'profile':profile,'mode':flow.mode,
            'templates':{p.name:fingerprint(p) for p in sorted(TEMPLATES.glob('ue_*builder.py'))},
            'exporter':fingerprint(Path(__file__)),'delivery':fingerprint(Path(__file__).with_name('delivery.py'))}
        signature=hashlib.sha256(json.dumps(signature_payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        if not standalone:
            current=current_result(flow.folder)
            index_path=current/'전달_목록.json';archive=current/(flow.folder.name+'_전달.zip')
            if index_path.is_file() and archive.is_file():
                index=json.loads(index_path.read_text())
                if index.get('export_signature')==signature:
                    from delivery import _verifier
                    from storage import verified_generated_archive
                    _verifier(current).verify_delivery(current)
                    current_manifest=json.loads((current/'manifest.json').read_text())
                    if not verified_generated_archive(archive,index,flow.folder.name,current_manifest):
                        raise ValueError('전달 ZIP이 변경됐습니다. 변경 파일을 보존한 뒤 다시 내보내세요.')
                    # 파일은 재생성하지 않고 사용자가 다시 요청한 행동만 기록한다.
                    flow.save(state,'combined_delivery_reused',{'human':human,'export_signature':signature})
                    return current/'언리얼',archive
        identifier=uuid4().hex
        values={**outer_builder.VALUES,'MembraneOpacity':0.24,'Roughness':1.0,'EmissionStrength':0.0,'SilhouetteGlow':0.0}
        outer={'schema':2,'kind':'meshy-map-material-v2','id':identifier,'at':timestamp(),'mode':flow.mode,
               'target':{'platform':'Windows','engine':'5.8.3'},'asset_root':'/Game/CreatureAgent/ConceptTrials/'+identifier,
               'human':human,'source':source,'scalars':values,'normal_convention':'DirectX tangent Green -Y',
               'normal_strength':profile['normal_strength'],
               'textures':{role:{'file':outer_builder.MAP_FILES[role]} for role in maps}}
        config={'schema':1,'kind':'prepared-outer-and-tissue-v1','id':identifier,'profile':profile,'outer_config':outer}
        builder.validate_config(config)
        if not standalone:
            folder=flow.folder/'Blender_정리/실행기록/재질_설정'/identifier
            folder.mkdir(parents=True,exist_ok=False)
            (folder/'prepared_config.json').write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n')
            (folder/'사용방법.md').write_text(_guide(config))
            manifest={'schema':1,'kind':'prepared-reference-v1','export_signature':signature,
                'files':{name:fingerprint(folder/name) for name in ('prepared_config.json','사용방법.md')}}
            (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
            details={'id':identifier,'kind':config['kind'],'human':human,'source':source,
                'manifest':flow.artifact(folder/'manifest.json'),'export_signature':signature,
                'archive_policy':'current_only','unreal_execution':'not_performed'}
            state.setdefault('material_exports',[]).append(details)
            flow.save(state,'prepared_material_references_exported',details)
        else:
            folder,legacy_archive=_export_standalone(flow,state,source,config,maps,identifier,human)
    from delivery import publish_combined_delivery
    current,archive=publish_combined_delivery(flow,folder)
    if not standalone:
        from storage import optimize_history
        optimize_history(flow.folder,compact_legacy=True)
    return (folder,legacy_archive) if standalone else (current/'언리얼',archive)


def _export_standalone(flow,state,source,config,maps,identifier,human):
        """이전 독립 UE 묶음 호환용. 새 Agent 경로에서는 호출하지 않는다."""
        parent=flow.folder/'머티리얼_내보내기';folder=parent/identifier
        folder.mkdir(parents=True,exist_ok=False)
        copies={flow.checked(source['model']):'prepared_model.fbx',flow.checked(source['concept']):'concept_reference.png'}
        copies.update({item['path']:outer_builder.MAP_FILES[role] for role,item in maps.items()})
        for src,name in copies.items():
            snapshot_copy(src,folder/name)
            if fingerprint(src)!=fingerprint(folder/name):raise ValueError('묶음 복사 중 파일 변경')
        for name in ('ue_material_builder.py','ue_concept_material_builder.py','ue_prepared_material_builder.py'):
            shutil.copy2(TEMPLATES/name,folder/name)
        (folder/'prepared_config.json').write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n')
        (folder/'사용방법.md').write_text(_guide(config))
        for name,action in (('01_check_environment.py','inspect'),('02_create_material.py','create'),('03_import_model_and_assign.py','import')):
            (folder/name).write_text('from pathlib import Path\nimport runpy, hashlib, json\nfolder=Path(__file__).resolve().parent\n'
                                    'manifest=json.loads((folder/"manifest.json").read_text())\n'
                                    'assert set(manifest["files"])=='+repr(builder.FILES)+'\n'
                                    'for name,digest in manifest["files"].items():\n'
                                    '    path=folder/name\n'
                                    '    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest: raise ValueError("묶음 변경: "+name)\n'
                                    'runpy.run_path(str(folder/"ue_prepared_material_builder.py"))["run"](folder,'+repr(action)+')\n')
        manifest={'schema':1,'files':{name:fingerprint(folder/name)['sha256'] for name in sorted(builder.FILES)}}
        (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
        builder.verify_bundle(folder)
        archive=parent/(identifier+'.zip')
        with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as stream:
            for name in sorted(builder.FILES|{'manifest.json'}):stream.write(folder/name,identifier+'/'+name)
        details={'id':identifier,'kind':config['kind'],'human':human,'source':source,'archive':flow.artifact(archive),
                 'manifest':flow.artifact(folder/'manifest.json'),'unreal_execution':'not_performed','concept_match':'needs_human_comparison'}
        state.setdefault('material_exports',[]).append(details)
        flow.save(state,'prepared_material_bundle_exported',details)
        # 호출 중 Workflow 잠금을 다시 잡지 않는다. 기존 형식만 반환한다.
        return folder,archive
