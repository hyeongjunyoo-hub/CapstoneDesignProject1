"""확정 원본과 연결된 움직임 설명으로 오프라인 디자인 후보를 고른다."""
import colorsys
import re

from confirmed_assets import linked_movement, PATTERNS

# 추천은 선택 가능한 아트 초안이며 생물학적 판정은 아니다.
STYLES = {
    'bell': ('우산과 촉수의 반투명한 실루엣', 'rings rays lace cells', 'BBA9FF A6F6DF FFC4EE 86DCEB', (4, 14, 6, 9), '4', 5.5, 14),
    'shell': ('단단한 판과 양옆 막의 대비', 'chevrons waves spots lace', '53DBCC F780B6 EEB356 9985DB', (15, 9, 28, 12), '1', 4.5, 13),
    'wing': ('넓은 날개막을 따라 흐르는 긴 결', 'waves chevrons rays lace', '5486E4 BC78DE 56CABA E6AA92', (4, 8, 19, 5), '2', 6, 20),
    'legs': ('네 다리 사이 막의 펼침과 접힘', 'lace cells chevrons spots', '9ECF78 DDA34C B3A2D7 50C7A0', (6, 12, 9, 20), '1', 5, 19),
    'lobes': ('두 막질 부속지의 이완과 수축', 'rings waves lace spots', '94B7EC E59ABC F9C288 6DCAC4', (6, 4, 12, 9), '2', 5.5, 16),
    'octopus': ('몸통과 팔에 크기가 다른 무늬', 'spots rings lace waves', 'F79979 F7CF9E A97DCB 6FAABE', (8, 4, 10, 6), '2', 4.5, 15),
    'angler': ('어두운 몸에 드문드문 드러나는 밝은 표식', 'spots bars waves chevrons', '54F5CC FF865C 88B7FF FFD766', (5, 3, 4, 6), '3', 3.5, 10),
    'fish': ('몸통에서 꼬리까지 이어지는 결', 'chevrons rays rings waves', '61BDD3 C5A563 817FD6 68CE9F', (9, 16, 5, 6), '3', 3, 14),
}


def design(creature, fresh=False):
    data = creature.checked()
    notes = [item['text'] for item in linked_movement(creature)]
    text = ' '.join(notes)
    identity = data['id'].lower()
    if '등껍질' in text: key = 'shell'
    elif '날개' in text: key = 'wing'
    elif '네 다리' in text: key = 'legs'
    elif '부속지' in text: key = 'lobes'
    elif 'jelly' in identity or '해파리' in text: key = 'bell'
    elif 'dumbo' in identity: key = 'octopus'
    elif 'footballfish' in identity: key = 'angler'
    else: key = 'fish'
    reason, patterns, colors, scales, mode, period, degrees = STYLES[key]
    from abyss_art import proposals
    looks=proposals(key)
    # Previously reviewed shells keep material identifiers when reopening a saved design.
    if not fresh and data.get('surface_regions') and len(data['looks'])==4:
        from abyss_art import RECIPES
        if all(old['name'] not in RECIPES for old in data['looks']):
            looks=[dict(name=old['name'],pattern=pattern,color='#'+color,scale=scale,strength=.55)
                   for old,pattern,color,scale in zip(data['looks'],patterns.split(),colors.split(),scales)]
    if key=='angler':reason='발광 유인을 살리고 몸통과 지느러미에 촘촘한 보석색 무늬를 배치'
    clips = [clip for clip in data['metadata']['animations'] if clip['duration'] > 0]
    if not notes and data['metadata']['bones'] and clips: mode = '5'
    return looks, reason, notes, mode, period, degrees


def color_label(code):
    r,g,b=(int(code[i:i+2],16)/255 for i in (1,3,5))
    h,s,v=colorsys.rgb_to_hsv(r,g,b)
    if s<.12:return '은회색'
    hue=h*360
    for limit,label in [(16,'산호색'),(43,'살구색'),(66,'금빛'),(95,'연두색'),(158,'초록색'),
                        (183,'청록색'),(205,'하늘색'),(252,'푸른색'),(290,'보라색'),(348,'분홍색'),(361,'산호색')]:
        if hue<limit:return label


def placement(index, identifier="", look_name=""):
    """UV 범위, 몸통 밀도는 각 look의 scale, 부속지 무늬/배율/강도/색."""
    layouts=[
        dict(offset=.12, width=.54, fin='bars', ratio=.45, intensity=.45, tint='#86E2EC'),
        dict(offset=.42, width=.38, fin='rays', ratio=1.8, intensity=.68, tint='#FFD094'),
        dict(offset=.70, width=.68, fin='spots', ratio=.7, intensity=.32, tint='#B8AEF5'),
        dict(offset=.90, width=.22, fin='waves', ratio=1.4, intensity=.92, tint='#9DF1CD'),
    ]
    row=layouts[index]
    row.update(fin_center=(row['offset']+.32)%1,fin_width=[.8,.52,.42,.85][index])
    family=next((key for key in STYLES if look_name.lower().startswith(key)),None)
    if 'jellyfish' in identifier.lower():family='bell'
    # 좁고 긴 촉수, 넓은 양옆 막과 짧은 지느러미에는 서로 다른 폭과 밀도를 쓴다.
    presets={
        'bell': ('rings lace waves rays', .16, .92, 1.6, 'CEB5FF 99E8ED FFB8DF B8F2CB'),
        'shell': ('waves rays bars chevrons', .04, .82, .8, '64E6D3 FFADA2 F6DB92 BF9CE7'),
        'wing': ('rays bars waves lace', .10, 1.15, .72, '92DCE8 CDA8FC A2E6C4 F8CFB8'),
        'legs': ('bars spots rings chevrons', .28, .67, .9, 'C3EF84 E79C7A D8ADF0 8BD9CC'),
        'lobes': ('rings lace bars waves', .38, .88, 1.1, 'A6E9FA EAC1FF FBD9A2 8ADDC7'),
        'octopus': ('rings spots bars waves', .2, .81, 1.2, 'FFA982 F3D998 C899F6 86D8CC'),
    }
    if family in presets:
        patterns,shift,width,density,colors=presets[family]
        row.update(fin=patterns.split()[index],tint='#'+colors.split()[index],
                   offset=(row['offset']+shift)%1,fin_width=min(1,row['fin_width']*width),
                   fin_center=(row['fin_center']+shift*2)%1,ratio=row['ratio']*density)
    from abyss_art import RECIPES, ROWS
    if look_name in RECIPES:
        ordinal=RECIPES[look_name]
        row.update(width=(.97,.87,.94,.91)[index], fin_width=.98,
                   intensity=.87, ratio=(.95,1.25,.8,1.1)[index],
                   offset=(.12+ordinal*.147)%1, tint='#'+ROWS[ordinal][4])
    return row


def validate_layouts(looks, layouts):
    if not isinstance(layouts, dict) or set(layouts) != {look['name'] for look in looks}:
        raise ValueError('무늬와 부위 설정의 이름이 다릅니다.')
    ranges = {'offset': (0,1), 'width': (.05,1), 'fin_center': (0,1), 'fin_width': (.05,1),
              'ratio': (.1,4), 'intensity': (.05,1)}
    for item in layouts.values():
        if not isinstance(item, dict) or set(item) != set(ranges) | {'fin','tint'}:
            raise ValueError('부위별 무늬 설정이 누락됐습니다.')
        if any(type(item[k]) not in (int,float) or not lo <= item[k] <= hi for k,(lo,hi) in ranges.items()):
            raise ValueError('부위별 무늬 위치·폭·배율·강도를 확인하세요.')
        if item['fin'] not in PATTERNS or not isinstance(item['tint'], str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}', item['tint']):
            raise ValueError('부속지의 무늬 또는 색상이 잘못됐습니다.')


def layouts_for(data, looks):
    if looks == data['looks'] and data.get('regional_styles') is not None:
        layouts = data['regional_styles']
        validate_layouts(looks, layouts)
        return {name: dict(style) for name,style in layouts.items()}
    return {look['name']: placement(i,data['id'],look['name']) for i,look in enumerate(looks)}
