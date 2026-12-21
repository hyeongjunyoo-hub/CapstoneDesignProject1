"""localhost 편집기와 확인된 슬롯별 RGB 마스크."""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import struct
import zlib
import subprocess
import webbrowser
from threading import Event
from pipeline import timestamp
from confirmed_assets import chosen_mesh, digest, safe_file, save
from blender_prepare import find_blender, isolated_environment

SIZE=512
ROOT=Path(__file__).resolve().parents[1]


def identity(data):
    return {'source':data['files'][data['fbx']], 'mesh':data.get('mesh_index'), 'bindings':data['bindings']}


def paths(creature,data):
    record=data.get('part_masks')
    if not record:return []
    if record['target']!=identity(data):raise ValueError('메시 또는 맵이 변경됐습니다. 부위를 다시 확인하세요.')
    result=[]
    for h in record['hashes']:
        p=safe_file(creature.folder,'부위/'+h+'.png')
        if digest(p)!=h:raise ValueError('부위 마스크가 변경됐습니다.')
        result.append(str(p))
    if len(result)!=len(data['bindings']):raise ValueError('부위 슬롯 수가 달라졌습니다.')
    return result


def encode_mask(raw):
    if len(raw)!=SIZE*SIZE or max(raw)>3:raise ValueError('부위 지도 형식 오류')
    palette=[b'\xff\0\0',b'\0\xff\0',b'\0\0\xff',b'\0\0\0']
    pixels=b''.join(b'\0'+b''.join(palette[i] for i in raw[y:y+SIZE]) for y in range(0,len(raw),SIZE))
    def chunk(tag,data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',SIZE,SIZE,8,2,0,0,0))
            +chunk(b'IDAT',zlib.compress(pixels,9))+chunk(b'IEND',b''))


def edit(app,creature):
    from design_review import local_gallery
    from confirmed_console import approved
    data=creature.checked()
    if not data['bindings']:raise ValueError('먼저 메시와 맵을 선택하세요.')
    record=data.get('part_masks',{})
    old=paths(creature,data) if record.get('target')==identity(data) else []
    resources={'/':('text/html; charset=utf-8',(ROOT/'tools/region_editor.html').read_bytes())}
    from creature_design import design, STYLES
    recommendation=design(creature)
    reason,notes=recommendation[1:3]
    family=next((key for key,spec in STYLES.items() if spec[0]==reason),None)
    slots=[]
    with TemporaryDirectory() as tmp:
        folder=Path(tmp)
        save(folder/'request.json',{'fbx':str(safe_file(data['source'],data['fbx'])),'mesh':chosen_mesh(data)['name'],
             'fin_hint':data.get('fin_hint'),'family':family})
        run=subprocess.run([str(find_blender()),'-b','--factory-startup','--disable-autoexec','--python-exit-code','1',
                            '-P',str(ROOT/'blender_tools/region_geometry.py'),'--',tmp],env=isolated_environment(),
                           capture_output=True,timeout=300)
        if run.returncode:raise ValueError('부위 확인용 모델 준비 실패: '+(run.stdout+run.stderr).decode(errors='replace')[-800:])
        for i,b in enumerate(data['bindings']):
            urls={}
            for role in ('base','emission'):
                if b.get(role):
                    url='/'+data['files'][b[role]]
                    if url not in resources:resources[url]=('image/png',safe_file(data['source'],b[role]).read_bytes())
                    urls[role]=url
            if old:
                urls['old']=f'/old{i}'
                resources[urls['old']]=('image/png',Path(old[i]).read_bytes())
            elif data.get('surface_regions'):
                from region_materials import checked_regions
                mask=checked_regions(creature,False)
                urls['shell']='/shell'
                resources['/shell']=('image/png',safe_file(creature.folder,mask['mask']).read_bytes())
            elif data.get('shell_seed'):
                seed=data['shell_seed']
                maskfile=safe_file(creature.folder,seed['mask'])
                if digest(maskfile)!=seed['mask_sha256']:raise ValueError('기존 등껍질 경계가 변경됐습니다.')
                urls['shell']='/shell';resources['/shell']=('image/png',maskfile.read_bytes())
            fin_faces=(folder/f'{i}.fin').read_bytes()
            if fin_faces:
                urls['finFaces']=f'/fin{i}'
                resources[urls['finFaces']]=('application/octet-stream',fin_faces)
            slots.append(dict(name=b['slot'],estimated=(folder/'estimated').exists(),**urls))
            resources[f'/mesh{i}']=('application/octet-stream',(folder/f'{i}.bin').read_bytes())
    names=['몸통','부속지','발광 기관','원본 유지']
    if 'Footballfish' in data['id']:names=['몸통','지느러미','머리 발광 기관','눈·이빨·원본 유지']
    elif 'Jellyfish' in data['id']:names=['우산 바깥면','촉수','원본 발광','우산 안쪽·원본 유지']
    elif data.get('surface_regions') or data.get('shell_seed'):names=['살·몸통','양옆 막','원본 발광','등껍질 판·원본 유지']
    elif any('날개' in n for n in notes):names[1]='날개막'
    elif any('다리' in n for n in notes):names[1]='다리·막'
    resources['/roles']=('application/json',json.dumps(names).encode())
    resources['/slots']=('application/json',json.dumps(slots).encode())
    submitted=Event()
    masks=[]
    def receive(body):
        if len(body)!=len(slots)*SIZE*SIZE or max(body)>3:raise ValueError('부위 픽셀 데이터 오류')
        masks[:]=[encode_mask(body[i:i+SIZE*SIZE]) for i in range(0,len(body),SIZE*SIZE)]
        submitted.set()
    with local_gallery(resources,receive,len(slots)*SIZE*SIZE) as url:
        app.write('부위 편집: '+url);webbrowser.open(url)
        actor=approved(app,'브라우저에서 경계를 수정하고 [터미널로 보내기]를 누른 후 저장할까요?')
        if not actor:return
        if not submitted.is_set():raise ValueError('브라우저에서 보낸 지도가 없어 저장하지 않았습니다.')
    if creature.checked()!=data:raise ValueError('편집 중 설정이 바뀌었습니다. 다시 열어 주세요.')
    hashes=[]
    for png in masks:
        h=sha256(png).hexdigest();p=creature.folder/'부위'/(h+'.png')
        p.parent.mkdir(exist_ok=True)
        if not p.exists():p.write_bytes(png)
        if digest(p)!=h:raise ValueError('저장한 부위 지도 검사 실패')
        hashes.append(h)
    new={'target':identity(data),'hashes':hashes}
    if record!=new:
        data.pop('visual_selection',None)
        data['approvals'].append({'setting':'part_masks','value':new,'actor':actor,'at':timestamp()})
    data['part_masks']=new
    save(creature.path,data)
