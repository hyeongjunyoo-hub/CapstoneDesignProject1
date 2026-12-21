"""실제 macOS JPEG 준비와 원본/전송 확인/중복/취소/EXIF 방향 검증."""

import base64
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from pipeline import Workflow
from reference_prepare import ReferencePreparation,jpeg_info,convert_jpeg
from references import data_url,MAX_REFERENCE_BYTES
from storage import digest


def png(width=2,height=3):
    def chunk(k,d):return struct.pack('>I',len(d))+k+d+struct.pack('>I',zlib.crc32(k+d)&0xffffffff)
    raster=b''.join(b'\0'+bytes(v for x in range(width) for v in (20+x*130,30+y*70,220-x*40-y*30)) for y in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raster))+chunk(b'IEND',b'')


def exif(raw,orientation):
    payload=b'Exif\0\0II'+struct.pack('<HIH',42,8,1)+struct.pack('<HHI',0x112,3,1)+struct.pack('<H',orientation)+b'\0'*6
    return raw[:2]+b'\xff\xe1'+struct.pack('>H',len(payload)+2)+payload+raw[2:]


def corners(raw):
    """PNG 문서의 필터를 풀어 테스트 이미지의 네 모서리 RGB를 읽는다."""
    pos=8;compressed=b''
    while pos<len(raw):
        size=int.from_bytes(raw[pos:pos+4],'big');kind=raw[pos+4:pos+8];data=raw[pos+8:pos+8+size]
        if kind==b'IHDR':width,height,depth,color,_,_,interlace=struct.unpack('>IIBBBBB',data)
        if kind==b'IDAT':compressed+=data
        pos+=size+12
    assert depth==8 and color in {2,6} and interlace==0
    channels=3 if color==2 else 4;stride=width*channels;decoded=zlib.decompress(compressed)
    previous=[0]*stride;rows=[];at=0
    for _ in range(height):
        kind=decoded[at];row=list(decoded[at+1:at+stride+1]);at+=stride+1
        for x in range(stride):
            left=row[x-channels] if x>=channels else 0;up=previous[x];ul=previous[x-channels] if x>=channels else 0
            if kind==1:predict=left
            elif kind==2:predict=up
            elif kind==3:predict=(left+up)//2
            elif kind==4:
                p=left+up-ul;dist=[abs(p-left),abs(p-up),abs(p-ul)];predict=(left,up,ul)[dist.index(min(dist))]
            else:assert kind==0;predict=0
            row[x]=(row[x]+predict)&255
        rows.append(row);previous=row
    return [tuple(rows[y][x*channels:x*channels+3]) for y,x in ((0,0),(0,width-1),(height-1,0),(height-1,width-1))]


@unittest.skipUnless(Path('/usr/bin/sips').is_file(),'프로젝트의 macOS 기본 변환기 시험')
class NativeReferencePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        self.work=self.root/'work';self.work.mkdir();self.flow=Workflow(self.work,mode='demo');self.flow.draft('오프라인 변환 시험')
        self.source=self.root/'원본 사진.JPG';original=self.root/'source.png';original.write_bytes(png())
        subprocess.run(['/usr/bin/sips','-s','format','jpeg',str(original),'--out',str(self.source)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.raw=self.source.read_bytes();self.before=digest(self.source)
    def tearDown(self):self.temp.cleanup()
    def select(self):self.flow.set_references([(self.source,'형태 참고')],'모의 사용자','준비된 PNG 전송 확인')
    def test_jpeg_original_unchanged_png_only_payload_and_reselection_reuses_one_copy(self):
        with patch('reference_prepare.convert_jpeg',wraps=convert_jpeg) as converter:
            self.select();first=self.flow.status()['references'][0]
            path=self.flow.checked(first['artifact']);self.assertEqual(first['source_name'],self.source.name)
            self.assertEqual(first['source_format'],'JPEG');self.assertTrue(first['converted_to_png'])
            self.assertTrue(path.read_bytes().startswith(b'\x89PNG'))
            url=data_url(path,first['artifact']);self.assertTrue(url.startswith('data:image/png;base64,'))
            self.assertEqual(base64.b64decode(url.split(',')[1]),path.read_bytes())
            paths=set(self.work.rglob('*'));self.select()
            self.assertEqual(self.flow.status()['references'][0]['artifact'],first['artifact'])
            self.assertEqual(set(self.work.rglob('*')),paths)
            self.assertEqual(converter.call_count,1)
        self.assertEqual(digest(self.source),self.before)
        self.assertFalse((self.work/'참고_원본').exists())
    def test_unconfirmed_new_conversion_is_removed_on_cancel(self):
        with ReferencePreparation(self.work) as session:
            item=session.prepare(self.source);path=item['image']['path'];self.assertTrue(path.exists())
        self.assertFalse(path.exists());self.assertEqual(digest(self.source),self.before)
    def test_jpeg_with_png_name_is_detected_and_reuses_same_content(self):
        disguised=self.root/'이름만PNG.png';disguised.write_bytes(self.raw)
        with ReferencePreparation(self.work) as session:
            first=session.prepare(self.source);other=session.prepare(disguised)
            self.assertEqual(other['source_format'],'JPEG');self.assertTrue(other['reused'])
            self.assertEqual(first['image']['path'],other['image']['path'])
        self.assertEqual(disguised.read_bytes(),self.raw)
    def test_exif_all_eight_orientations_keep_visual_direction_without_resizing(self):
        with ReferencePreparation(self.work) as session:
            baseline=session.prepare(self.source);reference=corners(baseline['image']['raw'])
            orders={1:(0,1,2,3),2:(1,0,3,2),3:(3,2,1,0),4:(2,3,0,1),
                    5:(0,2,1,3),6:(2,0,3,1),7:(3,1,2,0),8:(1,3,0,2)}
            for orientation,order in orders.items():
                source=self.root/f'orientation_{orientation}.jpeg';source.write_bytes(exif(self.raw,orientation))
                item=session.prepare(source);image=item['image'];actual=corners(image['raw'])
                self.assertEqual((image['width'],image['height']),(3,2) if orientation>=5 else (2,3))
                for rgb,idx in zip(actual,order):
                    self.assertTrue(all(abs(a-b)<=3 for a,b in zip(rgb,reference[idx])),(orientation,actual,reference))
    def test_numeric_jpeg_menu_and_quoted_path_both_prepare_before_consent(self):
        directory=self.root/'Agent_AI/생물레퍼런스이미지';directory.mkdir(parents=True);path=directory/'새 사진.JPEG';path.write_bytes(self.raw)
        answers=iter(['1','형태 참고','확인']);output=[]
        app=ConsoleApp(root=self.root/'Agent_AI',mode='demo',read=lambda _:next(answers),write=output.append);app.actor_name='모의 사용자'
        app.choose_references(self.flow)
        self.assertEqual(self.flow.status()['references'][0]['source_name'],path.name)
        self.assertTrue(any('자동 준비' in line for line in output))
        before=self.flow.status();answers=iter(['경로',shlex.quote(str(path)),'','형태 참고',''])
        app.read=lambda _:next(answers);app.choose_references(self.flow)
        self.assertEqual(self.flow.status(),before)
    def test_changed_source_after_preview_does_not_update_selection(self):
        before=self.flow.status()
        with ReferencePreparation(self.work) as session:
            item=session.prepare(self.source);image=item['image']
            expected={'source_sha256':item['source_sha256'],'source_bytes':item['source_bytes'],'png_sha256':image['sha256'],'png_bytes':image['bytes']}
            self.source.write_bytes(self.raw+b'\n')
            with self.assertRaisesRegex(ValueError,'바뀌었습니다'):
                self.flow.set_references([(self.source,'형태')],'모의','확인',expected_sources=[expected])
        self.assertEqual(self.flow.status(),before)
    def test_modified_conversion_is_kept_and_not_overwritten(self):
        self.select();item=self.flow.status()['references'][0];path=self.flow.checked(item['artifact']);path.write_bytes(png())
        modified=path.read_bytes()
        with ReferencePreparation(self.work) as session:
            with self.assertRaisesRegex(ValueError,'변경'):session.prepare(self.source)
        self.assertEqual(path.read_bytes(),modified)
    def test_output_size_limit_is_not_bypassed_by_jpeg_conversion(self):
        with patch('reference_prepare.convert_jpeg',side_effect=lambda raw,target,orientation:target.write_bytes(b'x'*(MAX_REFERENCE_BYTES+1))):
            with ReferencePreparation(self.work) as session:
                with self.assertRaisesRegex(ValueError,'4MB'):session.prepare(self.source)
        self.assertEqual(digest(self.source),self.before)


class JPEGHeaderTests(unittest.TestCase):
    def test_oversized_jpeg_is_blocked_before_decoder(self):
        payload=b'\x08'+struct.pack('>HH',3000,3000)+b'\x03'+b'\x01\x11\x00'*3
        raw=b'\xff\xd8\xff\xc0'+struct.pack('>H',len(payload)+2)+payload+b'\xff\xda\x00\x02\x00\xff\xd9'
        with self.assertRaisesRegex(ValueError,'4메가픽셀'):jpeg_info(raw)
