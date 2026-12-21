"""검사된 Blender 프레임을 오프라인에서 재생할 수 있는 APNG로 묶는다."""
import struct
import zlib
from confirmed_assets import safe_file


def chunk(kind, data):
    return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))


def animation(root, prefix, indices, seconds):
    frames=[]
    header=None
    for index in indices:
        png=safe_file(root,f'{prefix}_{index:02}.png').read_bytes()
        if not png.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('유영 미리보기 PNG를 확인하세요.')
        pos=8;blocks=[]
        while pos<len(png):
            length,kind=struct.unpack_from('>I4s',png,pos);data=png[pos+8:pos+8+length];pos+=12+length
            if kind==b'IHDR':
                if header and header!=data:raise ValueError('유영 프레임 형식이 다릅니다.')
                header=data
            if kind==b'IDAT':blocks.append(data)
        if not blocks or header[9] not in (2,6):raise ValueError('RGB 유영 프레임이 필요합니다.')
        frames.append(b''.join(blocks))
    out=bytearray(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+chunk(b'acTL',struct.pack('>II',len(frames),0)))
    sequence=0
    for i,frame in enumerate(frames):
        ctl=struct.pack('>I',sequence)+header[:8]+struct.pack('>IIHHBB',0,0,round(1000*seconds/len(frames)),1000,0,0)
        out+=chunk(b'fcTL',ctl);sequence+=1
        if i==0:out+=chunk(b'IDAT',frame)
        else:out+=chunk(b'fdAT',struct.pack('>I',sequence)+frame);sequence+=1
    return bytes(out+chunk(b'IEND',b''))
