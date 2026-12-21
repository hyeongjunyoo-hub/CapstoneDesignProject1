"""번호가 붙은 실제 모델 그림으로 리깅 방향을 확인한다."""
import json
import math
from pathlib import Path
import webbrowser

from rigging import (VIEWS, prepare, run, latest, validate_settings, technical_ready,
                     approve_result, checked)


def show_local(path):
    try:webbrowser.open(Path(path).resolve().as_uri())
    except (OSError,webbrowser.Error):pass


def review_menu(app,creature):
    from confirmed_console import approved
    previous=latest(creature,'rig')
    if not previous:raise ValueError('먼저 리깅 후보를 제작하세요.')
    job,req,result=previous
    app.write('후보 제작: '+req['at']+' / 설정: '+json.dumps(req['settings'],ensure_ascii=False))
    page=job/'result/유영_미리보기.html'
    if not page.exists():page=job/'result/model.blend'
    app.write('미리보기: '+str(page));show_local(page)
    app.write('Blender 편집·재생: '+str(job/'result/model.blend'))
    app.write('검사 결과: '+json.dumps(result.get('checks'),ensure_ascii=False))
    if not technical_ready(result):raise ValueError('기술 검사 보완이 남아 있습니다. 실패 후보는 전달하지 않습니다.')
    actor=approved(app,'미리보기를 보고 진행 방향·움직일 부위·제자리 반복과 공간 이동을 확인했나요? 이 후보를 전달 대상으로 채택할까요? UE 품질 승인은 별도입니다.')
    if actor:
        data=creature.checked()
        if data.pop('fresh_motion_review',False):
            from confirmed_assets import save
            from pipeline import timestamp
            if not (job/'review.json').exists():approve_result(job,actor)
            data['approvals'].append({'setting':'motion_review','value':job.name,'actor':actor,'at':timestamp()})
            save(creature.path,data)
        else:approve_result(job,actor)
        app.write('후보 채택 기록을 저장했습니다. 확정 원본은 교체하지 않았습니다.')


def export_menu(app,creature):
    from confirmed_console import approved
    from rig_delivery import export_rig
    previous=latest(creature,'rig')
    if not previous:raise ValueError('리깅 후보가 없습니다.')
    from confirmed_preview import current_preview
    data=creature.checked()
    if data.get('fresh_motion_review') or len(data['looks'])!=4 or not current_preview(creature,previous[0]):
        from confirmed_console import advance
        return advance(app,creature,design_first=bool(data.get('fresh_motion_review') or data.get('part_masks')))
    from rig_delivery_status import current_rig_zip
    path=current_rig_zip(creature,previous[0])
    if path:
        app.write('전달 준비 완료. 언리얼 팀에 아래 ZIP 하나를 전달하세요.')
        app.write('언리얼 전달 ZIP: '+str(path))
        app.write('실제 언리얼 재생 확인은 팀에서 진행합니다. 0번으로 목록에 돌아갈 수 있습니다.')
        return
    actor=approved(app,'무늬4종 비교와 채택한 유영 후보를 확인했나요? 리깅·자동 이동 코드·텍스처를 경량 ZIP으로 묶을까요?')
    if actor:app.write('언리얼 전달 ZIP: '+str(export_rig(creature,previous[0],actor)))


def menu(app, creature):
    from confirmed_console import approved
    while True:
        app.write('리깅·유영 — 1 방향 그림  2 리깅·움직임 후보 제작  3 결과 확인·채택  4 언리얼 ZIP  0 돌아가기')
        choice=app.ask('선택:')
        if not choice or choice=='0':return
        if choice=='1':
            previous=latest(creature,'inspect')
            if previous:
                app.write('저장된 방향 그림: '+str(previous[0]/'result/방향_선택.html'))
                show_local(previous[0]/'result/방향_선택.html')
                continue
            actor=approved(app,'로컬 Blender로 원본의 여섯 방향 그림을 만들까요? 외부 전송·유료 호출·원본 변경 없음.')
            if not actor:continue
            job=prepare(creature,'inspect',actor);run(job,progress=app.write)
            app.write('방향 그림: '+str(job/'result/방향_선택.html'))
            show_local(job/'result/방향_선택.html')
        elif choice=='2':prepare_menu(app,creature)
        elif choice=='3':review_menu(app,creature)
        elif choice=='4':export_menu(app,creature)
        else:raise ValueError('표시된 번호를 선택하세요.')


def prepare_menu(app,creature):
    """1번 경로의 방향 준비 또는 형태별 후보 생성. 원본은 항상 보존한다."""
    from confirmed_console import approved
    previous=latest(creature,'inspect')
    if not previous:
        actor=approved(app,'선택한 메시의 방향 그림6장을 로컬 Blender로 준비할까요?')
        if actor:
            job=prepare(creature,'inspect',actor);run(job,progress=app.write)
            show_local(job/'result/방향_선택.html')
        return
    app.write('방향 그림: '+str(previous[0]/'result/방향_선택.html'));show_local(previous[0]/'result/방향_선택.html')
    app.write('유영: 1 막지느러미+뒤쪽 물결  2 막지느러미만  3 물고기·장어 몸통/꼬리 물결  4 해파리 우산 수축  5 기존 뼈대 애니메이션 재사용  0 취소')
    from creature_design import design
    _,reason,notes,suggested,suggested_period,degrees=design(creature)
    for note in notes:app.write(note)
    basis='저장된 움직임 설명' if notes else ('원본 에셋의 재생 가능한 클립' if suggested=='5' else '기존 동작이 없어 만든 형태별 후보')
    app.write(f'{basis}에 따른 추천 {suggested}번 · {reason}')
    choice=app.ask(f'형태에 맞는 유영 번호 (Enter=추천 {suggested}, 0=취소):') or suggested
    if choice in {'','0'}:return
    modes={'1':'fins_tail','2':'fins_only','3':'body_wave','4':'bell_pulse','5':'existing'}
    if choice not in modes:raise ValueError('표시된 유영 번호를 선택하세요.')
    animation=None;default_period=suggested_period if choice==suggested else 4
    if choice=='5':
        clips=[a for a in creature.checked()['metadata']['animations'] if a['duration']>0]
        for i,a in enumerate(clips,1):app.write(f'{i}. {a["name"]} / {a["duration"]:.3f}초')
        if not clips:raise ValueError('길이가 있는 기존 클립이 없습니다. 새 유영 후보를 선택하세요.')
        swimming=[i for i,clip in enumerate(clips,1) if 'swim' in clip['name'].lower()
                  and not any(word in clip['name'].lower() for word in ('turn','end','start'))]
        if swimming:app.write('이름상 연속 유영 후보: '+', '.join(str(i) for i in swimming)+'번. 재생과 루프는 다음 검사에서 확인합니다.')
        value=app.ask('재사용할 클립 번호 (Enter=취소):')
        if not value:return
        if not value.isdigit() or not 1<=int(value)<=len(clips):raise ValueError('클립 목록 번호를 선택하세요.')
        animation=clips[int(value)-1]['name']
        default_period=max(1,min(20,round(clips[int(value)-1]['duration']*24)/24))
    front=app.ask('진행 방향을 정면으로 본 그림 번호1~6 (해파리는 추진 방향, Enter=취소):')
    if not front:return
    up=app.ask('위쪽에서 본 그림 번호1~6 (Enter=취소):')
    if not up:return
    if front not in VIEWS or up not in VIEWS:raise ValueError('그림 번호1~6을 선택하세요.')
    period=float(app.ask(f'유영 한 주기 초 (Enter={default_period:g}초):') or default_period)
    settings={'front':VIEWS[front],'up':VIEWS[up],'motion':modes[choice],'period':period,
        'fin_degrees':degrees if choice==suggested else 12,'tail_degrees':4 if choice=='1' else 0,'fin_start':.3,'shell_start':.55,
        'path_radius':2,'path_seconds':period*max(6,math.ceil(8/period))}
    settings['travel_profile']=settings['motion']
    if animation:settings['animation_name']=animation
    else:
        rhythm='short_pulse' if choice=='4' else 'steady'
        if notes and choice==suggested:
            rhythm='slow_sweep' if '날개' in ''.join(notes) else 'stroke_glide'
        settings['rhythm']=rhythm
        app.write('제자리 유영 리듬: '+{'short_pulse':'빠른 수축 뒤 긴 이완','slow_sweep':'날개가 천천히 펼쳐지는 물결','stroke_glide':'추진 뒤 활주','steady':'연속 물결'}[rhythm])

    validate_settings(settings)
    app.write('원본·기존 리그는 유지하고 별도 사본을 만듭니다. 새 리그는 공간 가중치 후보이며 부위 경계/최종 품질은 직접 확인합니다. 기존 클립은 뼈대·가중치를 유지합니다.')
    actor=approved(app,'이 유영 방식으로 제자리 유영과 공간 이동 후보를 1회 준비할까요? 유료 호출/자동 재시도 없음.')
    if not actor:return
    job=prepare(creature,'rig',actor,settings);result=run(job,progress=app.write)
    if technical_ready(result):
        from confirmed_assets import save
        data=creature.checked()
        data['selected_motion_job']=job.name
        save(creature.path,data)
    app.write('후보 준비 완료. 다음1에서 결과를 확인·채택하세요.' if technical_ready(result) else '검사 보완 필요. 자동 재시도하지 않습니다.')
    show_local(job/'result/유영_미리보기.html')
