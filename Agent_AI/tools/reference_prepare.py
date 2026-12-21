"""로컬 JPEG→PNG 참고 준비. 원본 불변·선택 전 캐시 정리·선택 후 변환본 재사용."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from references import MAX_REFERENCE_BYTES, inspect_reference, validate_reference
from storage import digest, state_artifacts

VERSION=1
EXTENSIONS={'.png','.jpg','.jpeg'}


def _orientation(payload):
    if not payload.startswith(b'Exif\0\0'):return None
    tiff=payload[6:]
    if len(tiff)<8 or tiff[:2] not in (b'II',b'MM'):raise ValueError('JPEG 방향 정보가 손상됐습니다.')
    endian='<' if tiff[:2]==b'II' else '>'
    def number(fmt,offset):return struct.unpack_from(endian+fmt,tiff,offset)[0]
    try:
        if number('H',2)!=42:raise ValueError
        at=number('I',4);count=number('H',at)
        if at+2+count*12+4>len(tiff):raise ValueError
        for i in range(count):
            pos=at+2+i*12
            if number('H',pos)==0x112:
                if number('H',pos+2)!=3 or number('I',pos+4)!=1:raise ValueError
                value=number('H',pos+8)
                if value==0:return 1
                if not 1<=value<=8:raise ValueError
                return value
    except (ValueError,struct.error):raise ValueError('JPEG 방향 정보를 확인할 수 없습니다. 다른 사본을 선택하세요.') from None
    return None


def jpeg_info(raw):
    if not raw.startswith(b'\xff\xd8\xff') or b'\xff\xd9' not in raw:
        raise ValueError('완전한 JPEG 파일을 확인할 수 없습니다.')
    pos=2;size=None;orientation=None
    sof={0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf}
    while pos<len(raw):
        if raw[pos]!=255:raise ValueError('JPEG 헤더가 손상됐습니다.')
        while pos<len(raw) and raw[pos]==255:pos+=1
        if pos>=len(raw):break
        marker=raw[pos];pos+=1
        if marker in {0xd9,0xda}:break
        if marker in {0x01,*range(0xd0,0xd9)}:continue
        if pos+2>len(raw):break
        length=int.from_bytes(raw[pos:pos+2],'big')
        if length<2 or pos+length>len(raw):raise ValueError('JPEG 헤더가 손상됐습니다.')
        payload=raw[pos+2:pos+length];pos+=length
        if marker in sof:
            if len(payload)<6 or payload[0]!=8:raise ValueError('지원하는 8비트 JPEG 형식이 아닙니다.')
            height,width=struct.unpack('>HH',payload[1:5]);size=(width,height)
        if marker==0xe1:
            value=_orientation(payload)
            if value is not None:
                if orientation is not None and orientation!=value:raise ValueError('JPEG 방향 정보가 서로 충돌합니다.')
                orientation=value
    if size is None:raise ValueError('JPEG 크기를 확인할 수 없습니다.')
    if raw.rfind(b'\xff\xd9')<pos:raise ValueError('JPEG 이미지 데이터가 끝까지 저장되지 않았습니다.')
    width,height=size
    if not (1<=width<=4096 and 1<=height<=4096 and width*height<=4*1024*1024):
        raise ValueError('JPEG도 4096px 이내·총 4메가픽셀 이하여야 합니다. 원본을 자동 축소하지 않습니다.')
    return width,height,orientation or 1


def _strip_exif(raw):
    if len(raw)>MAX_REFERENCE_BYTES:raise ValueError('변환한 PNG가 4MB 제한을 넘습니다. 더 작은 사본을 선택하세요. 자동 축소하지 않았습니다.')
    validate_reference(raw)
    output=bytearray(raw[:8]);pos=8
    while pos<len(raw):
        length=int.from_bytes(raw[pos:pos+4],'big');end=pos+length+12
        if raw[pos+4:pos+8]!=b'eXIf':output.extend(raw[pos:end])
        pos=end
    return bytes(output)


def convert_jpeg(raw,output,orientation):
    """프로젝트의 macOS 기본 도구만 사용한다. 확대/축소/조명·색상 생성 없음."""
    executable=Path('/usr/bin/sips')
    if not executable.is_file():raise ValueError('현재 JPEG 자동 준비는 macOS의 sips가 필요합니다.')
    with tempfile.TemporaryDirectory(prefix='jpeg-',dir=output.parent) as temporary:
        folder=Path(temporary);source=folder/'source.jpg';source.write_bytes(raw)
        png=folder/'decoded.png'
        def run(args):
            try:
                completed=subprocess.run([str(executable),*args],stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,
                    env={'PATH':'/usr/bin:/bin','LANG':'C'})
            except (OSError,subprocess.TimeoutExpired):raise ValueError('JPEG 변환을 완료하지 못했습니다. 원본은 유지했습니다.') from None
            if completed.returncode:raise ValueError('JPEG를 읽지 못했습니다. 손상 여부나 다른 사본을 확인하세요.')
        run(['-s','format','png',str(source),'--out',str(png)])
        png.write_bytes(_strip_exif(png.read_bytes()))
        operations={1:[],2:[('-f','horizontal')],3:[('-r','180')],4:[('-f','vertical')],
                    5:[('-r','90'),('-f','horizontal')],6:[('-r','90')],
                    7:[('-r','90'),('-f','vertical')],8:[('-r','270')]}
        for i,(operation,value) in enumerate(operations[orientation]):
            next_png=folder/f'orientation_{i}.png'
            run([operation,value,str(png),'--out',str(next_png)])
            png=next_png
        output.write_bytes(_strip_exif(png.read_bytes()))


class ReferencePreparation:
    def __init__(self,work):
        self.work=Path(work).resolve();self.root=self.work/'흐름/참고_변환';self.created=set()
    def __enter__(self):return self
    def __exit__(self,*_):
        self.cleanup()
    def prepare(self,path):
        source=Path(path).expanduser().resolve()
        if source.suffix.lower() not in EXTENSIONS or source.name.lower().startswith('ref_image_'):
            raise ValueError('PNG/JPG/JPEG를 선택하세요. 삭제된 ref_image 자료는 사용하지 않습니다.')
        if not source.is_file() or not 0<source.stat().st_size<=MAX_REFERENCE_BYTES:
            raise ValueError('참고 원본은 실제 파일이며 장당 4MB 이하여야 합니다. 원본은 자동 축소하지 않습니다.')
        raw=source.read_bytes();source_hash=hashlib.sha256(raw).hexdigest()
        if len(raw)>MAX_REFERENCE_BYTES:raise ValueError('참고 원본이 4MB를 넘습니다.')
        jpeg=raw.startswith(b'\xff\xd8\xff')
        if jpeg:width,height,orientation=jpeg_info(raw)
        else:width,height=validate_reference(raw);orientation=1
        converted=jpeg or source.suffix.lower()!='.png'
        if not converted:image=inspect_reference(source);reused=False
        else:
            if self.root.is_symlink() or not self.root.resolve().is_relative_to(self.work):
                raise ValueError('참고 변환 보관 경로를 확인하세요.')
            self.root.mkdir(parents=True,exist_ok=True)
            folder=self.root/f'v{VERSION}_{source_hash}';output=folder/'reference.png';record=folder/'conversion.json'
            reused=folder.exists()
            if reused:
                if folder.is_symlink() or output.is_symlink() or record.is_symlink() or not record.is_file():
                    raise ValueError('기존 참고 변환 기록을 확인할 수 없습니다. 원본과 기록을 보존했습니다.')
                metadata=json.loads(record.read_text())
                image=inspect_reference(output)
                if (metadata.get('version')!=VERSION or metadata.get('source_sha256')!=source_hash
                        or metadata.get('output')!={k:image[k] for k in ('sha256','bytes')}):
                    raise ValueError('기존 PNG 변환본이 변경됐습니다. 현재 참고 선택을 확인하세요. 덮어쓰지 않았습니다.')
            else:
                with tempfile.TemporaryDirectory(prefix='.prepare-',dir=self.root) as temporary:
                    stage=Path(temporary);target=stage/'reference.png'
                    if jpeg:convert_jpeg(raw,target,orientation)
                    else:target.write_bytes(raw)
                    image=inspect_reference(target)
                    expected=(height,width) if orientation>=5 else (width,height)
                    if (image['width'],image['height'])!=expected:raise ValueError('변환 전후 크기/방향을 확인하지 못했습니다.')
                    if digest(source)!={'sha256':source_hash,'bytes':len(raw)}:
                        raise ValueError('준비 중 원본이 바뀌었습니다. 다시 선택하세요.')
                    metadata={'version':VERSION,'source_sha256':source_hash,'source_bytes':len(raw),
                              'format':'JPEG' if jpeg else 'PNG','orientation':orientation,
                              'output':{k:image[k] for k in ('sha256','bytes')}}
                    (stage/'conversion.json').write_text(json.dumps(metadata,indent=2)+'\n')
                    folder.mkdir(exist_ok=False)
                    try:
                        target.replace(output);(stage/'conversion.json').replace(record)
                        self.created.add(folder)
                    except BaseException:
                        shutil.rmtree(folder);raise
                image=inspect_reference(output)
        return {'image':image,'source_path':source,'source_name':source.name,'source_format':'JPEG' if jpeg else 'PNG',
                'source_sha256':source_hash,'source_bytes':len(raw),'converted':converted,
                'orientation':orientation,'reused':reused}
    def cleanup(self):
        if self.root.is_symlink() or not self.root.is_dir():return
        try:protected=state_artifacts(self.work)
        except (ValueError,OSError,TypeError):return
        for folder in self.created:
            if folder.is_symlink() or not folder.is_dir() or not folder.name.startswith(f'v{VERSION}_'):continue
            output=folder/'reference.png';record=folder/'conversion.json'
            if output.resolve() in protected or not record.is_file() or output.is_symlink() or record.is_symlink():continue
            try:
                metadata=json.loads(record.read_text())
                if set(p.name for p in folder.iterdir())!={'reference.png','conversion.json'} or digest(output)!=metadata['output']:continue
                output.unlink();record.unlink();folder.rmdir()
            except (ValueError,OSError,KeyError):continue
        try:
            if not any(self.root.iterdir()):self.root.rmdir()
        except OSError:pass  # 다른 실행이 사용하는 캐시나 사용자가 바꾼 경로는 남긴다.
