"""승인된 모델·맵·4종 설정의 비교 렌더를 1회 준비하고 재사용한다."""
import json
import hashlib
import subprocess
import time
from pathlib import Path
from confirmed_assets import safe_file,digest,inventory,save
from region_materials import checked_regions
from blender_prepare import find_blender,isolated_environment
from rigging import checked

WORKER=Path(__file__).resolve().parents[1]/'blender_tools/confirmed_preview_worker.py'


def inputs(creature,job):
    data=creature.checked();req,_=checked(job);regions=checked_regions(creature)
    if len(data['looks'])!=4:raise ValueError('추가 무늬4종을 먼저 저장하세요.')
    from paint_regions import paths
    from creature_design import layouts_for
    parts={'part_files':paths(creature,data),'placement':layouts_for(data,data['looks'])} if data.get('part_masks') else {}
    return {**parts,'source':data['source'],'source_files':data['files'],'looks':data['looks'],
            'bindings':data['bindings'],'fbx':str(safe_file(job/'result','rigged.fbx')),
            'rig_sha256':digest(job/'execution.json'),
            'regions':None if not regions else {'mask':str(safe_file(creature.folder,regions['mask'])),
                'shell_tints':regions['shell_tints'],'mask_sha256':regions['mask_sha256']},
            'art_code':digest(Path(__file__).with_name('abyss_art.py')),'worker':digest(WORKER),'automatic_retries':0}


def current_preview(creature,job):
    pointer=creature.folder/'비교후보/현재_머티리얼.json'
    if not pointer.exists():
        # A reviewed anatomical atlas has its own two mesh renders for each look.
        if not (creature.folder/'부위/형태별_머테리얼/design.json').is_file():
            return False
        from anatomical_delivery import authored
        data = creature.checked()
        art = authored(creature, data, job)
        if not art or len(data['looks']) != 4:
            return False
        return all(f"무늬4종_비교/{look['name']}_{view}.png" in art[1]['files']
                   for look in data['looks'] for view in ('opaque', 'alternate'))
    p=json.loads(pointer.read_text());root=safe_file(creature.folder,p['folder']+'/request.json').parent
    request=json.loads((root/'request.json').read_text())
    data=creature.checked()
    # 기존 수동 제작7번 렌더는 연결이 맞을 때 그대로 재사용한다.
    if data.get('part_masks') and 'part_files' not in request:return False
    if 'worker' not in request:
        try:
            from rig_material_preview import preview_files
            return bool(preview_files(creature,data))
        except (ValueError,OSError,KeyError):return False
    if request!=inputs(creature,job):return False
    execution=json.loads(safe_file(root,'execution.json').read_text())
    if execution['status']!='complete':return False
    return inventory(root/'images')==execution['files']


def set_current(creature,folder):
    data=creature.checked()
    save(creature.folder/'비교후보/현재_머티리얼.json',{'folder':folder.relative_to(creature.folder).as_posix(),
        'looks':data['looks'],'source_fbx_sha256':data['files'][data['fbx']],
        'images_subfolder':'images','ue_execution':'not_verified'})


def render_previews(creature,job,progress=None,timeout=600):
    if current_preview(creature,job):return
    request=inputs(creature,job)
    key=hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest()[:32]
    folder=creature.folder/'비교후보'/('auto_'+key)
    restoring=False
    if folder.exists():
        previous=json.loads(safe_file(folder,'execution.json').read_text())
        expected={look['name']+'_'+mode+'.png' for look in request['looks'] for mode in ('opaque','jelly')}
        if (previous.get('status')=='complete' and set(previous.get('files',{}))==expected
                and json.loads(safe_file(folder,'request.json').read_text())==request
                and (folder/'images').is_dir() and inventory(folder/'images')==previous['files']
                and digest(safe_file(folder,'비교.html'))==previous.get('gallery_sha256')):
            set_current(creature,folder)
            return
        if (previous.get('status')=='complete' and previous.get('cache_pruned') is True
                and json.loads(safe_file(folder,'request.json').read_text())==request and not (folder/'images').exists()):restoring=True
        else:raise ValueError('같은 비교 렌더 요청을 이미 실행했습니다. 실패/수정 결과를 자동 재시도하지 않습니다.')
    folder.mkdir(parents=True,exist_ok=restoring);save(folder/'request.json',request)
    save(folder/'execution.json',{'status':'running'})
    start=time.monotonic();process=None
    try:
        with (folder/'render.log').open('ab' if restoring else 'xb') as log:
            process=subprocess.Popen([str(find_blender()),'--background','--factory-startup','--disable-autoexec',
                '--python-exit-code','1','--python',str(WORKER),'--',str(folder)],stdout=log,stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,env=isolated_environment())
            last=-15
            while process.poll() is None:
                elapsed=time.monotonic()-start
                if elapsed>timeout:raise TimeoutError('무늬 비교 렌더 시간 초과')
                if progress and elapsed-last>=15:progress(f'무늬4종 비교 이미지 준비 중 ({int(elapsed)}초). 유료 호출 없음.');last=elapsed
                time.sleep(.2)
        if process.returncode:raise RuntimeError('비교 렌더 실패: '+(folder/'render.log').read_text(errors='replace')[-1500:])
        if request!=inputs(creature,job):raise ValueError('렌더 중 입력이 바뀌었습니다.')
        files=inventory(folder/'images')
        expected={x['name']+'_'+mode+'.png' for x in request['looks'] for mode in ('opaque','jelly')}
        if set(files)!=expected:raise ValueError('무늬 비교8장 생성이 완료되지 않았습니다.')
        save(folder/'execution.json',{'status':'complete','files':files})
        import html
        cards=''.join('<article><h2>'+html.escape(look['name'])+'</h2>'+''.join(
            '<figure><img width="480" src="images/'+html.escape(look['name'])+'_'+mode+'.png"><figcaption>'+label+'</figcaption></figure>'
            for mode,label in [('opaque','색·무늬 확인용'),('jelly','젤리 재질 비교용')])+'</article>' for look in request['looks'])
        (folder/'비교.html').write_text('<!doctype html><meta charset="utf-8"><title>추가 무늬4종 비교</title><h1>추가 무늬4종 비교</h1><p>Blender 비교용 근사 렌더입니다. 최종 UE 조명·투명도·픽셀 결과는 다를 수 있습니다.</p><div style="display:flex;flex-wrap:wrap;gap:24px">'+cards+'</div>',encoding='utf-8')
        save(folder/'execution.json',{'status':'complete','files':files,'gallery_sha256':digest(folder/'비교.html')})
        set_current(creature,folder)
    except BaseException as error:
        if process and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        save(folder/'execution.json',{'status':'failed','error':str(error)});raise
