"""확정 모델은 컨셉/이미지/리메시 단계를 거치지 않고 재질·유영을 준비한다."""
import json
from pathlib import Path

from confirmed_assets import (ConfirmedCreature, PATTERNS, default_proposals, propose_bindings,
                              propose_looks, validate_looks, linked_movement, chosen_mesh)
from confirmed_delivery import checked_export, export_confirmed
from asset_layout import confirmed_sources
from creature_design import design, color_label


def approved(app, action):
    if app.ask(action+' 계속하려면 "확인" (Enter=취소):')!='확인':return None
    if app.actor_name:
        app.write('확인자: '+app.actor_name)
        return app.actor_name
    actor,_=app.human(action)
    return actor


def regions_menu(app,creature):
    from region_materials import checked_regions,approve_regions
    from rig_console import show_local
    from confirmed_assets import safe_file
    regions=checked_regions(creature,False)
    if regions is None:raise ValueError('이 생물의 부위 마스크 후보가 없습니다.')
    page=safe_file(creature.folder,regions['review_html']);app.write('경계 확인: '+str(page));show_local(page)
    actor=approved(app,'흰색이 등껍질, 검정이 살·막인 경계가 맞나요? 이 경계를 확인·저장할까요?')
    if actor:approve_regions(creature,actor)


def guided_step(creature, *, design_first=False):
    """기존 설정과 별도 리깅 결과를 함께 읽어 다음 미완료 단계 하나만 정한다."""
    from rigging import latest,technical_ready
    from confirmed_assets import safe_file,digest
    from region_materials import checked_regions
    data=creature.checked()
    try:chosen_mesh(data)
    except ValueError:return 'mesh','대상 메시 선택'
    if not data['bindings']:return 'bindings','맵 연결'
    if design_first:
        from paint_regions import identity
        if data.get('part_masks',{}).get('target')!=identity(data):return 'parts','localhost 부위 경계 확인·칠하기'
    if design_first and data.get('visual_selection')!={'looks':data['looks'],'bindings':data['bindings'],'mesh_index':data.get('mesh_index')}:return 'looks','생물별 무늬4종 비교·수정·채택'
    if len(data['looks'])!=4:return 'looks','추가 무늬4종 선택·저장'
    candidate=latest(creature,'rig')
    if data.get('surface_regions'):
        regions=checked_regions(creature,False)
        if not regions.get('approved_by'):return 'regions','등껍질·살 경계 확인'
    if design_first and candidate and not data.get('selected_motion_job'):
        return 'rig_prepare','저장된 움직임·기존 클립 확인 및 유영 선택'
    if candidate is None:return 'rig_prepare','형태별 유영 선택·리깅 준비'
    job,req,result=candidate
    if not technical_ready(result):return 'rig_problem','리깅 검사 보완'
    if data.get('fresh_motion_review') or not (job/'review.json').exists():return 'rig_review','저장된 유영 후보 확인·채택'
    review=json.loads(safe_file(job,'review.json').read_text())
    if not review.get('actor') or review.get('execution_sha256')!=digest(job/'execution.json'):
        raise ValueError('현재 리깅 결과와 후보 채택 기록이 다릅니다. 결과를 다시 확인하세요.')
    from confirmed_preview import current_preview
    if not current_preview(creature,job):return 'rig_preview','무늬4종 비교 이미지 자동 제작'
    from rig_delivery_status import current_rig_zip
    if current_rig_zip(creature,job):return 'rig_done','전달 준비 완료 — ZIP 위치 보기'
    return 'rig_export','리깅·무늬·자동 이동 ZIP 확인·생성'


def advance(app,creature, *, design_first=False):
    action,label=guided_step(creature,design_first=design_first)
    app.write('다음 단계: '+label)
    if action=='mesh':mesh_menu(app,creature)
    elif action=='bindings':bindings_menu(app,creature)
    elif action=='parts':
        from paint_regions import edit
        edit(app,creature)
    elif action=='regions':regions_menu(app,creature)
    elif action=='looks':
        from design_review import review
        review(app,creature)
    elif action=='swim':swim_menu(app,creature)
    elif action=='legacy_export':export_menu(app,creature)
    elif action=='rig_review':
        from rig_console import review_menu
        review_menu(app,creature)
    elif action in ('rig_export','rig_done'):
        from rig_console import export_menu as rig_export_menu
        rig_export_menu(app,creature)
    elif action=='rig_prepare':
        from rig_console import prepare_menu
        prepare_menu(app,creature)
    elif action=='rig_preview':
        from rigging import latest
        from confirmed_preview import render_previews
        actor=approved(app,'저장한 4종 무늬를 로컬 Blender로 비교 이미지8장 만들까요? 원본 유지·유료 호출 없음.')
        if actor:
            render_previews(creature,latest(creature,'rig')[0],progress=app.write)
            from rig_console import show_local
            pointer=json.loads((creature.folder/'비교후보/현재_머티리얼.json').read_text())
            show_local(creature.folder/pointer['folder']/'비교.html')
    else:raise ValueError('리깅 기술 검사 보완이 남았습니다. 6번에서 결과를 확인하세요. 이전 유영 방식으로 우회하지 않습니다.')


def bindings_menu(app,creature):
    data=creature.checked();bindings=data['bindings'] or propose_bindings(data)
    if not bindings:raise ValueError('사용할 메시를 먼저 선택하세요. 원본은 그대로 둡니다.')
    pngs=[n for n in data['files'] if n.lower().endswith('.png')]
    app.write('원본의 PNG 역할을 연결합니다. 합본 채널·발광/투명 마스크를 추정해 생성하지 않습니다.')
    roles=[('base','색상'),('emission','발광'),('opacity','불투명도'),('roughness','거칠기'),('metallic','금속성')]
    known_channels={i for i,b in enumerate(bindings) if data['bindings'] and b['opacity']}
    while True:
        for i,b in enumerate(bindings,1):
            app.write(str(i)+'. '+b['slot'])
            for role,label in roles:app.write('  '+label+': '+(b[role] or '없음'))
        app.write('거칠기 맵 없음=0.25, 금속성 없음=0. Normal 맵은 방향 미확인으로 연결하지 않습니다.')
        app.write('1 이 연결 확인·저장  2 필요한 연결만 수정  0 취소')
        choice=app.ask('선택:')
        if choice=='0' or not choice:return
        if choice=='1':
            for i,b in enumerate(bindings):
                if b['opacity'] and i not in known_channels:
                    channel=app.ask(b['slot']+' 불투명도 채널 R/G/B/A (필수, 모르면 Enter=취소):').upper()
                    if channel not in {'R','G','B','A'}:return
                    b['opacity_channel']=channel;known_channels.add(i)
            actor=approved(app,'표시된 슬롯·맵 역할과 불투명도 채널을 저장할까요?')
            if actor:creature.approve('bindings',bindings,actor)
            return
        if choice!='2':raise ValueError('표시된 번호를 선택하세요.')
        index=app.ask('수정할 슬롯 목록 번호:')
        if not index.isdigit() or not 1<=int(index)<=len(bindings):raise ValueError('슬롯 목록 번호를 입력하세요.')
        b=bindings[int(index)-1]
        app.write('1 색상  2 발광  3 불투명도  4 거칠기  5 금속성')
        role=app.ask('수정할 맵 역할 번호:')
        if not role.isdigit() or not 1<=int(role)<=5:raise ValueError('맵 역할 번호를 입력하세요.')
        key=roles[int(role)-1][0]
        for i,name in enumerate(pngs,1):app.write(f'{i}. {name}')
        value=app.ask('사용할 PNG 번호 (0=없음, Enter=변경 취소):')
        if not value:continue
        if value=='0':b[key]=None
        elif value.isdigit() and 1<=int(value)<=len(pngs):b[key]=pngs[int(value)-1]
        else:raise ValueError('표시된 PNG 번호를 입력하세요.')
        if key=='opacity':known_channels.discard(int(index)-1)


def looks_menu(app,creature):
    app.write('추가 무늬만 제작합니다. 원본 형태/UV와 기존 재질은 유지합니다.')
    app.write('이번 경로는 코드로 계산하는 무늬입니다. 새 AI 이미지 텍스처 생성·컨셉 무늬 복원은 아닙니다.')
    app.write('1 구독 AI에 네 무늬 제안 요청  2 저장된 무늬 후보 보기  3 JSON 직접 입력  5 등껍질·살 분리 확인  0 돌아가기')
    choice=app.ask('선택:')
    if choice=='0' or not choice:return
    if choice=='5':
        return regions_menu(app,creature)
    if choice=='1':
        client=app.subscription_client
        if client is None or not client.credentials.registered:
            app.subscription_settings();client=app.subscription_client
        if client is None or not client.credentials.registered:raise ValueError('구독 로그인 후 다시 선택하세요.')
        request=app.ask('원하는 무늬/색의 방향 (빈 입력=취소):')
        if not request:return
        app.write('전송: 입력한 글·개체 식별자·메시/슬롯 기본 수치. FBX/PNG/기존 작업 대화/키는 보내지 않습니다. 구독 대화 1회·자동 재시도 0회.')
        if app.ask('이 범위로 요청하려면 "확인":')!='확인':return
        looks,reply=propose_looks(creature,client,request);app.write(reply)
    elif choice=='2':looks=json.loads(json.dumps(creature.checked()['looks'])) or default_proposals()
    elif choice=='3':looks=validate_looks(json.loads(app.ask('무늬 JSON 배열:')))
    else:raise ValueError('표시된 번호를 선택하세요.')
    while True:
        for i,look in enumerate(looks,1):app.write(f'{i}. {look["name"]}: {color_label(look["color"])} {PATTERNS[look["pattern"]]} / {look["color"]} / 크기 {look["scale"]} / 강도 {look["strength"]}')
        app.write('1 저장 확인  2 한 무늬 수정  0 취소')
        choice=app.ask('선택:')
        if choice=='0' or not choice:return
        if choice=='1':
            actor=approved(app,f'위 추가 무늬 {len(looks)}종을 새 설정으로 저장할까요? 기존 승인 이력은 보존합니다.')
            if actor:creature.approve('looks',looks,actor)
            return
        if choice=='2':
            index=app.ask('수정할 무늬 목록 번호:')
            if not index.isdigit() or not 1<=int(index)<=len(looks):raise ValueError('무늬 목록 번호를 입력하세요.')
            item=looks[int(index)-1]
            value=app.ask('무늬 종류 spots/cells/rays/waves (Enter=유지):')
            if value:item['pattern']=value
            value=app.ask('색상 #RRGGBB (Enter=유지):')
            if value:item['color']=value
            value=app.ask('크기 1~40 (Enter=유지):')
            if value:item['scale']=float(value)
            value=app.ask('강도 0.05~1 (Enter=유지):')
            if value:item['strength']=float(value)
            validate_looks(looks)


def swim_menu(app,creature):
    data=creature.checked();meta=data['metadata']
    app.write(f'관측: 뼈대 {meta["bones"]}개 / 스킨 {meta["skins"]}개. FBX 애니메이션 묶음의 존재만으로 유영 완료로 판단하지 않습니다.')
    for a in meta['animations']:app.write(f'{a["name"]}: 기록된 길이 {a["duration"]:.3f}초 (재생 품질 미검증)')
    if data['agent_links']:app.write('이전 Agent 작업의 움직임 설명은 참고 자료입니다. 실제 애니메이션으로 변환 완료된 것이 아닙니다.')
    for item in linked_movement(creature):app.write(item['text'])
    app.write('1 셰이더 물결 유영 후보  2 기존 UE 애니메이션 연결  3 이번 ZIP은 재질만  4 Blender 리깅·유영·자동 이동 준비  0 돌아가기')
    choice=app.ask('선택:')
    if choice=='0' or not choice:return
    if choice=='4':
        from rig_console import menu
        return menu(app,creature)
    if choice=='1':
        app.write('뼈대/UV/정점 원본은 바꾸지 않고 화면에서 부위별 진폭을 달리해 흔듭니다. 리깅·촉수별 관절 애니메이션은 아닙니다.')
        app.write('FBX 참고 범위 (실제 적용은 UE 메시 bounds 사용): '+json.dumps(chosen_mesh(data),ensure_ascii=False))
        axis=app.ask('파동이 진행하는 UE 메시 로컬 축 X/Y/Z (임포트 후 방향을 보고 직접 선택):').upper()
        anchor=app.ask('고정할 끝 min 또는 max (해당 축의 좌표 최소/최대):').lower()
        amplitude=app.ask('최대 진폭 / 몸 최대 길이 비율 0.001~0.08 (Enter=제안 0.02):')
        frequency=app.ask('반복 빈도 Hz 0.05~2 (Enter=제안 0.3):')
        cycles=app.ask('몸 길이당 파동 수 0.25~4 (Enter=제안 1):')
        swim={'mode':'shader','axis':axis,'anchor':anchor,'amplitude':float(amplitude or '.02'),
              'frequency':float(frequency or '.3'),'cycles':float(cycles or '1')}
    elif choice=='2':
        swim={'mode':'existing_animation','asset':app.ask('팀 UE에서 확인한 AnimationSequence /Game/ 전체 경로:')}
        app.write('실제 UE에서 길이>0·동일 Skeleton을 확인하고 연결합니다. 기존 Animation Blueprint를 단일 재생으로 바꾸므로 테스트 Actor부터 사용하세요.')
    elif choice=='3':swim={'mode':'none'}
    else:raise ValueError('표시된 번호를 선택하세요.')
    app.write(json.dumps(swim,ensure_ascii=False))
    actor=approved(app,'이 유영 방식을 후보로 저장할까요? 실제 UE 적용·품질은 아직 미검증입니다.')
    if actor:creature.approve('swim',swim,actor)


def export_menu(app,creature):
    data=creature.checked()
    if not data['bindings'] or not data['looks'] or data['swim'] is None:
        raise ValueError('먼저 맵 연결·추가 무늬·유영 방식(재질만 포함)을 확인하세요.')
    app.write('원본 PNG와 새 재질/유영 코드·설정을 ZIP에 담습니다. 이미 배치된 FBX는 중복 복사하지 않습니다. 원본/씬 수정·유료 호출 없음.')
    actor=approved(app,'이 설정으로 언리얼 전달 ZIP을 준비할까요?')
    if actor:
        path=export_confirmed(creature,actor)
        app.write('전달 ZIP: '+str(path))
        app.write('실제 UE 컴파일·화면·유영 품질은 팀 확인이 필요합니다. ZIP 안 사용법.md를 함께 전달하세요.')


def guided_run(app,creature):
    # 성공한 단계만 이어간다. 취소·무변경·완료는 메뉴로 복귀한다.
    seen=set()
    while True:
        step,_=guided_step(creature,design_first=True)
        from rigging import latest
        has_views=step=='rig_prepare' and latest(creature,'inspect') is not None
        token=(step,has_views)
        if token in seen:return
        seen.add(token)
        advance(app,creature,design_first=True)
        if step in {'rig_export','rig_done'}:return


def creature_menu(app,creature, *, design_first=False):
    while True:
        reading_status=True
        try:
            data=creature.checked()
            action,next_step=guided_step(creature,design_first=design_first)
            app.write(f'\n확정 생물: {data["id"]} / 다음: {next_step}')
            app.write('원본: '+data['source'])
            app.write('출처: '+('Agent 제작 기록 연결됨: '+', '.join(x['work'] for x in data['agent_links']) if data['agent_links'] else '외부 에셋 또는 이전 Agent 기록 미확인'))
            swim_status={'rig_done':'리깅·무늬·자동 이동 ZIP 준비 완료','rig_review':'리깅 후보 확인 대기','rig_export':'리깅 후보 채택됨',
                         'rig_prepare':'리깅 준비 전','rig_problem':'리깅 보완 필요'}.get(action,
                         data['swim'] or ('리깅 후보 있음' if data.get('surface_regions') else '선택 전'))
            app.write(f'저장한 추가 무늬 {len(data["looks"])}종 / 유영 {swim_status}')
            app.write('1번으로 맵·부위 편집·무늬4종·형태별 유영·후보 확인·비교 이미지·경량 ZIP을 이어갑니다. 상세 설정은6번입니다.')
            app.write('1 다음 단계  2 무늬 추가·변경  3 기존 유영 설정  4 맵 연결  5 전달 ZIP  6 리깅 상세  7 용량 관리  8 부위 편집  0 목록')
            if len(data['metadata']['meshes'])>1:app.write('대상: 사용할 메시 변경 (맵/유영은 다시 확인)')
            reading_status=False
            choice=app.ask('선택:')
            if choice=='0' or not choice:return
            if choice=='1':
                if design_first:guided_run(app,creature)
                else:advance(app,creature)
            elif choice=='2':
                from design_review import review
                review(app,creature)
            elif choice=='3':swim_menu(app,creature)
            elif choice=='4':bindings_menu(app,creature)
            elif choice=='대상':mesh_menu(app,creature)
            elif choice=='8':
                from paint_regions import edit
                edit(app,creature)
            elif choice=='7':
                from confirmed_storage import storage_menu
                storage_menu(app,creature)
            elif choice=='6':
                from rig_console import menu
                menu(app,creature)
            elif choice=='5':advance(app,creature,design_first=design_first)
            else:app.write('표시된 번호를 선택하세요.')
        except (ValueError,OSError,RuntimeError,KeyError) as error:
            app.write('이 단계는 완료되지 않았습니다: '+str(error)+' 자동 재시도하지 않습니다.')
            if reading_status:return


def mesh_menu(app,creature):
    data=creature.checked()
    app.write('FBX에 여러 메시가 있습니다. UE Actor의 사용할 메시 부분을 직접 선택하세요. 자동 병합/삭제하지 않습니다.')
    for i,m in enumerate(data['metadata']['meshes'],1):
        app.write(f'{i}. {m["name"]} / 면 {m["faces"]} / UV {m["uv_sets"]} / 슬롯 {", ".join(m["slots"])}')
    choice=app.ask('대상 메시 목록 번호 (Enter=취소):')
    if not choice:return
    if not choice.isdigit() or not 1<=int(choice)<=len(data['metadata']['meshes']):raise ValueError('목록의 메시 번호를 입력하세요.')
    actor=approved(app,'이 메시의 슬롯을 대상으로 사용할까요? 메시를 바꾸면 맵/유영 설정을 다시 확인합니다.')
    if actor:creature.approve('mesh_index',int(choice)-1,actor)


def confirmed_menu(app):
    while True:
        folders=confirmed_sources(app.root)
        app.write('\n확정 생물 — 맵 연결 → 부위 편집 → 추가 무늬 → 유영 선택 → 언리얼 ZIP')
        for i,p in enumerate(folders,1):
            registered=(app.root/'확정생물'/p.name/'등록.json').exists()
            app.write(f'{i}. {p.name} / {"등록됨" if registered else "원본 검사·등록 전"}')
        app.write('0 돌아가기 / 이름: 작업자 이름 변경. 확정생물/<생물>/원본에 FBX와 텍스처를 두면 목록에 나타납니다.')
        choice=app.ask('생물 번호:')
        if choice=='0' or not choice:return
        if choice=='이름':
            app.operator_settings();continue
        try:
            if not choice.isdigit() or not 1<=int(choice)<=len(folders):raise ValueError('생물 목록의 번호를 선택하세요.')
            folder=folders[int(choice)-1];creature=ConfirmedCreature(app.root,folder.name)
            if not creature.path.exists():app.write('FBX/슬롯/애니메이션 길이를 로컬에서 읽고 원본 해시를 등록합니다. 외부 전송/비용/원본 수정 없음.')
            creature.register(folder/'원본')
            creature_menu(app,creature,design_first=True)
        except (ValueError,OSError,RuntimeError) as error:app.write('진행하지 못했습니다: '+str(error))
