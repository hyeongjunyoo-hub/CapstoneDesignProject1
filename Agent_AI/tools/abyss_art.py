"""UV pigment tiles for eight anatomical design families. No external renderer needed."""
from math import atan2, cos, floor, hypot, pi, sin
from pathlib import Path
from struct import pack
from zlib import compress, crc32

# Name, Korean motif, shadow, main pigment, secondary pigment, fine highlight.
FAMILIES = {
    'angler': (
        'LanternGeode 정동석결 241834 8535CF F63289 FFD665',
        'DragonEnamel 용비늘칠보 102A36 087E8B EB713C F8DB80',
        'AbyssLightning 심해번개 131740 334BE5 A280FF F2FBB1',
        'GarnetTrefoil 석류석삼엽 371228 B41F48 EF7847 DAFD91'),
    'octopus': (
        'VelvetPaisley 캐시미어곡옥 30174B AF3185 FF9059 FFECA8',
        'CopperFern 구리빛고사리 133741 098977 C47439 FBE79A',
        'OrchidRuffle 난초꽃주름 22165F 4D3A96 9CD41D F6F9C2',
        'CobaltBraid 코발트매듭 071A45 174AA1 409EF0 ECB8FF'),
    'fish': (
        'PrismShard 프리즘파편 191C42 4963DB DF3C86 FDF398',
        'PlasmaGyroid 플라스마미로 122E49 13ACAD EADB31 FFF8CF',
        'RubyCircuit 루비회로 2D132D BF284F F78730 F6CFFC',
        'UltravioletFan 자외선부채 271844 653BC5 35C8D3 FCB6E1'),
    'bell': (
        'MedusaCrown 유리왕관 231A57 885BE4 E97ACB FFF0C7',
        'SolarCorona 태양코로나 3B1544 E94B66 F19A28 FFFF9B',
        'GlacialBloom 빙하꽃 102F62 2088CB 7BDEEA F7B7FF',
        'OpalNautilus 오팔나선 172C4A 5671C9 E887A0 F8F1B6'),
    'wing': (
        'KingfisherQuill 물총새깃결 0E2449 006EB9 00CB9F FFC65C',
        'TopazMoth 토파즈나방눈 34203D 9D5247 FBB632 FFF3AA',
        'KiteFiligree 연날개세공 27193D 9A3EA6 E56B4F E0FFBC',
        'IrisPleat 붓꽃주름 1B2851 4F54C2 D286FF FAE3AC'),
    'legs': (
        'MalachiteDendrite 공작석수지상 132D27 18764F 8ECD47 FCEB86',
        'CoralBrocatelle 산호직금 36213F A83F67 F58947 FFF4AE',
        'FireflyLantern 반딧불등롱 182348 5154A7 C0D942 FFE1B0',
        'EmberMosaic 잿불모자이크 3B2138 B64737 ED9E32 CDF9EF'),
    'shell': (
        'ImperialAbalone 자개간섭결 21213E 6F3AB6 139E96 FFE7A1',
        'PorcelainCloud 청화구름 162255 3155B4 78BFF0 FAEBC8',
        'CinnabarSeal 주사전각 34172D 9D2835 EF794F F7DC8C',
        'OlivinePlume 감람석깃털 102F38 00795A B6BD27 FFD337'),
    'lobes': (
        'SaffronAnemone 사프란꽃술 342037 A65249 F2AF30 FFF5A5',
        'LapisRipple 청금석간섭 112953 2057AC AF69C0 DDF7F1',
        'MagentaFractal 자홍산호가지 260C3D 861556 F62D86 FFC84F',
        'ViridianFlute 비취세로홈 123544 098A77 5BC4D0 F9CA70'),
}
ROWS = [line.split() for family in FAMILIES.values() for line in family]
RECIPES = {row[0]: i for i,row in enumerate(ROWS)}
LABELS = {row[0]: row[1] for row in ROWS}


def proposals(family):
    rows=[line.split() for line in FAMILIES[family]]
    return [dict(name=r[0],pattern=('lace','cells','waves','rays')[i],color='#'+r[3],scale={'octopus':(9,12,11,12),'lobes':(14,14,17,12),'shell':(14,12,16,14),'wing':(11,13,12,15),'legs':(10,13,10,15),'bell':(7,11,8,10)}.get(family,(8,8,8,8))[i],strength=.95) for i,r in enumerate(rows)]


def field(i,x,y):
    """Thirty-two periodic structures, from angular mineral faces to radial membranes."""
    a=x-floor(x+.5); b=y-floor(y+.5); r=hypot(a,b); t=atan2(b,a)
    X=2*pi*x; Y=2*pi*y
    if i==0:return cos(31*r+2*cos(5*t)*r+sin(Y+sin(X)))
    if i==1:return cos(18*hypot(a,abs(b)-.43)+1.8*cos(2*X))
    if i==2:return cos(8*(abs(a+.15*sin(2*Y)) + abs(b+.18*sin(X))))**7
    if i==3:return cos(17*r-2.6*cos(3*t))
    if i==4:return sin(15*r-2*t+3*cos(t)+1.4*sin(X))
    if i==5:return cos(11*abs(a)+3*sin(Y+10*abs(a))+.9*cos(4*X))
    if i==6:return cos(19*r+3.4*cos(6*t)*r*2)
    if i==7:return sin(2*X+1.3*cos(Y))*cos(2*Y+1.3*sin(X))
    if i==8:return cos(21*max(abs(a),abs(.5*a+.87*b),abs(.5*a-.87*b)))
    if i==9:return sin(X)*cos(Y)+.54*sin(Y)*cos(X+Y)
    if i==10:return cos(18*max(abs(a+.08*cos(Y)),abs(b)))**3
    if i==11:return sin(8*t+3*r)*cos(9*r)
    if i==12:return cos(22*r+1.8*cos(8*t))*cos(3*t)
    if i==13:return cos(12*t+4*sin(9*r)+8*r)
    if i==14:return cos(14*r-4*abs(cos(4*t)))
    if i==15:return sin(24*r-3*t+1.2*cos(5*t))
    if i==16:return cos(19*(b+.64*abs(a))+.8*sin(4*X))*cos(2*X)
    if i==17:return cos(23*hypot(a*.72,b*1.4)+1.5*sin(t))*cos(Y)
    if i==18:return sin(18*(abs(a)+abs(b)))*cos(2*X-Y)
    if i==19:return sin(3*Y+2.3*cos(X)+.7*cos(3*X))
    if i==20:return cos(37*abs(a+.14*sin(Y+.8*sin(2*Y))))*cos(Y+11*abs(a))
    if i==21:return cos(14*r+2*cos(4*t))*sin(X+Y)
    if i==22:return cos(14*hypot(a*1.45,b*.7))*cos(2*Y-X)
    if i==23:return cos(18*max(abs(a+b*.32),abs(b-a*.32))+.8*cos(X+2*Y))
    if i==24:return cos(3*Y+2*sin(X+.8*sin(Y))+2*cos(X+Y))
    if i==25:return sin(21*r+2*cos(3*t)+1.3*sin(X+Y))
    if i==26:return cos(22*(abs(a)+abs(b))+.9*cos(3*Y))*cos(X-Y)
    if i==27:return cos(17*b+12*abs(a+.12*sin(Y)))*sin(X+1.2*cos(Y))
    if i==28:return cos(10*t+1.4*cos(4*t)+11*r)*sin(8*r)
    if i==29:return sin(17*hypot(a-.22,b))+ .62*cos(19*hypot(a+.24,b))
    if i==30:return cos(3*X+2.5*sin(Y+1.6*sin(2*Y+X)))*sin(Y)
    return cos(3*X+.9*cos(Y)+1.3*cos(2*Y))*cos(Y+.7*sin(X))


def chunk(kind,payload):
    return pack('>I',len(payload))+kind+payload+pack('>I',crc32(kind+payload)&0xffffffff)


def write_tile(path,name,fin=False,size=512):
    index=RECIPES[name]
    palette=[bytes.fromhex(c) for c in ROWS[index][2:]]
    if fin:palette=[palette[0],palette[2],palette[1],palette[3]]
    ramp=[]
    for n in range(256):
        v=n/255
        limits=(0,.44,.77,1)
        j=0 if v<limits[1] else 1 if v<limits[2] else 2
        k=(v-limits[j])/(limits[j+1]-limits[j])
        ramp.append(bytes(round(a+(b-a)*k) for a,b in zip(palette[j],palette[j+1])))
    raw=bytearray()
    for py in range(size):
        raw.append(0)
        v=(py+.5)/size
        for px in range(size):
            u=(px+.5)/size
            if fin:
                x=4*v+.34*sin(2*pi*u); y=8*u+v
                k=field((index+9)%32,x,y)
            else:
                x=(4+index%3)*u+.23*sin(2*pi*(u+v))
                y=(4+index%2)*v+.19*cos(2*pi*u)
                k=field(index,x,y)
            relief=.5+.40*k+.09*cos(2*pi*(x-y)+3*k)
            raw.extend(ramp[max(0,min(255,int(relief*255)))])
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',pack('>IIBBBBB',size,size,8,2,0,0,0))+
                           chunk(b'IDAT',compress(raw,6))+chunk(b'IEND',b''))
