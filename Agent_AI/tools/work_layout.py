"""개체별 파일 안내와 현재 Blender 확인본. 불변 실행 이력·제작 상태는 보존한다."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

from blender_prepare import checked_result, fingerprint, write_json
from storage import snapshot_copy, optimize_history, hide_technical_history


def ensure_layout(folder):
    folder=Path(folder).resolve()
    for name in ('이미지_원본','이미지_수정본','검수','Blender_정리','텍스처'):
        (folder/name).mkdir(parents=True,exist_ok=True)
    (folder/'Blender_정리/실행기록').mkdir(exist_ok=True)
    ready=(folder/'Blender_정리/현재_결과/model.fbx').is_file()
    result_link='[Blender_정리/현재_결과](Blender_정리/현재_결과/)' if ready else '아직 없음 — Blender 처리 후 생성'
    fbx_link='[model.fbx](Blender_정리/현재_결과/model.fbx)' if ready else '아직 없음'
    blend_link='[model.blend](Blender_정리/현재_결과/model.blend)' if ready else '아직 없음'
    material_link='아직 없음'
    state_path=folder/'흐름/state.json'
    if state_path.is_file():
        exports=json.loads(state_path.read_text()).get('material_exports',[])
        if exports:
            relative=exports[-1].get('archive',{}).get('path','')
            candidate=(folder/relative).resolve()
            if relative and candidate.is_relative_to(folder/'머티리얼_내보내기') and candidate.is_file():
                material_link=f'[현재 언리얼 전달 ZIP]({relative})'
    combined=folder/'Blender_정리/현재_결과'/(folder.name+'_전달.zip')
    combined_index=combined.parent/'전달_목록.json'
    if combined.is_file() and combined_index.is_file() and ready:
        index=json.loads(combined_index.read_text())
        if index.get('files',{}).get('model.fbx')==fingerprint(combined.parent/'model.fbx'):
            material_link=f'[Blender·검수·언리얼 통합 ZIP]({combined.relative_to(folder).as_posix()})'
    text=f'''# {folder.name} 파일 안내

이 개체의 파일은 이 폴더 안에서 찾습니다.

| 찾을 자료 | 위치 |
|---|---|
| 생성 이미지 원본 | [이미지_원본](이미지_원본/) |
| 수정 이미지 | [이미지_수정본](이미지_수정본/) |
| 구조 검수·판정 보고서 | [검수](검수/) |
| Blender/FBX·비교 이미지·처리 보고서 | {result_link} |
| 현재 Blender FBX | {fbx_link} |
| 현재 Blender 편집 파일 | {blend_link} |
| 텍스처 | [텍스처](텍스처/) |
| 현재 전달 묶음 | {material_link} |
| 과거 처리 기록 | [실행기록](Blender_정리/실행기록/) |

현재_결과는 확인할 처리 후보입니다. 사람의 채택/최종 품질 통과를 뜻하지 않습니다.
이전 처리와 중단·실패 기록은 Blender_정리/실행기록에 보관합니다.
기존 이미지·검수·반환모델·흐름 기록은 원래 연결을 유지합니다.
같은 입력·설정의 결과와 전달 ZIP은 재사용합니다. 지난 자동 출력은 해시 확인 후 경량 보관하며 직접 수정한 파일은 유지합니다.
Mac Finder에서는 기술 상태·지난 실행·이전 별도 내보내기 폴더를 숨김 보관합니다. 위 기록 링크와 기존 경로로 계속 열 수 있습니다.
이 안내 파일은 프로그램이 자동 갱신합니다.
'''
    (folder/'파일_안내.md').write_text(text,encoding='utf-8')
    hide_technical_history(folder)
    texture_guide=folder/'텍스처/파일_안내.md'
    if not texture_guide.exists():
        texture_guide.write_text('''# 이 개체의 텍스처

입력_현재: 실행 확인 후 보관한 FBX와 원본 맵으로 이어집니다.
Blender_현재: Blender 처리 결과의 텍스처로 이어집니다.
각 링크는 해당 파일이 준비된 뒤 만들어집니다. 이 안내는 프로그램이 갱신합니다.
''',encoding='utf-8')
    return folder


@contextmanager
def publication_lock(folder):
    with (folder/'.현재결과.lock').open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        yield


def current_result(work):
    folder=Path(work).resolve()/'Blender_정리/현재_결과'
    return folder if (folder/'manifest.json').is_file() else None


def index_input_textures(job,work):
    """동의하고 복사한 입력을 같은 개체의 텍스처 화면에서 찾게 한다."""
    job=Path(job).resolve()
    work=ensure_layout(work)
    if not job.is_relative_to(work):
        raise ValueError('입력 보관은 선택한 개체 폴더 안에 있어야 합니다.')
    if not (job/'input').is_dir():
        return
    link=work/'텍스처/입력_현재'
    relative=os.path.relpath(job/'input',link.parent)
    if link.is_symlink():
        # 프로그램이 만든, 동일 개체의 실행기록을 가리키는 링크만 갱신한다.
        if link.resolve().is_relative_to(work/'Blender_정리/실행기록'):
            link.unlink()
            link.symlink_to(relative,target_is_directory=True)
    elif not os.path.lexists(link):
        link.symlink_to(relative,target_is_directory=True)


def publish_result(source,work):
    """검증한 묶음을 한 곳에 안내한다. 기존 현재본/수동 수정도 이력으로 이동해 보존한다."""
    source=Path(source).resolve()
    model,files,manifest=checked_result(source)
    work=ensure_layout(work)
    if manifest.get('context',{}).get('work') not in {None,work.name}:
        raise ValueError('다른 개체의 결과를 이 작업에 배치할 수 없습니다.')
    base=work/'Blender_정리'
    current=base/'현재_결과'
    if source==current:
        return current
    if not (source/'result.json').is_file():
        raise ValueError('실제 Blender 처리 보고서가 없는 묶음입니다.')
    if manifest.get('result') and fingerprint(source/'result.json')!=manifest['result']:
        raise ValueError('Blender 처리 보고서가 기록 이후 변경됐습니다.')
    with publication_lock(base):
        staging=base/('.현재결과-'+uuid4().hex)
        staging.mkdir()
        try:
            for item in [model,*files,source/'result.json']:
                destination=staging/item.relative_to(source)
                destination.parent.mkdir(parents=True,exist_ok=True)
                snapshot_copy(item,destination)
                if fingerprint(item)!=fingerprint(destination):
                    raise ValueError('현재 결과 사본을 확인하지 못했습니다. 기존 결과를 유지합니다.')
            copy_manifest={**manifest,'published_from':str(source),'work_folder':str(work),
                           'quality_decision':'사람 확인 필요'}
            write_json(staging/'manifest.json',copy_manifest)
            checked_result(staging)
            if os.path.lexists(current):
                if current.is_symlink() or not current.is_dir():
                    raise ValueError('현재_결과 위치에 사용자가 만든 다른 파일/링크가 있습니다. 덮어쓰지 않았습니다.')
                archive=base/'실행기록/이전_현재결과'/uuid4().hex
                archive.parent.mkdir(parents=True,exist_ok=True)
                current.rename(archive)
            staging.rename(current)
        except BaseException:
            # 완성 전 사본만 정리한다. 사용자 현재본/실행 원본은 삭제하지 않는다.
            if staging.exists():
                shutil.rmtree(staging)
            raise
        write_json(base/'현재_결과.json',{'source_job':str(source),'current':'현재_결과',
                   'work':work.name,'quality_decision':'사람 확인 필요'})
        textures=work/'텍스처'
        link=textures/'Blender_현재'
        relative='../Blender_정리/현재_결과/textures'
        if (current/'textures').is_dir() and not os.path.lexists(link):
            link.symlink_to(relative,target_is_directory=True)
        (textures/'파일_안내.md').write_text('''# 이 개체의 텍스처

Blender_현재는 같은 개체의 Blender_정리/현재_결과/textures로 이어지는 폴더 링크입니다.
입력_현재는 실행 확인 후 복사한 FBX/원본 텍스처 폴더입니다.
모델과 텍스처의 상대 경로를 유지하며 같은 파일을 여러 번 복제하지 않습니다.
팀 전달 시에는 Blender_정리/현재_결과 폴더 전체를 함께 복사하세요.
외부에서 받은 원본 맵은 반환모델_원본 안의 등록 사본에도 보존됩니다.
''',encoding='utf-8')
        ensure_layout(work)
    optimize_history(work)
    return current


def choose_work(*,root,read=input,write=print,mode='production'):
    """독립 실행도 기존 작업을 고르거나 새 후보를 만든 후에만 진행한다."""
    from pipeline import Workflow
    from workspace import initialize
    root=Path(root).resolve()
    base=root/'작업'
    candidates=sorted(p.parent for p in base.glob('*/작업기록.md')
                      if p.is_file() and not p.parent.is_symlink())
    write('Blender 작업을 저장할 개체를 선택하세요. 모든 결과는 작업/개체 폴더 안에 저장합니다.')
    for i,folder in enumerate(candidates,1):
        write(f'{i} {folder.name}')
    write('새 작업: N  /  돌아가기: 0')
    action=read('개체 선택: ').strip()
    if action in {'','0'}:
        return None
    if action.upper()=='N':
        identifier=read('새 개체 식별자 (예: candidate_004): ').strip()
        initialize(identifier,root=root)
        selected=base/identifier
    else:
        if not action.isdigit() or not 1<=int(action)<=len(candidates):
            raise ValueError('표시된 개체 번호 또는 N을 선택하세요.')
        selected=candidates[int(action)-1]
    ensure_layout(selected)
    write('이 개체의 파일 위치: '+str(selected.resolve()))
    return Workflow(selected,mode=mode)
