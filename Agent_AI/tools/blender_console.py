"""인증 없이도 사용할 수 있는 로컬 Blender 입력 화면."""

import json
from pathlib import Path
import shlex

from blender_prepare import (ROOT, find_blender, input_inventory, prepare_job, run_job,
                             validate_options, fingerprint, reusable_result)
from work_layout import choose_work, ensure_layout, publish_result, index_input_textures
from local_workflow import discover_model_inputs


def pasted_path(text):
    text=text.strip()
    direct=Path(text).expanduser()
    if direct.exists():
        return direct
    parts=shlex.split(text)
    if len(parts)==1 and Path(parts[0]).expanduser().exists():
        return Path(parts[0]).expanduser()
    raise ValueError('파일/폴더를 찾지 못했습니다. Finder에서 복사한 전체 경로를 입력하세요.')


def show_result(folder,write=print):
    folder=Path(folder).resolve()
    path=folder/'result.json'
    if not path.is_file():
        write('아직 완료 보고서가 없습니다. 중단/실패 기록은 manifest.json과 blender.log를 확인하세요.')
        return
    result=json.loads(path.read_text())
    write('처리 결과: 사람 확인 필요. 최종 사용·리깅·Unreal 품질을 자동 승인하지 않습니다.')
    for stage in result.get('operations',[]):
        remesh=stage.get('remesh')
        if remesh:
            write(f"{stage['object']} 리메시: {remesh['status']}, 실제 면 {remesh.get('actual_faces','미생성')}")
        transfer=stage.get('texture_transfer')
        if transfer:
            write('색·무늬 전달: '+transfer['status'])
    write('내부 조직: '+result.get('interior',{}).get('status','미실행'))
    for error in result.get('errors',[]):
        write('확인 필요: '+error)
    readiness=result.get('delivery_readiness')
    if readiness:
        for reason in readiness.get('reasons',[]):write('재질·전달 준비 보완: '+reason)
        write('다음: '+readiness.get('next','보고서의 보완 항목을 확인한 뒤 다음 작업을 선택하세요.'))
    write('결과 폴더: '+str(folder))
    write('보고서: '+str(folder/'report.md'))
    write('편집 파일: '+str(folder/'model.blend'))
    write(('보존 FBX (실패 확인용): ' if result.get('errors') else '전달 후보 FBX: ')+str(folder/'model.fbx'))
    write('비교 이미지: '+str(folder/'previews'))


def latest_result(base,write=print):
    base=Path(base)
    current=base/'현재_결과'
    if (current/'manifest.json').is_file():
        write('현재 확인할 결과: '+str(current))
        return show_result(current,write)
    manifests=[*base.glob('실행기록/*/manifest.json'),*base.glob('*/manifest.json')]
    jobs=sorted([p for p in manifests if p.is_file()],key=lambda p:p.stat().st_mtime,reverse=True)
    if not jobs:
        write('저장한 Blender 요청이 없습니다.')
        return
    folder=jobs[0].parent
    write('최근 요청: '+str(folder))
    show_result(folder,write)


def prepare_interactive(*,read=input,write=print,flow=None,root=ROOT,human=None):
    """실행 확인 이후에만 복사·Blender 실행. 기존 Workflow 상태는 변경하지 않는다."""
    root=Path(root).resolve()
    if flow is None:
        raise ValueError('먼저 저장할 개체 작업을 선택하세요.')
    ensure_layout(flow.folder)
    state=flow.status()
    default=flow.checked(state['model']['entrypoint']) if state.get('model') else None
    try:discovered=discover_model_inputs(flow.folder) if not default else []
    except ValueError as error:
        write(str(error));discovered=[]
    if len(discovered)==1:
        default=discovered[0]
    base=flow.folder/'Blender_정리'
    write('Blender 로컬 모델 준비: 원본 보존 → 사본 리메시/정리 → 별도 결과 저장')
    write('1 리메시+내부 조직 후보  2 리메시만  3 기본 오류 정리  4 검사·비교만  5 최근 결과  0 돌아가기')
    write('6 기존 면·UV 유지 + 재질 전달 준비 (Quad 결과를 다시 리메시하지 않음)')
    write('이미 사각면 모델이면 4 검사·비교만으로 먼저 확인할 수 있습니다. 내부 조직 추가는 1에서 별도 선택합니다.')
    action=read('선택 (Enter=2 리메시만): ').strip() or '2'
    if action=='0':
        return
    if action=='5':
        return latest_result(base,write)
    if action not in {'1','2','3','4','6'}:
        raise ValueError('표시된 번호를 선택하세요.')
    if default:
        write(('등록 원본: ' if state.get('model') else '발견한 입력 (미등록·미검사): ')+str(default))
        write('텍스처가 다른 곳에 있으면 FBX와 맵이 함께 있는 다운로드 폴더를 선택하세요.')
    elif discovered:
        for index,path in enumerate(discovered,1):
            write(f'{index}. {path}')
        write('여러 FBX 중 사용할 번호 또는 전체 경로를 선택하세요. 임의로 정하지 않습니다.')
    value=read('FBX 번호 또는 폴더/파일 전체 경로'+(' (Enter=위 입력): ' if default else ': ')).strip()
    if not value and not default:
        write('입력을 취소했습니다.')
        return
    if value.isdigit() and discovered and not default:
        index=int(value)-1
        if not 0<=index<len(discovered):raise ValueError('표시된 FBX 번호를 선택하세요.')
        location=discovered[index]
    else:
        location=pasted_path(value) if value else default
    model,files=input_inventory(location)
    options={'mode':'remesh' if action in {'1','2'} else 'preserve' if action=='6' else 'clean' if action=='3' else 'inspect',
             'interior':action=='1','target_faces':20000,'render':True,'resolution':512}
    if action in {'1','2'}:
        value=read('리메시 목표 사각면 수 (Enter=20000, 품질 통과 기준 아님): ').strip()
        if value:
            options['target_faces']=int(value)
    if action=='1':
        write('내부 조직: candidate_001의 중앙 줄기/잔가지를 참고한 조절용 후보. 숨은 구조의 자동 복원은 아닙니다.')
    if action=='6':
        write('기존 면/좌표/UV 유지, 색상/거칠기/금속성 원본 맵 전달, 기하 Normal 후보 준비. 면 수 변경·재리메시·구멍 메우기는 하지 않습니다.')
    advanced=read('고급 설정은 "설정", 기본값은 Enter: ').strip()
    if advanced=='설정':
        for key,label,default_value,cast in (
                ('resolution','비교 이미지 한 변 픽셀',512,int),
                ('branch_count','내부 가지 수',10,int),
                ('branch_seed','가지 분포 변경 번호',23,int),
                ('interior_width','내부 폭 비율',0.40,float),
                ('interior_height','내부 높이 비율',0.65,float),
                ('interior_depth','표면 사이 내부 깊이 비율',0.50,float)):
            answer=read(f'{label} (Enter={default_value}): ').strip()
            if answer:
                options[key]=cast(answer)
        axis=read('조직 배치 평면 AUTO/XY/XZ/YZ (Enter=AUTO): ').strip().upper()
        options['axis']=axis or 'AUTO'
        color=read('내부 조직 색상 코드 (Enter=#d3b395): ').strip()
        if color:
            options['tissue_color']=color
    options=validate_options(options)
    concept=None
    selected=state.get('selected')
    if selected:
        concept=flow.checked(selected)
    elif len(state.get('images',[]))==1:
        concept=flow.checked(state['images'][0])
    if concept:
        write('작업의 컨셉 참고 사본: '+str(concept)+' (기존 이미지 선택 기록은 유지)')
    else:
        value=read('함께 보관할 컨셉 PNG/JPG 경로 (Enter=생략): ').strip()
        if value:
            concept=pasted_path(value)
    write('선택 FBX: '+str(model))
    write(f'함께 보존할 텍스처: {len(files)-1}개')
    for item in files:
        write('  '+item['relative'])
    write(f"작업: {options['mode']}, 목표 {options['target_faces']}면, 내부 후보 {options['interior']}")
    write('원본/기존 검수/사용 이력은 유지합니다. 로컬 실행 1회·자동 재시도 0회·유료 API/외부 전송 없음.')
    write('별도 결과 폴더에 Blender/FBX/텍스처/전후 보고서/무발광 비교 이미지를 저장합니다.')
    if read('이 파일과 설정으로 실행하려면 "확인" (Enter=취소): ').strip()!='확인':
        write('취소했습니다. 파일 복사나 Blender 실행을 하지 않았습니다.')
        return
    if human:
        actor,_=human('선택 모델의 Blender '+options['mode']+' 사본 실행 확인')
    else:
        actor=read('작업자 이름 (이번 실행에서 한 번): ').strip()
        if not actor:
            raise ValueError('작업자 이름을 입력하세요.')
    executable=find_blender()
    existing=reusable_result(model,flow.folder,options=options,concept=concept)
    if existing:
        write('동일한 입력·설정의 검증된 결과를 재사용합니다. 새 리메시/사본을 생성하지 않았습니다.')
        show_result(existing,write)
        return existing
    context={'work':flow.folder.name if flow else None,'source_model':state.get('model',{}).get('entrypoint'),
             'concept':fingerprint(concept) if concept else None,
             'existing_inspection':state.get('report'),'existing_image_selection_unchanged':True}
    job=prepare_job(model,base/'실행기록',options=options,actor=actor,context=context,concept=concept)
    index_input_textures(job,flow.folder)
    write('이 개체의 결과 위치: '+str(base/'현재_결과'))
    try:
        run_job(job,executable=executable,progress=write)
    except (OSError,ValueError,RuntimeError,TimeoutError):
        write('중단/실패 기록을 보존했습니다: '+str(job))
        raise
    try:
        current=publish_result(job,flow.folder)
    except (OSError,ValueError) as error:
        write('처리 결과는 보존했지만 현재 결과 위치 갱신을 마치지 못했습니다: '+str(error))
        show_result(job,write)
        return job
    show_result(current,write)
    write('텍스처: '+str(flow.folder/'텍스처/Blender_현재'))
    return current


def standalone(read=input,write=print,root=ROOT):
    write('0.001% — Blender 로컬 작업 (구독 로그인·API 키 필요 없음)')
    try:
        flow=choose_work(root=root,read=read,write=write)
        if flow is not None:
            from agent import ConsoleApp
            from credentials import Credentials
            app=ConsoleApp(root=root,read=read,write=write,credentials=Credentials({}))
            result=prepare_interactive(read=read,write=write,flow=flow,root=root,human=app.human)
            if isinstance(result,Path):app.guided_work(flow)
    except (EOFError,KeyboardInterrupt):
        write('입력을 종료했습니다. 원본과 저장한 요청 기록은 유지합니다.')
    except (ValueError,OSError,RuntimeError,TimeoutError) as error:
        write('진행하지 못했습니다: '+str(error))
        return 1
    return 0
