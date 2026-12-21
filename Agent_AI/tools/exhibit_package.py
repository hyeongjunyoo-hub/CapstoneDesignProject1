"""Projector-wall motion defaults and the runtime files that ship with the eight exhibits."""
import html
import json
import math
from pathlib import Path

from confirmed_assets import digest

TEMPLATES = Path(__file__).resolve().parents[1] / 'unreal_templates'
PLUGIN = TEMPLATES / 'CreatureExhibitMotion'


def preset(creature_id):
    profiles = json.loads((TEMPLATES / 'exhibit_presets.json').read_text())
    return profiles.get(creature_id)


def plugin_files():
    files = [PLUGIN / 'CreatureExhibitMotion.uplugin', *sorted((PLUGIN / 'Source').rglob('*'))]
    sources = {f'Plugins/{PLUGIN.name}/{path.relative_to(PLUGIN).as_posix()}': path
               for path in files if path.is_file() and path.name != '.DS_Store'}
    sources['apply_existing_motion.py'] = TEMPLATES / 'apply_existing_motion.py'
    return sources


def signature(settings):
    return {'settings': settings, 'guide': digest(Path(__file__)),
            'files': {name: digest(path) for name, path in plugin_files().items()}}


def instructions(settings):
    return [
        'ZIP 전체를 풉니다. 프로젝트당 한 번, 에디터를 닫고 Plugins/CreatureExhibitMotion을 .uproject 옆 Plugins 안에 놓으세요. 프로젝트에 같은 버전이 있으면 그대로 사용합니다. Windows에서는 UE 5.8용 Visual Studio C++ 도구와 Windows SDK가 필요합니다. 프로젝트를 열어 모듈을 빌드하고 Python Editor Script Plugin을 활성화하세요.',
        '블루프린트 전용 프로젝트에서 자동 빌드가 안 되면 UE 설치 폴더의 Engine/Build/BatchFiles/RunUAT.bat BuildPlugin -Plugin="압축해제한 전체경로/Plugins/CreatureExhibitMotion/CreatureExhibitMotion.uplugin" -Package="비어있는 별도 출력 폴더" -TargetPlatforms=Win64 로 빌드한 뒤 출력 폴더의 Binaries, Source, .uplugin 등을 프로젝트의 Plugins/CreatureExhibitMotion 안에 함께 둡니다.',
        'CDP_Level_DeepSea_3Wall_Test 또는 실제 전시 레벨에서 Execute Python Script로 rigged_swim_builder.py를 실행합니다. 새 생물에 자체 이동 컴포넌트가 생깁니다. 같은 액터를 구형 AutoTravel 시퀀스가 동시에 움직이고 있으면 그 시퀀스의 Auto Play를 끄세요.',
        '생물 → ExhibitMotion → 디테일에서 Swim Rate는 몸동작 배속, Travel Rate는 경로 배속입니다. 1은 기본 속도, 0은 각 동작의 정지입니다. Loop Seconds는 경로 한 주기의 초입니다. Play 중 시험한 값을 유지하려면 정지 후 편집 상태에서도 입력하고 레벨을 저장하세요.',
        'Path Shape는 순환, 8자, 상하 왕복, 바닥 보행 중 선택합니다. Wall Width Cm과 Wall Height Cm은 벽에서 보이는 생물 중심의 전체 이동 폭입니다. Wall Center Cm은 전면 중앙이 0, 왼쪽은 음수, 오른쪽은 양수입니다. Wall Mid Height Cm은 화면 중앙을 기준으로 합니다. View Distance Cm은 관객과의 거리, Depth Swing Cm은 앞뒤로 오가는 깊이입니다.',
        'Projection Rig에 현재 레벨의 NDC_DeepSea_3Wall 인스턴스가 지정됐는지 확인하세요. 전면 320×240cm, 양옆 355×240cm인 팀 설정에서 측면 350cm씩을 사용합니다. Preview Start로 시작 위치를 확인하고 Play로 세 뷰포트를 확인하세요. 바닥 보행의 실제 높이는 월드 고정 충돌 지형을 따릅니다.',
        '기존 생물 한 마리에 Exhibit Travel을 추가한 뒤 해당 생물을 선택하고 apply_existing_motion.py를 실행하면 그 생물의 기본 경로만 적용됩니다. 기존 이동 시퀀스 또는 BP 위치 이동은 끄세요. 손전등·재질 연결은 기존 블루프린트에서 관리합니다.'
    ]


def wall_summary(p):
    return (f"벽 기준 가로 {p['wall_width_cm']:g}cm · "
            f"상하 {p['wall_height_cm']:g}cm · 기본 주기 {p['loop_seconds']:.1f}초")


def projected_point(p, phase):
    # The width endpoints are points along the three flat screens. Between them the
    # creature follows a continuous angular sweep around the nDisplay viewpoint.
    def angle(u):
        return math.atan2(max(-160, min(160, u)), 100 - max(0, abs(u)-160))
    bob = p['path_shape'] == 'VERTICAL_BOB'
    half = 0 if bob else min(510, max(0, p['wall_width_cm']/2))
    center = max(-510+half, min(510-half, p['wall_center_cm']))
    left, right = angle(center-half), angle(center+half)
    t = phase*math.tau
    theta = (right+left)/2 + (right-left)/2*math.sin(t)
    sn, cs = math.sin(theta), math.cos(theta)
    wall = 1/max(cs/100, abs(sn)/160)
    x = wall*sn if cs/100 >= abs(sn)/160 else math.copysign(160+100-wall*cs, sn)
    h = max(0,min(120,p['wall_height_cm']/2))
    mid = max(-120+h, min(120-h,p['wall_mid_height_cm']))
    return x, mid+h*math.sin(t if bob else 2*t)


def wall_strip(p):
    points = [projected_point(p, i/192) for i in range(193)]
    coords = [(510+x, 120-z) for x,z in points]
    path = ' '.join(f'{x:.2f},{y:.2f}' for x,y in coords)
    xs = ';'.join(f'{x:.2f}' for x,_ in coords)
    ys = ';'.join(f'{y:.2f}' for _,y in coords)
    duration = f"{p['loop_seconds']:.5f}s"
    note = ' · 보행 높이는 현장 지형을 따름' if p['path_shape']=='FLOOR_CRAWL' else ''
    return (f'<p>{html.escape(wall_summary(p))} (생물 중심 기준{note})</p>'
            '<svg viewBox="0 0 1020 240" role="img" aria-label="3면에 투영되는 기본 이동 경로" style="width:100%;background:#192634">'
            '<path d="M350 0V240 M670 0V240" stroke="#718293"/>'
            '<g fill="#e0ebf4" text-anchor="middle" font-size="20"><text x="175" y="28">왼쪽</text><text x="510" y="28">전면</text><text x="845" y="28">오른쪽</text></g>'
            f'<polyline points="{path}" stroke="#78e1d6" fill="none" stroke-width="3"/>'
            f'<circle cx="{coords[0][0]:.2f}" cy="{coords[0][1]:.2f}" r="7" fill="white">'
            f'<animate attributeName="cx" values="{xs}" dur="{duration}" repeatCount="indefinite"/>'
            f'<animate attributeName="cy" values="{ys}" dur="{duration}" repeatCount="indefinite"/></circle></svg>')
