"""확정 생물의 재질/유영 설정을 자립 ZIP으로 전달. FBX 중복 복사는 하지 않는다."""
import json
from pathlib import Path
import shutil
from uuid import uuid4
import zipfile

from confirmed_assets import digest, inventory, safe_file, save, validate_bindings, validate_looks, validate_swim, linked_movement, chosen_mesh
from pipeline import timestamp
from storage import snapshot_copy


TEMPLATE = Path(__file__).resolve().parents[1]/'unreal_templates/confirmed_builder.py'


def implementation_hash():
    import hashlib
    files=[TEMPLATE,Path(__file__),Path(__file__).with_name('confirmed_assets.py')]
    return hashlib.sha256(''.join(digest(p) for p in files).encode()).hexdigest()


def checked_export(creature, item):
    data=creature.checked()
    folder=creature.folder/item['folder']
    if not folder.resolve().is_relative_to(creature.folder.resolve()):raise ValueError('안전하지 않은 전달 폴더입니다.')
    zip_path=safe_file(creature.folder,item['zip'])
    if digest(zip_path)!=item['zip_sha256']:raise ValueError('ZIP이 변경됐습니다. 원본/상태를 자동 변경하지 않습니다.')
    manifest=json.loads(safe_file(folder,'manifest.json').read_text(encoding='utf-8'))
    if digest(folder/'manifest.json')!=item['manifest_sha256']:raise ValueError('전달 목록이 바뀌었습니다.')
    config=json.loads(safe_file(folder,'bundle.json').read_text(encoding='utf-8'))
    if (config['source_files']!=data['files'] or config['looks']!=data['looks'] or config['swim']!=data['swim']
            or config.get('source_bindings')!=data['bindings'] or config.get('mesh')!=chosen_mesh(data)):
        raise ValueError('현재 원본/승인 설정과 다른 ZIP입니다. 새 전달 묶음을 만드세요.')
    if config.get('movement_reference')!=linked_movement(creature):raise ValueError('연결된 움직임 설명이 바뀌었습니다. 새 전달 묶음을 만드세요.')
    expected={**manifest['files'],'manifest.json':item['manifest_sha256']}
    for name,h in expected.items():
        if digest(safe_file(folder,name))!=h:raise ValueError('전달 파일이 변경됐습니다: '+name)
    with zipfile.ZipFile(zip_path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)) or set(names)!=set(expected):raise ValueError('ZIP 항목이 다릅니다.')
        import hashlib
        for name,h in expected.items():
            if hashlib.sha256(archive.read(name)).hexdigest()!=h:raise ValueError('ZIP 내용이 다릅니다: '+name)
    return zip_path


def export_confirmed(creature, actor):
    data=creature.checked()
    if data.get('surface_regions'):
        raise ValueError('부위별 무늬는 등껍질/살 경계 확인 후 6 리깅·유영·이동 ZIP에서 함께 전달하세요. 전체 표면 무늬로 바꾸지 않습니다.')
    validate_bindings(data,data['bindings']);validate_looks(data['looks']);validate_swim(data['swim'],data['metadata'])
    if not actor.strip():raise ValueError('전달 준비 확인자 이름이 필요합니다.')
    # 같은 승인 설정과 같은 코드의 완전한 ZIP은 재사용한다.
    template_hash=digest(TEMPLATE)
    for old in reversed(data['exports']):
        if old['template_sha256']==template_hash and old.get('implementation_sha256')==implementation_hash():
            try:return checked_export(creature,old)
            except (ValueError,OSError,KeyError):pass
    identifier=uuid4().hex;folder=creature.folder/'전달'/identifier;folder.mkdir(parents=True)
    try:
        bindings=json.loads(json.dumps(data['bindings']))
        for b in bindings:
            for role in ('base','emission','opacity','roughness','metallic'):
                source=b[role]
                if source:
                    # 원본 파일명에 의존하지 않는 안전한 ZIP 경로. 같은 원본은 한 번만 보관.
                    target='Textures/'+data['files'][source]+'.png'
                    path=folder/target;path.parent.mkdir(exist_ok=True)
                    if not path.exists():
                        original=safe_file(data['source'],source)
                        snapshot_copy(original,path,expected={'sha256':data['files'][source],'bytes':original.stat().st_size})
                    if digest(path)!=data['files'][source]:raise ValueError('텍스처 사본 확인에 실패했습니다.')
                    b[role]=target
        config={'schema':1,'id':identifier,'creature':data['id'],'target':'Windows UE 5.8.3',
            'asset_root':'/Game/CreatureAgent/Confirmed/'+identifier,'mesh':chosen_mesh(data),
            'fbx':data['fbx'],'fbx_sha256':data['files'][data['fbx']],'source_files':data['files'],
            'origin':data['origin'],'agent_links':data['agent_links'],'bindings':bindings,'source_bindings':data['bindings'],
            'looks':data['looks'],'swim':data['swim'],'movement_reference':linked_movement(creature),'approved_by':actor,'at':timestamp(),
            'art_selection':'pending_team_review','ue_execution':'not_verified','rigging':'not_performed','texture_generation':'procedural_shader_only'}
        save(folder/'bundle.json',config);shutil.copyfile(TEMPLATE,folder/TEMPLATE.name)
        runner="""from pathlib import Path
import runpy
import unreal
folder = Path(__file__).resolve().parent
api = runpy.run_path(str(folder / 'confirmed_builder.py'))
"""
        (folder/'01_check.py').write_text(runner+"api['checked_bundle'](folder)\napi['environment'](unreal)\nunreal.log('전달 파일·환경 확인 완료. 생성/재생은 아직 실행하지 않았습니다.')\n",encoding='utf-8')
        (folder/'02_create_materials.py').write_text(runner+"api['create'](folder, unreal)\n",encoding='utf-8')
        (folder/'03_apply_selected.py').write_text(runner+"""
# 아래 두 항목을 팀의 실제 UE 에셋/원하는 무늬로 입력한 뒤 실행하세요.
# 이 파일을 편집하면 manifest 검증이 막으므로, Python 콘솔에서 아래 함수를 직접 호출합니다.
# api['apply_to_selected'](folder, unreal, '무늬이름', '/Game/실제메시.실제메시', preview=True)
api['checked_bundle'](folder)
unreal.log('Actor 하나를 선택하고 위 함수에 실제 메시 경로와 무늬를 지정하세요. 자동 적용하지 않았습니다.')
""",encoding='utf-8')
        (folder/'유영_참고.md').write_text('이전 Agent의 움직임 연출 설명을 원문으로 전달합니다. 아래 글의 모든 행동이 구현됐다는 뜻은 아닙니다.\n\n'+
            '\n\n'.join(x['text'] for x in config['movement_reference'])+'\n\n현재 실제 코드의 범위: '+json.dumps(data['swim'],ensure_ascii=False),encoding='utf-8')
        rows='\n'.join(f"- {x['name']}: {x['pattern']} / {x['color']} / scale {x['scale']}" for x in data['looks'])
        (folder/'사용법.md').write_text(f'''# {data['id']} — 확정 생물 추가 재질·유영

이 묶음은 비교·제작 후보이며 최종 전시 아트 채택은 팀 확인 전입니다.
원본 모델/UV/뼈대와 기존 UE 재질·씬을 덮어쓰지 않습니다. FBX는 이미 임포트한 확정 모델을 사용합니다.
필요 FBX: `{data['fbx']}` / SHA256 `{data['files'][data['fbx']]}`.
원본 폴더 이름이 같다는 것만으로 동일 모델이라고 판단하지 마세요.

## 순서

1. Windows Unreal 5.8.3에서 Python Editor Script Plugin을 켜고 이 ZIP을 압축 해제합니다.
2. 에디터의 Python 스크립트 실행에서 `01_check.py`, 이어 `02_create_materials.py`를 실행합니다.
3. 새 경로 `{config['asset_root']}`에 슬롯별 Master {len(bindings)}개, 추가 무늬 {len(data['looks'])}세트와 제작 확인용 LookDev 세트가 생성됩니다. 원래 재질은 그대로 둡니다.
4. 제작 확인에는 MI_LookDev_를 사용합니다. 일반 MI_의 Reveal 기본값은 0입니다. 팀 BP에서 부분 드러남 마스크로 Reveal을 제어하는 연동은 별도 작업입니다.
5. 선택한 Actor에 연결하려면 Python 콘솔에서 아래 코드를 실행합니다. `모델경로`는 Content Browser에서 복사한 실제 메시의 /Game/ 경로, `무늬이름`은 아래 이름입니다. 슬롯 이름/순서가 다르면 중단합니다.

```python
import runpy
from pathlib import Path
import unreal
folder = Path(r"압축_해제한_폴더_전체경로")
api = runpy.run_path(str(folder / "confirmed_builder.py"))
api["apply_to_selected"](folder, unreal, "{data['looks'][0]['name']}", "/Game/모델경로.메시이름", preview=True)
```

{rows}

## 유영

설정: `{json.dumps(data['swim'],ensure_ascii=False)}`.
shader는 원본 정점/UV/리깅을 바꾸지 않고 Time+World Position Offset으로 고정 끝에서 멀수록 물결 변형하는 후보입니다.
충돌 형상·뼈대 애니메이션은 만들지 않으며, 몸의 축/고정 위치/분리 부위·경계·움직임 품질과 bounds 잘림은 실제 PIE에서 확인하세요.
기존 애니메이션 연결은 동일 Skeleton의 길이>0 AnimationSequence만 지원하고 리타깃/새 리깅은 수행하지 않습니다.
Python은 에디터 준비에만 쓰입니다. 런타임은 머티리얼 Time 또는 저장된 단일 애니메이션 재생을 사용합니다.
기존 Animation Blueprint가 있는 Actor의 단일 애니메이션 설정은 그것을 대체하므로 새 테스트 레벨/Actor에서 먼저 확인하세요. Undo 가능합니다.

## 검증 한계

무늬는 기존 UV 위에 코드로 계산합니다. 컨셉 그림을 UV로 복원하거나 새 AI 이미지 맵을 생성한 것이 아닙니다.
UV 경계의 무늬 끊김, 반투명 정렬, 원본 투명도 맵 채널, 원본과의 아트 차이, 손전등 연동, 리깅, 실제 Windows UE 컴파일/성능은 미검증입니다.
생성 후 에디터의 셰이더 오류와 실제 화면을 확인하세요. 에러가 있으면 새 경로만 남고 원본/씬은 바뀌지 않습니다. 자동 재실행하지 않습니다.
기존 정상 재질에 사용자가 만든 무늬를 직접 연결하는 경로도 가능하며, 이 ZIP을 원본 재질 그대로의 복제로 설명하지 마세요.
''',encoding='utf-8')
        # 복사 중 원본 변경을 잡는다. 기존 Agent 상태와 API 이력에는 쓰지 않는다.
        creature.checked()
        files=inventory(folder);save(folder/'manifest.json',{'files':files})
        zip_path=folder.with_suffix('.zip')
        with zipfile.ZipFile(zip_path,'x',compression=zipfile.ZIP_DEFLATED) as archive:
            for name in [*files,'manifest.json']:archive.write(folder/name,name)
        item={'at':timestamp(),'folder':folder.relative_to(creature.folder).as_posix(),
              'zip':zip_path.relative_to(creature.folder).as_posix(),'zip_sha256':digest(zip_path),
              'manifest_sha256':digest(folder/'manifest.json'),'template_sha256':template_hash,
              'implementation_sha256':implementation_hash()}
        checked_export(creature,item)
        data=creature.checked();data['exports'].append(item);save(creature.path,data)
        return zip_path
    except Exception:
        # 실패 결과를 완료로 연결하지 않는다. 원본/기존 출력은 보존.
        (folder/'준비실패.txt').write_text('전달 준비 실패. 완료된 ZIP으로 사용하지 마세요.',encoding='utf-8')
        raise
