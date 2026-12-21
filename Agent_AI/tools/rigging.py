"""로컬 리깅 후보: 원본 지문 → 시각 방향 확인 → 단일 실행 → 검토 → 전달.

기존 확정 FBX/제작 상태를 교체하지 않는다. 실행 중인 Python은 Blender의
고정 worker만 호출하며 AI가 반환한 코드를 실행하지 않는다.
"""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from blender_prepare import find_blender, isolated_environment
from confirmed_assets import digest, inventory, safe_file, save, chosen_mesh
from pipeline import timestamp
from storage import snapshot_copy

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / 'blender_tools/rig_worker.py'
VIEWS = {'1': '+X', '2': '-X', '3': '+Y', '4': '-Y', '5': '+Z', '6': '-Z'}


def clip_name_matches(imported,source):
    return imported==source or imported.endswith('|'+source) or imported.endswith('|'+source+'|Base Layer')


def validate_settings(value):
    keys = {'front', 'up', 'motion', 'period', 'fin_degrees', 'tail_degrees',
            'fin_start', 'shell_start', 'path_radius', 'path_seconds'}
    if not isinstance(value, dict) or set(value)-{'animation_name','rhythm','travel_profile','membrane_profile'} != keys:
        raise ValueError('리깅 설정 항목이 다릅니다.')
    if 'membrane_profile' in value and (value['motion']!='fins_only' or value['membrane_profile'] not in ('paired_lobes','wing')):
        raise ValueError('막 형태와 유영 방식이 다릅니다.')
    if 'travel_profile' in value and value['travel_profile']!=value['motion']:
        raise ValueError('유영 방식과 이동 경로의 연결이 다릅니다.')
    if value.get('rhythm','steady') not in {'steady','stroke_glide','slow_sweep','short_pulse'}:
        raise ValueError('지원하는 유영 리듬을 선택하세요.')
    if value['front'] not in VIEWS.values() or value['up'] not in VIEWS.values():
        raise ValueError('방향 미리보기에서 앞쪽·등쪽을 선택하세요.')
    if value['front'][1] == value['up'][1]:
        raise ValueError('앞쪽과 등쪽은 서로 수직인 방향이어야 합니다.')
    if value['motion'] not in {'fins_tail', 'fins_only','body_wave','bell_pulse','existing'}:
        raise ValueError('움직일 부위를 먼저 확인하세요.')
    if value['motion']=='existing' and not isinstance(value.get('animation_name'),str):
        raise ValueError('재사용할 기존 애니메이션을 선택하세요.')
    for key, lo, hi in [('period', 1, 20), ('fin_degrees', 1, 35),
                        ('tail_degrees', 0, 15), ('fin_start', .1, .8),
                        ('shell_start', .3, .9), ('path_radius', 1, 12),
                        ('path_seconds', 8, 120)]:
        v = value[key]
        if type(v) not in {int, float} or not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f'{key}: 허용 범위 {lo}~{hi}')
    if value['motion'] == 'fins_only' and value['tail_degrees'] != 0:
        raise ValueError('막지느러미 전용 후보의 꼬리 진폭은 0이어야 합니다.')
    if abs(value['period']*24-round(value['period']*24))>1e-7:
        raise ValueError('유영 주기는 24fps의 프레임 단위여야 합니다. 예: 2, 3, 4, 4.5초.')
    loops=value['path_seconds']/value['period']
    if abs(loops-round(loops))>1e-7:
        raise ValueError('이동 반복 시간은 유영 주기의 정수 배여야 시작·끝이 이어집니다.')
    return value


def code_hash():
    paths = [Path(__file__), WORKER, ROOT/'blender_tools/surface.py',
             ROOT/'tools/swim_math.py',ROOT/'blender_tools/motion_profiles.py']
    return hashlib.sha256(''.join(digest(p) for p in paths).encode()).hexdigest()


def prepare(creature, mode, actor, settings=None):
    data = creature.checked()
    if mode not in {'inspect', 'rig'} or not actor.strip():
        raise ValueError('실행 방식·확인자를 확인하세요.')
    if mode == 'rig': validate_settings(settings)
    mesh=chosen_mesh(data)
    if mode=='rig' and settings['motion']=='existing':
        if not data['metadata']['bones'] or not any(a['name']==settings['animation_name'] and a['duration']>0 for a in data['metadata']['animations']):
            raise ValueError('길이가 있는 기존 뼈대 애니메이션을 선택하세요.')
    for old in sorted((creature.folder/'리깅_유영').glob('*'),reverse=True):
        if not old.is_dir():continue
        try:
            req,_=checked(old)
            if (req['implementation']==code_hash() and req['source_files']==data['files']
                    and req.get('mesh_name')==mesh.get('name')
                    and req.get('bindings')==data.get('bindings') and req['mode']==mode and req['settings']==settings):return old
        except (ValueError,OSError,KeyError,json.JSONDecodeError):continue
    job = creature.folder/'리깅_유영'/uuid4().hex
    job.mkdir(parents=True)
    for name, sha in data['files'].items():
        src = safe_file(data['source'], name)
        dst = job/'input'/name
        dst.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(src, dst, expected={'sha256': sha, 'bytes': src.stat().st_size})
    request = {'schema': 1, 'creature': data['id'], 'mode': mode, 'actor': actor,
               'at': timestamp(), 'source': data['source'], 'source_files': data['files'],
               'fbx': data['fbx'], 'settings': settings, 'implementation': code_hash(),
               'bindings':data.get('bindings'),'mesh_name':mesh.get('name'),'mesh_index':data.get('mesh_index',0),
               'automatic_retries': 0}
    save(job/'request.json', request)
    return job


def run(job, progress=None, timeout=900):
    job = Path(job).resolve()
    req = json.loads(safe_file(job, 'request.json').read_text())
    if (job/'execution.json').exists():
        status=json.loads((job/'execution.json').read_text()).get('status')
        if status=='needs_review':
            _,result=checked(job)
            if progress:progress('동일 입력·설정·코드의 검증된 기존 결과를 재사용합니다. 새 실행 없음.')
            return result
        raise ValueError('이미 실행한 요청입니다. 자동 재시도하지 않습니다.')
    if req['implementation'] != code_hash() or inventory(job/'input') != req['source_files']:
        raise ValueError('입력 또는 실행 코드가 변경됐습니다. 새 요청을 준비하세요.')
    if inventory(req['source']) != req['source_files']:
        raise ValueError('확정 원본이 바뀌었습니다.')
    request_hash = digest(job/'request.json')
    save(job/'execution.json', {'status': 'running', 'request_sha256': request_hash, 'at': timestamp()})
    command = [str(find_blender()), '--background', '--factory-startup', '--disable-autoexec',
               '--python-exit-code', '1', '--python', str(WORKER), '--', str(job)]
    process = None
    start = time.monotonic()
    try:
        with (job/'blender.log').open('xb') as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=subprocess.STDOUT, env=isolated_environment())
            last = -15
            while process.poll() is None:
                elapsed = time.monotonic()-start
                if elapsed > timeout: raise TimeoutError('처리 시간 초과. 자동 재시도하지 않습니다.')
                if progress and elapsed-last >= 15:
                    progress(f'Blender 리깅 준비 중 ({int(elapsed)}초). 원본은 유지합니다.')
                    last = elapsed
                time.sleep(.2)
        if process.returncode:
            tail=(job/'blender.log').read_text(errors='replace')[-1800:]
            raise RuntimeError(f'Blender 실패({process.returncode}). 진단:\n{tail}\n원본을 유지했습니다. 자동 재시도 없음.')
        result = json.loads(safe_file(job, 'result.json').read_text())
        if inventory(req['source']) != req['source_files']:
            raise ValueError('실행 중 원본 변경이 발견됐습니다.')
        files = inventory(job/'result')
        save(job/'execution.json', {'status': 'needs_review', 'files': files, 'request_sha256': request_hash,
                                   'result_sha256': digest(job/'result.json'), 'at': timestamp()})
        return result
    except BaseException as error:
        if process and process.poll() is None:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait()
        save(job/'execution.json', {'status': 'failed', 'error': str(error), 'at': timestamp()})
        raise


def checked(job):
    job = Path(job)
    req = json.loads(safe_file(job, 'request.json').read_text())
    execution = json.loads(safe_file(job, 'execution.json').read_text())
    if execution['status'] != 'needs_review': raise ValueError('완료된 검토 후보가 아닙니다.')
    if digest(job/'request.json') != execution['request_sha256']:
        raise ValueError('실행 요청이 변경됐습니다.')
    if inventory(req['source']) != req['source_files']:
        raise ValueError('후보 제작 후 확정 원본이 바뀌었습니다.')
    actual=inventory(job/'result');expected=execution['files']
    if (job/'preview_cache_pruned.json').exists():
        import re
        pruning=json.loads(safe_file(job,'preview_cache_pruned.json').read_text())
        if pruning['execution_sha256']!=digest(job/'execution.json') or any(
                not re.fullmatch(r'(?:pose_\d{2}\.png|travel_\d{2}\.png|유영_미리보기\.html)',name)
                or expected.get(name)!=sha for name,sha in pruning['files'].items()):
            raise ValueError('미리보기 캐시 정리 기록이 원래 검사와 다릅니다.')
        safe_file(job/'result','model.blend');safe_file(job/'result','rigged.fbx')
        expected={name:sha for name,sha in expected.items() if name not in pruning['files'] or name in actual}
    if actual != expected or digest(job/'result.json') != execution['result_sha256']:
        raise ValueError('후보 파일이 바뀌었습니다. 이전 확인을 재사용하지 않습니다.')
    return req, json.loads((job/'result.json').read_text())


def technical_ready(result):
    c=result.get('checks',{});r=result.get('roundtrip',{})
    return (result.get('mode')=='rig' and result.get('textures_self_contained') is True and all(c.get(k) is True for k in
            ['topology_unchanged','all_vertices_weighted','finite_weights','finite_deformation'])
            and 0<=c.get('loop_max_distance',float('inf'))<1e-5
            and c.get('deformation_max_distance',0)>1e-7
            and r.get('meshes')==1 and r.get('armatures')==1
            and r.get('bones')==result.get('rig',{}).get('bones')
            and r.get('has_action') is True and r.get('has_skin') is True
            and r.get('normalized_skin') is True
            and r.get('duration_seconds',0)>0
            and r.get('loop_max_distance',float('inf'))<1e-5
            and r.get('uv_layers')==len(result['signature']['uv']))


def approve_result(job, actor):
    req,result=checked(job)
    if not actor.strip() or not technical_ready(result):
        raise ValueError('기술 검사 보완 또는 확인자 입력이 필요합니다. 실패 후보는 채택할 수 없습니다.')
    save(Path(job)/'review.json',{'actor':actor,'at':timestamp(),
         'execution_sha256':digest(Path(job)/'execution.json'),
         'scope':'Blender 후보 직접 확인. Unreal 최종 품질 승인은 아님'})


def gallery(folder):
    cards = ''.join(f'<figure><img width="320" src="view_{i}.png"><figcaption>{i}번 방향에서 본 모습</figcaption></figure>' for i in VIEWS)
    (folder/'방향_선택.html').write_text('<!doctype html><meta charset="utf-8"><title>앞쪽과 등쪽 확인</title><h1>입이 있는 앞쪽을 정면으로 바라보는 그림 번호를 선택하세요</h1><p>다음으로 등껍질을 위에서 바라보는 그림 번호를 선택합니다. XYZ를 입력할 필요가 없습니다.</p><div style="display:flex;flex-wrap:wrap">'+cards+'</div>', encoding='utf-8')


def latest(creature, mode=None):
    base = creature.folder/'리깅_유영'
    data=creature.checked();mesh=chosen_mesh(data)
    jobs=sorted(base.glob('*'), key=lambda p:(p/'request.json').stat().st_mtime if (p/'request.json').is_file() else 0, reverse=True)
    selected=data.get('selected_motion_job') if mode=='rig' else None
    if selected:
        jobs=[p for p in jobs if p.name==selected]
        if not jobs:raise ValueError('선택한 유영 작업을 찾지 못했습니다. 리깅 상세에서 후보를 확인하세요.')
    for job in jobs:
        if not job.is_dir(): continue
        try:
            req, result = checked(job)
            if req.get('mesh_name') is not None and req['mesh_name']!=mesh.get('name'):continue
            if len(data['metadata']['meshes'])>1 and req.get('mesh_index')!=data.get('mesh_index'):continue
            if mode is None or req['mode'] == mode: return job, req, result
        except (ValueError, OSError, KeyError, json.JSONDecodeError):
            if selected:raise
            continue
    return None
