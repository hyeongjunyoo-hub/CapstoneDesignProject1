"""Resolve anatomy art only for the exact source, rig and reviewed material inputs."""
import json
from pathlib import Path
from confirmed_assets import digest, safe_file


def design_inputs(data, job):
    return {'rig': digest(job/'result/rigged.fbx'), **{k:data.get(k) for k in
            ('id','files','mesh_index','bindings','looks','regional_styles','part_masks','surface_regions')}}


def authored(creature, data, job):
    root = creature.folder/'부위/형태별_머테리얼'
    manifest = root/'design.json'
    if not manifest.exists():
        return None
    design = json.loads(manifest.read_text())
    if design['inputs'] != design_inputs(data, job):
        return None
    for name, expected in design['files'].items():
        if digest(safe_file(root,name)) != expected:
            raise ValueError('부위별 제작 자료가 변경되었습니다: '+name)
    motion_root = root.parent/'동적_유영'
    motion_record = motion_root/'motion.json'
    if motion_record.is_file():
        motion = json.loads(motion_record.read_text())
        if motion['design_sha256'] == digest(manifest):
            for name in ('rigged.fbx', 'pose.png', 'travel.png', 'route.json', 'check.json'):
                if digest(safe_file(motion_root, name)) != motion['files'][name]:
                    raise ValueError('동적 유영 자료가 변경되었습니다: '+name)
            if 'route_default' in motion:
                from exhibit_routes import measure
                route = json.loads((motion_root/'route.json').read_text())
                if (len(route) != round(24*motion['settings']['path_seconds'])+1
                        or measure(route) != motion['route_default']):
                    raise ValueError('저장한 이동 범위와 전달 경로가 다릅니다.')
            design['dynamic_motion'] = motion
    return root, design


def delivery_art(creature, data, job):
    from rig_material_preview import preview_files
    art=authored(creature,data,job)
    if not art:
        return None,preview_files(creature,data)
    root,design=art
    return art,{name:root/name for name in design['files'] if name.startswith('무늬4종_비교/')}


def team_guide(data, design):
    import html
    from abyss_art import LABELS
    def picture(path,caption):
        return f'<figure><img src="{html.escape(path)}" alt="{html.escape(caption)}"><figcaption>{html.escape(caption)}</figcaption></figure>'
    palette=['#fd9e53','#42ccb4','#ae82fa','#f9d754','#f4677d','#58a2f5','#f09ad6']
    legend=' '.join('<span><i style="background:'+color+'"></i>'+html.escape(name)+'</span>' for color,name in zip(palette,design['names']))
    cards=[]
    for look in data['looks']:
        name=look['name']
        views=''.join(picture(f'무늬4종_비교/{name}_{mode}.png',label) for mode,label in [('opaque','기본 각도'),('alternate','다른 각도')])
        cards.append('<article><h3>'+html.escape(LABELS.get(name,name))+' · '+html.escape(name)+'</h3><section>'+views+'</section></article>')
    body='<h1>'+html.escape(data['id'])+'</h1><h2>부위 구분</h2><p>'+legend+'</p><section>'+picture('무늬4종_비교/regions_1.png','기본 각도')+picture('무늬4종_비교/regions_2.png','다른 각도')+'</section>'
    body+='<h2>머테리얼 4종</h2><p>전달 FBX의 무늬 좌표와 PNG를 사용한 색상 비교입니다. 전시 조명과 투명도는 언리얼에서 확인하세요.</p>'+''.join(cards)
    body+='<h2>유영</h2><section>'+picture('Motion/pose.png','제자리 유영 · 동작 검토')+picture('Motion/travel.png','공간 이동 · 경로 검토')+'</section>'
    dynamic = design.get('dynamic_motion', {})
    route_info = dynamic.get('route_default')
    import exhibit_package
    exhibit = exhibit_package.preset(data['id']) if dynamic else None
    if exhibit:
        body = body.replace('공간 이동 · 경로 검토','기존 공간 이동 동작 참고')
        body += '<h2>전시 3면의 이동 범위</h2>' + exhibit_package.wall_strip(exhibit)
    elif route_info:
        x,y,z = route_info['span_cm']
        body += f'<p>기본 이동 폭 X {x:g}cm · Y {y:g}cm · Z {z:g}cm / 한 바퀴 {route_info["path_seconds"]:.2f}초. 생물 중심 기준입니다.</p>'
    if dynamic.get('settings',{}).get('ground_crawl'):
        body = body.replace('제자리 유영 · 동작 검토','제자리 보행 · 발 디딤').replace('공간 이동 · 경로 검토','바닥을 따라 이동')
    swim_gallery = '무늬4종_비교/무늬별_유영.html'
    if swim_gallery in design.get('files', {}):
        body += f'<p><a style="color:#a7deff" href="{swim_gallery}">무늬를 바꿔 가며 유영 보기</a></p>'
    instructions=[
        'ZIP 전체를 풀고 Windows UE 5.8.3에서 Python Editor Script Plugin과 Sequencer Scripting을 활성화하세요.',
        '대상 레벨에서 Actor 선택을 해제한 뒤 Execute Python Script로 rigged_swim_builder.py를 한 번 실행하세요. 새 생물에 첫 번째 비교용 무늬가 적용됩니다.',
        '무늬를 바꾸려면 새 SkeletalMeshComponent의 Materials에서 같은 디자인의 MI_LookDev_…_S0, S1 등을 슬롯 번호에 맞춰 넣으세요. 각 인스턴스의 PatternStrength로 무늬 농도를 조절합니다.',
        '전시용 MI_…_S번호는 Reveal로 드러남을 제어합니다. 팀 블루프린트의 드러남 값을 해당 파라미터에 연결하세요. 부위별로 별도 블루프린트를 만들 필요는 없습니다.',
        '이 ZIP의 새 Skeletal Mesh를 사용하세요. 원래 UV와 슬롯에 부위 무늬용 UV 한 벌을 더했습니다. 이전 메시에는 이 좌표가 없습니다.',
        '레벨을 저장하고 Play로 확인하세요. 이동 경로와 시간은 생성된 LS_AutoSwim에서, 제자리 유영 속도는 SkeletalMeshComponent의 애니메이션 재생 속도에서 조절하세요.'
    ]
    if dynamic.get('settings',{}).get('ground_crawl'):
        instructions.append('보행 경로는 실행한 레벨의 고정 지형 충돌 높이를 읽습니다. 평평한 경로가 필요하면 중심 Z에 바닥을 배치하세요. 지형을 옮겼을 때는 경로도 다시 만들어 주세요.')
    if exhibit:
        instructions = exhibit_package.instructions(exhibit) + instructions[2:5]
    body+='<h2>언리얼 실행</h2><ol>'+''.join('<li>'+html.escape(s)+'</li>' for s in instructions)+'</ol>'
    style='body{max-width:980px;margin:auto;padding:24px;background:#111924;color:#e6eff8;font:16px/1.55 system-ui}section{display:grid;grid-template-columns:1fr 1fr;gap:12px}figure{margin:0}img{width:100%;display:block}i{display:inline-block;width:13px;height:13px;margin-right:5px;border-radius:3px}span{display:inline-block;margin-right:16px}li{margin:8px 0}h2{margin-top:2em}figcaption{color:#bbc9d7}@media(max-width:560px){section{grid-template-columns:1fr}}'
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+html.escape(data['id'])+'</title><style>'+style+'</style>'+body+'</html>',
            '\n\n'.join(str(i)+'. '+s for i,s in enumerate(instructions,1))+'\n')
