"""현재 원본/무늬와 연결된 로컬 비교 렌더만 전달에 포함한다."""
import html
import json
from pathlib import Path
from confirmed_assets import safe_file, digest


def preview_files(creature, data):
    pointer=creature.folder/'비교후보/현재_머티리얼.json'
    if not pointer.exists():return {}
    current=json.loads(pointer.read_text(encoding='utf-8'))
    fbx=next(n for n in data['files'] if n.lower().endswith('.fbx'))
    if current['looks']!=data['looks'] or current['source_fbx_sha256']!=data['files'][fbx]:
        raise ValueError('무늬 비교 이미지와 현재 원본/4종 설정이 다릅니다. 비교 자료를 갱신하세요.')
    root=safe_file(creature.folder,current['folder']+'/request.json').parent
    request=json.loads((root/'request.json').read_text(encoding='utf-8'))
    if request['source_files']!=data['files'] or request['looks']!=data['looks']:
        raise ValueError('무늬 비교 렌더의 원본/설정이 현재 자료와 다릅니다.')
    regions=data.get('surface_regions')
    if regions:
        recorded=request.get('regions') or {}
        mask=Path(recorded.get('mask','')).resolve()
        if mask!=safe_file(creature.folder,regions['mask']).resolve() or digest(mask)!=regions['mask_sha256'] or recorded.get('shell_tints')!=regions['shell_tints']:
            raise ValueError('무늬 비교 이미지의 부위 마스크/색조가 현재 설정과 다릅니다.')
    images=root/current.get('images_subfolder','')
    if current.get('images_subfolder') not in (None,'images'):raise ValueError('비교 이미지 폴더 형식 오류')
    files={}
    for look in data['looks']:
        for mode in ('opaque','jelly'):
            name=look['name']+'_'+mode+'.png'
            files['무늬4종_비교/'+name]=safe_file(images,name)
    return files


def start_page(data, previews):
    cards=[]
    for look in data['looks']:
        name=html.escape(look['name'])
        pictures=''.join('<figure><img src="무늬4종_비교/'+name+'_'+mode+'.png"><figcaption>'+label+'</figcaption></figure>'
                         for mode,label in [('opaque','색·무늬 확인용'),('jelly','젤리 재질 비교용')]) if previews else '<p>이 개체는 저장된 비교 렌더가 없습니다.</p>'
        cards.append('<article><h2>'+name+'</h2>'+pictures+'</article>')
    return '''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>언리얼 전달 — 먼저 읽기</title><style>body{font:17px/1.65 system-ui;background:#101922;color:#eef6fc;max-width:1200px;margin:40px auto;padding:24px}a{color:#8de5ef}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(350px,1fr));gap:20px}article{background:#1c2935;padding:18px;border-radius:12px}figure{margin:12px 0}img{width:100%;height:auto}code{color:#9ee9d0}li{margin:12px 0}</style>
<h1>'''+html.escape(data['id'])+''' — 언리얼 팀 전달</h1>
<p>아래 4종은 Blender에서 만든 비교 렌더입니다. 실제 언리얼의 조명·투명도·셰이더 결과와 차이가 있을 수 있습니다. 원래 UV와 표면 결을 유지하며 색·무늬를 변주합니다. 부위 마스크가 있는 생물은 부위별로 나눕니다. 절차 무늬의 Blender 비교용 근사 표현이며 UE와 완전히 동일한 픽셀 결과를 보장하지 않습니다.</p>
<h2>실행 순서</h2><ol>
<li>ZIP 전체를 압축 해제하고 내부 파일 이름과 위치를 유지하세요. 이 화면은 인터넷 없이 열 수 있습니다.</li>
<li>언리얼 프로젝트의 플러그인에서 <b>Python Editor Script Plugin</b>, <b>Sequencer Scripting</b>을 켜고 에디터를 재시작하세요.</li>
<li>대상 레벨을 엽니다. 기존 생물의 재질을 이어쓰려면 그 Actor 하나만 선택하세요. 재질 슬롯 이름/순서가 일치할 때만 이어씁니다.</li>
<li><b>Execute Python Script</b> 메뉴에서 이 폴더의 <code>rigged_swim_builder.py</code>를 한 번 실행하세요. 새 리깅 생물·유영 애니메이션·자동 이동 Sequence·4종 머테리얼이 생성됩니다.</li>
<li>생성된 콘텐츠 경로 <code>/Game/CreatureAgent/Rigged/…</code>에서 <code>MI_LookDev_무늬이름_S0</code>를 찾아 <b>새 생물의 SkeletalMeshComponent → Materials → 첫 슬롯</b>에 적용하면 전체 무늬를 확인할 수 있습니다. 다른 슬롯이 있는 개체는 해당 S번호에 맞게 적용하세요.</li>
<li>레벨과 생성 에셋을 저장하고 <b>Play</b>를 눌러 유영·공간 이동을 확인하세요. 다른 무늬를 볼 때는 머테리얼만 바꿉니다. 스크립트를 반복 실행하면 새 생물과 Sequence가 추가됩니다.</li></ol>
<p><b>MI_LookDev_</b>는 전체가 보이는 비교용입니다. 일반 <b>MI_</b>는 Reveal=0으로 부분 드러남 제어를 기다립니다. 기본 실행은 기존 재질/원본 기준 재질을 사용하므로 새 무늬는 직접 선택해야 합니다. 4종 자동 교체·손전등/BP 연동은 포함되지 않습니다.</p>
<p>자동 이동은 기본 반경 300cm의 반복 경로(선택한 유영에 따라 원·타원과 높이 변화)입니다. 기존 생물은 자동 삭제하지 않습니다. Windows UE 가져오기·컴파일·Play·패키징의 실제 검증은 팀에서 진행해야 합니다. 오류가 나면 반복 실행하지 말고 Output Log를 전달하세요.</p>
<p><a href="사용법.md">상세 사용법</a> · 편집용 Blender·동작 렌더는 제작자 로컬 Agent에 보관</p>
<h2>추가 무늬 비교</h2><section>'''+''.join(cards)+'</section></html>'
