"""검토한 리깅 후보의 자립 전달 묶음. 원본/기존 재질 ZIP은 교체하지 않는다."""
import json
import hashlib
from pathlib import Path
from uuid import uuid4
import zipfile

from confirmed_assets import digest, inventory, save, safe_file, validate_bindings, validate_looks, chosen_mesh
from rigging import checked, technical_ready
from storage import snapshot_copy
from region_materials import checked_regions
from rig_material_preview import preview_files, start_page
from pipeline import timestamp
from anatomical_delivery import delivery_art, team_guide
import exhibit_package

TEMPLATE=Path(__file__).resolve().parents[1]/'unreal_templates/rigged_swim_builder.py'
MATERIAL_TEMPLATE=TEMPLATE.with_name('confirmed_builder.py')


def delivery_fingerprint(data,job,regions,previews,art=None):
    exhibit = exhibit_package.preset(data['id']) if art and art[1].get('dynamic_motion') else None
    return hashlib.sha256(json.dumps({'exhibit_motion':exhibit_package.signature(exhibit) if exhibit else None,'request':digest(job/'request.json'),
        'execution':digest(job/'execution.json'),'review':digest(job/'review.json'),
        'bindings':data['bindings'],'looks':data['looks'],'surface_regions':regions,'part_masks':data.get('part_masks'),'styles':data.get('regional_styles'),
        'art_code':digest(Path(__file__).with_name('abyss_art.py')),'placement_code':digest(Path(__file__).with_name('creature_design.py')),'animation_gallery':digest(Path(__file__).with_name('swim_gallery.py')),
        'template':digest(TEMPLATE),'material_template':digest(MATERIAL_TEMPLATE),
        'exporter':digest(Path(__file__)),
        'anatomy':art[1] if art else None,
        'anatomy_exporter':digest(Path(__file__).with_name('anatomical_delivery.py')) if art else None,
        'preview_helper':digest(Path(__file__).with_name('rig_material_preview.py')),
        'preview_files':{name:digest(path) for name,path in previews.items()}},sort_keys=True).encode()).hexdigest()


def export_rig(creature, job, actor):
    job=Path(job).resolve();data=creature.checked();req,result=checked(job)
    if req['creature']!=data['id'] or req['source_files']!=data['files']:
        raise ValueError('현재 확정 생물과 다른 리깅 후보입니다.')
    if not technical_ready(result):raise ValueError('기술 검사 보완이 남아 있습니다.')
    review=json.loads(safe_file(job,'review.json').read_text())
    if not review.get('actor') or review.get('execution_sha256')!=digest(job/'execution.json'):
        raise ValueError('현재 후보를 직접 확인·채택하세요.')
    validate_bindings(data,data['bindings'])
    if data['looks']:validate_looks(data['looks'])
    regions=checked_regions(creature)
    if not actor.strip():raise ValueError('전달 확인자가 필요합니다.')
    for name in ['rigged.fbx']:
        safe_file(job/'result',name)
    art,previews=delivery_art(creature,data,job)
    from paint_regions import paths
    from creature_design import layouts_for
    part_files=paths(creature,data)
    if part_files and not art:
        from confirmed_preview import current_preview
        if not current_preview(creature,job):raise ValueError('현재 부위와 무늬로 비교 이미지를 먼저 만드세요.')
    fingerprint=delivery_fingerprint(data,job,regions,previews,art)
    folder=creature.folder/'전달'/('rig_'+fingerprint[:32])
    index_path=creature.folder/'리깅_전달기록.json'
    records=json.loads(index_path.read_text()) if index_path.exists() else {}
    if fingerprint in records:
        from confirmed_storage import verified_zip,optimize
        path=verified_zip(creature,records[fingerprint]);optimize(creature,path)
        return path
    extra_gallery=''
    motion={}
    dynamic = art[1].get('dynamic_motion') if art else None
    exhibit = exhibit_package.preset(data['id']) if dynamic else None
    if part_files and not dynamic:
        from swim_gallery import animation
        for name,indices,seconds,label in [('pose',range(24),req['settings']['period'],'제자리 유영'),('travel',range(0,72,2),req['settings']['path_seconds'],'공간 이동')]:
            target='Motion/'+name+'.png'
            motion[target]=animation(job/'result',name,indices,seconds)
            extra_gallery+=f'<figure><img width="320" src="{target}"><figcaption>{label} · 동작 확인용</figcaption></figure>'
    if folder.exists():raise ValueError('이전 전달 준비가 완료되지 않았습니다. 자동 덮어쓰기하지 않습니다.')
    folder.mkdir(parents=True)
    def copy(src,target):
        path=folder/target;path.parent.mkdir(parents=True,exist_ok=True)
        snapshot_copy(src,path,expected={'sha256':digest(src),'bytes':src.stat().st_size})
    for target,src in previews.items():copy(src,target)
    for target,content in motion.items():
        p=folder/target;p.parent.mkdir(exist_ok=True);p.write_bytes(content)
    page=start_page(data,previews) if not art else team_guide(data,art[1])[0]
    if extra_gallery and not art:page=page.replace('<h2>실행 순서','<h2>유영 미리보기</h2>'+extra_gallery+'<h2>실행 순서')
    (folder/'먼저읽기.html').write_text(page,encoding='utf-8')
    bindings=json.loads(json.dumps(data['bindings']))
    for b in bindings:
        for role in ['base','roughness','metallic','emission','opacity']:
            if b.get(role):
                name=b[role];target='Textures/'+data['files'][name]+'.png'
                if not (folder/target).exists():copy(safe_file(data['source'],name),target)
                b[role]=target
    if art:
        if dynamic:
            motion_root = art[0].parent/'동적_유영'
            for name in ('pose.png', 'travel.png', 'route.json', 'check.json'):
                copy(safe_file(motion_root,name),'Motion/'+name)
            copy(safe_file(motion_root,'rigged.fbx'),'Model/rigged.fbx')
        else:
            copy(safe_file(art[0],'Model/rigged.fbx'),'Model/rigged.fbx')
        for target in art[1]['textures'].values():
            copy(safe_file(art[0],target),target)
    else:
        copy(safe_file(job/'result','rigged.fbx'),'Model/rigged.fbx')
    for b,source in zip(bindings,[] if art else part_files):
        path=Path(source);target='Regions/'+path.name
        if not (folder/target).exists():copy(path,target)
        b['part_region']=target
    bundled_regions=None
    if regions and not art:
        copy(safe_file(creature.folder,regions['mask']),'Regions/shell_mask.png')
        bundled_regions={**regions,'mask':'Regions/shell_mask.png'}
    from abyss_art import RECIPES, write_tile
    art_tiles={}
    for look in data['looks']:
        name=look['name']
        if not art and part_files and name in RECIPES:
            art_tiles[name]={}
            for role in ('BodyArt','FinArt'):
                target='Pigments/'+name+'_'+role+'.png'
                (folder/target).parent.mkdir(exist_ok=True)
                write_tile(folder/target,name,fin=role=='FinArt')
                art_tiles[name][role]=target
    if exhibit:
        for name, source in exhibit_package.plugin_files().items():
            copy(source, name)
    copy(TEMPLATE,'rigged_swim_builder.py')
    if data['looks']:copy(MATERIAL_TEMPLATE,'confirmed_builder.py')
    copy(job/'result.json','검사.json');copy(job/'review.json','후보확인.json')
    save(folder/'bundle.json',{'schema':1,'creature':data['id'],'settings':{**req['settings'], **(dynamic['settings'] if dynamic else {})},
         'source_files':data['files'],'bindings':bindings,'review':review,
         'placement':layouts_for(data,data['looks']) if part_files and not art else {},
         'anatomical_design':{k:art[1][k] for k in ('uv_channel','textures','names','face_counts')} if art else None,
         'art_tiles':art_tiles,'looks':data['looks'],'mesh':chosen_mesh(data),'surface_regions':bundled_regions,
         'exhibit_motion':exhibit,'ue_execution':'not_verified',
         'runtime':'CreatureExhibitMotion + single animation' if exhibit else 'LevelSequence auto_play + single animation',
         'material_scope':'source maps plus stored procedural looks; flashlight/BP integration remains'})
    (folder/'사용법.md').write_text('''# 리깅·유영·자동 이동 후보

1. ZIP을 압축 해제합니다. Windows Unreal에서 Python Editor Script Plugin과 Sequencer Scripting을 활성화합니다.
2. 기존 젤리 머티리얼을 이어쓰려면 원본 생물 Actor 하나를 선택합니다. 슬롯 이름/순서가 같을 때만 새 생물에 그 머티리얼들을 복사합니다. 원본 Actor는 변경하지 않습니다.
3. 에디터의 Python 스크립트 실행으로 `rigged_swim_builder.py`를 한 번 실행합니다.
3. 새 경로에 리깅 메시·루프 애니메이션·원래 색상/거칠기/금속성 맵 재질이 생기고, 현재 레벨에 새 생물 Actor와 자동 이동 Sequence Actor가 추가됩니다.
4. 현재 레벨을 직접 저장하고 Play를 누릅니다. 수동 키프레임이나 런타임 Python Tick은 필요하지 않습니다. 기존 배치 생물은 자동 삭제하지 않습니다.

기본 경로는 기본 반경300cm(유영 방식에 따라 원·타원 및 높이 변화), 생물 높이100cm, 위치(0,0,200cm)의 시험 후보입니다. 전시 경로 확정이 아닙니다.
다른 크기/중심은 Python 콘솔에서 create(folder, unreal, origin=unreal.Vector(...), radius_cm=..., height_cm=...)로 새 후보를 만들 수 있습니다.
방향이 다르면 forward_yaw에 보정 각도를 지정해 새 후보를 만드세요. 기존 Actor/씬을 덮어쓰지 않습니다.

저장된 추가 무늬가 있으면 같은 실행에서 슬롯별 Master와 네 디자인의 MI_/MI_LookDev_ 인스턴스도 생성합니다.
기존 Actor의 원래 재질을 기본으로 유지하며, 새 무늬를 바로 연결하려면 create(..., look_name='저장된무늬이름', preview=True)로 비교 후보를 만드세요.
MI_LookDev_는 전체가 보이는 제작용이고, 일반 MI_는 Reveal=0으로 팀의 부분 드러남 제어를 기다립니다. 관절 유영과 WPO를 중복 적용하지 않습니다.
부위 편집에서 확인한 몸통과 부속지에 각각 설정한 무늬를 적용합니다. 발광 부위는 원본 발광 맵을 사용합니다. UV/형태를 바꾸지 않습니다.

## 반드시 구분할 것

- 선택한 기존 Actor의 슬롯이 일치하면 팀의 젤리 머티리얼을 그대로 참조합니다. 부분 드러남을 구동하는 BP/손전등 연결까지 복제하는 것은 아닙니다. 선택하지 않았거나 일치하지 않으면 원래 색상/거칠기/금속성을 확인하는 불투명 기준 재질을 생성합니다. 확인한 발광/Opacity 맵만 연결하고, 미연결 Normal 등 참고 맵은 로컬에만 보관합니다.
- Model/rigged.fbx에는 제자리 유영이 있습니다. 편집용 Blender와 영상 프레임은 로컬 Agent에 보존하며 전달 ZIP에서는 제외합니다. 원래 면·UV를 유지한 공간 가중치 후보이며 모든 생물에 해부학적으로 정확한 자동 리깅을 보장하지 않습니다.
- 먼저읽기.html에서 무늬4종을 비교합니다. 부위 편집을 거친 새 전달본에서는 제자리·공간 유영도 같은 HTML에서 재생됩니다.
- Windows UE 임포트/축/셰이더 컴파일/PIE/패키징/손전등 연동은 미검증입니다. 실제 Play로 껍질 변형·막 늘어짐·이동 반복·몸 방향을 확인하세요.
- 준비 코드 실행 도중 오류가 나면 새 에셋 폴더가 남을 수 있습니다. 기존 씬/에셋을 삭제하지 않고 오류를 표시하며 자동 재시도하지 않습니다. 실행마다 새 후보가 생깁니다.
''',encoding='utf-8')
    guide=folder/'사용법.md'
    guide.write_text('먼저 `먼저읽기.html`을 여세요. 추가 무늬의 색·무늬 확인용/젤리 비교 이미지와 실행 순서가 한 화면에 있습니다.\n\n'+guide.read_text(encoding='utf-8'),encoding='utf-8')
    if art:
        guide.write_text(team_guide(data,art[1])[1],encoding='utf-8')
    save(folder/'manifest.json',{'files':inventory(folder)})
    path=folder.with_suffix('.zip')
    with zipfile.ZipFile(path,'x',compression=zipfile.ZIP_DEFLATED) as archive:
        for name in inventory(folder):archive.write(folder/name,name)
    expected=inventory(folder)
    with zipfile.ZipFile(path) as archive:
        if len(archive.namelist())!=len(expected) or set(archive.namelist())!=set(expected):raise ValueError('ZIP 항목 불일치')
        for name,sha in expected.items():
            if hashlib.sha256(archive.read(name)).hexdigest()!=sha:raise ValueError('ZIP 내용 불일치: '+name)
    # 묶는 동안 입력·채택 후보가 바뀌지 않았는지 마지막으로 확인한다.
    final_data=creature.checked();checked(job)
    final_art,final_previews=delivery_art(creature,final_data,job)
    if delivery_fingerprint(final_data,job,checked_regions(creature),final_previews,final_art)!=fingerprint:
        raise ValueError('전달 준비 중 입력 또는 비교 자료가 변경됐습니다. 완료 처리하지 않습니다.')
    records[fingerprint]={'zip':path.relative_to(creature.folder).as_posix(),
                          'zip_sha256':digest(path),'manifest_sha256':digest(folder/'manifest.json'),
                          'actor':actor,'review':review,'managed':True,'created_at':timestamp()}
    save(index_path,records)
    from confirmed_storage import optimize
    optimize(creature,path)
    return path
