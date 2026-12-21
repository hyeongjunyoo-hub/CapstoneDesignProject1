"""편집 중에는 선택한 원본 메시를 렌더하고 현재 Mac에 비교 화면을 제공한다."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import html
import json
import subprocess
import webbrowser

from confirmed_assets import PATTERNS, chosen_mesh, safe_file, save, validate_looks, propose_looks
from confirmed_preview import WORKER
from blender_prepare import find_blender, isolated_environment
from creature_design import design, color_label
from region_materials import checked_regions


@contextmanager
def local_gallery(resources, receive=None, limit=0):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            resource = resources.get(self.path)
            if resource is None:
                self.send_error(404)
                return
            mime, content = resource
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            origin='http://127.0.0.1:'+str(self.server.server_port)
            if (receive is None or self.path!='/submit' or self.headers.get('Origin')!=origin
                    or self.headers.get('Host')!=origin.split('//')[1] or self.headers.get('Content-Type')!='application/octet-stream'):
                self.send_error(403);return
            try:
                length=int(self.headers.get('Content-Length','-1'))
                if length!=limit:raise ValueError()
                receive(self.rfile.read(length))
            except ValueError:self.send_error(400);return
            self.send_response(204);self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/'
        finally:
            server.shutdown()
            thread.join()


def render_cards(creature, looks, previous=None, shell_tints=None, layouts=None):
    data = creature.checked()
    validate_looks(looks)
    mesh = chosen_mesh(data)
    regions = checked_regions(creature, False)
    request = dict(source=data['source'], fbx=str(safe_file(data['source'],data['fbx'])),
                   mesh_name=mesh['name'], bindings=data['bindings'], looks=looks, modes=['opaque'])
    if regions:
        request['regions'] = dict(mask=str(safe_file(creature.folder, regions['mask'])),
                                  shell_tints=shell_tints or regions['shell_tints'])
    from paint_regions import paths
    from creature_design import layouts_for
    if data.get('part_masks'):
        request['part_files']=paths(creature,data)
        request['placement']=layouts or layouts_for(data,looks)
    previous=previous or {}
    def signature(look):
        return json.dumps(look,sort_keys=True)
    request['looks']=[look for look in looks if signature(look) not in previous]
    with TemporaryDirectory(prefix='creature_review_') as tmp:
        folder = Path(tmp)
        save(folder/'request.json',request)
        if request['looks']:
            with (folder/'render.log').open('wb') as log:
                result = subprocess.run([str(find_blender()), '--background','--factory-startup','--disable-autoexec',
                '--python-exit-code','1','--python',str(WORKER),'--',str(folder)], stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, env=isolated_environment(), timeout=600)
            if result.returncode:
                raise ValueError('무늬 미리보기 실패. '+(folder/'render.log').read_text(errors='replace')[-900:])
        resources = {}
        cards = []
        for index, look in enumerate(looks,1):
            url = f'/{index}.png'
            picture=previous.get(signature(look))
            if picture is None:picture=(folder/'images'/(look['name']+'_opaque.png')).read_bytes()
            resources[url] = ('image/png', picture)
            cards.append(f'<figure><img width="360" src="{url}"><figcaption>{index}. '
                         f'{color_label(look["color"])} {PATTERNS[look["pattern"]]} · {look["color"]}</figcaption></figure>')
        page = ('<!doctype html><html lang="ko"><meta charset="utf-8"><title>무늬 비교</title><h1>'
                +html.escape(data['id'])+' 무늬 4종</h1><p>원본 모델의 Blender 비교입니다. 터미널에서 수정하거나 채택하세요.</p>'
                +'<main style="display:flex;flex-wrap:wrap">'+''.join(cards)+'</main></html>')
        resources['/'] = ('text/html; charset=utf-8', page.encode())
        return resources


def review(app, creature):
    from confirmed_console import approved
    data = creature.checked()
    if not data['bindings']:raise ValueError('1번으로 대상 메시와 원본 맵을 먼저 확인하세요.')
    from paint_regions import identity
    from creature_design import layouts_for
    if data.get('part_masks',{}).get('target')!=identity(data):
        raise ValueError('1번 또는 8번으로 부위 경계를 먼저 확인하세요.')
    looks, reason, *_ = design(creature, fresh=True)
    if len(data['looks'])==4:
        start=app.ask('기존 4종으로 편집하려면 2, 새 추천으로 시작하려면 Enter (0=취소):')
        if start=='0':return
        if start=='2':looks=json.loads(json.dumps(data['looks']))
    original_tints=dict(data['surface_regions']['shell_tints']) if data.get('surface_regions') else None
    tints=({look['name']:original_tints.get(look['name'], tint) for look,tint in
            zip(looks, ['#85C8C0','#BD92A4','#D8BA80','#9AA7D6'])} if original_tints is not None else None)
    layouts=layouts_for(data,looks)
    previous={}
    while True:
        app.write('디자인 방향 — '+reason)
        for i,look in enumerate(looks,1):
            app.write(f'{i}. {look["name"]} · {color_label(look["color"])} {PATTERNS[look["pattern"]]} · {look["color"]} · 밀도 {look["scale"]} · 강도 {look["strength"]}')
            region=layouts[look["name"]]
            app.write(f'   몸통 UV 중심 {region["offset"]:.0%} · 범위 {region["width"]:.0%}, 부속지 {PATTERNS[region["fin"]]} · 밀도 {look["scale"]*region["ratio"]:.1f} · {region["tint"]}')
        app.write('원본 메시 위에 네 후보를 렌더합니다.')
        resources = render_cards(creature, looks, previous, tints,layouts)
        previous={json.dumps(look,sort_keys=True):resources[f'/{i}.png'][1] for i,look in enumerate(looks,1)}
        with local_gallery(resources) as url:
            app.write('비교 화면: '+url)
            webbrowser.open(url)
            choice=app.ask('1 보이는 4종 채택 / 2 한 후보 직접 수정 / 3 한국어 수정 요청(구독) / 0 취소:')
            if choice=='1':
                actor=approved(app,'비교한 네 후보를 저장할까요?')
                if actor:creature.approve('looks',looks,actor,visually_reviewed=True,
                                        shell_tints=tints if tints!=original_tints else None,regional_styles=layouts)
                return
            if choice=='2':
                n=app.ask('수정할 후보 1~4:')
                if n not in ('1','2','3','4'):return
                item=dict(looks[int(n)-1])
                for key,prompt in [('pattern','무늬 '+', '.join(k+'='+v for k,v in PATTERNS.items())),
                                   ('color','색상 #RRGGBB'),('scale','밀도 1~40'),('strength','강도 0.05~1')]:
                    value=app.ask(prompt+' (Enter=유지):')
                    if value:
                        try:item[key]=float(value) if key in ('scale','strength') else value
                        except ValueError:app.write('숫자가 필요해 기존 값을 유지했습니다.')
                try:validate_looks([item])
                except ValueError as error:app.write(str(error));continue
                if tints:
                    color=app.ask('등껍질 판 색조 #RRGGBB (살·막과 별도, Enter=유지):')
                    if color:
                        if not re.fullmatch(r'#[0-9a-fA-F]{6}',color):
                            app.write('등껍질 색상 형식을 확인하세요.');continue
                        previous.pop(json.dumps(looks[int(n)-1],sort_keys=True),None)
                        tints[item['name']]=color
                layout=dict(layouts[item['name']])
                for key,label,low,high in [('offset','몸통 무늬 중심(UV 가로)',0,1),('width','몸통 무늬 폭',.05,1),
                                           ('fin_center','부속지 무늬 중심(UV 세로)',0,1),('fin_width','부속지 무늬 폭',.05,1),
                                           ('ratio','부속지 무늬 밀도 배율',.1,4)]:
                    value=app.ask(f'{label} {low}~{high} (Enter=유지):')
                    if value:
                        try:
                            number=float(value)
                            if not low<=number<=high:raise ValueError()
                            layout[key]=number
                        except ValueError:app.write('범위를 벗어나 기존 값을 유지합니다.')
                fin=app.ask('부속지 무늬 '+', '.join(PATTERNS)+' (Enter=유지):')
                if fin in PATTERNS:layout['fin']=fin
                elif fin:app.write('목록에 없는 무늬여서 기존 값을 유지합니다.')
                tint=app.ask('부속지 색상 #RRGGBB (Enter=유지):')
                if tint and re.fullmatch(r'#[0-9A-Fa-f]{6}',tint):layout['tint']=tint
                elif tint:app.write('색상 형식이 달라 기존 값을 유지합니다.')
                if layout!=layouts[item['name']]:
                    previous.pop(json.dumps(looks[int(n)-1],sort_keys=True),None)
                    layouts[item['name']]=layout
                looks[int(n)-1]=item
            elif choice=='3':
                feedback=app.ask('어느 후보에서 무엇을 바꿀까요?')
                if not feedback:return
                client=app.subscription_client
                if not client or not client.credentials.registered:
                    app.subscription_settings();client=app.subscription_client
                if not client or not client.credentials.registered:return
                if app.ask('개체명·메시/슬롯·현재 4종·수정 문장을 구독 대화로 한 번 보내려면 확인:')!='확인':return
                revised,reply=propose_looks(creature,client,json.dumps(looks,ensure_ascii=False)+' 위 4종의 순서와 이름을 유지하고 요청한 변경만 반영: '+feedback)
                if [v['name'] for v in revised]!=[v['name'] for v in looks]:raise ValueError('제안에서 후보 이름 또는 순서가 달라졌습니다. 기존 설정을 유지합니다.')
                looks=revised;app.write(reply)
            else:return
