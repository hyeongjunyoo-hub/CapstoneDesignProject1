import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from creature_design import layouts_for, validate_layouts
from paint_regions import SIZE, encode_mask
from swim_gallery import animation


class RegionTests(unittest.TestCase):
    def test_palette_survives_export(self):
        raw = bytes([0,1,2,3]) * (SIZE*SIZE//4)
        encoded = encode_mask(raw)
        length = int.from_bytes(encoded[33:37], 'big')
        row = zlib.decompress(encoded[41:41+length])
        self.assertEqual(row[:13], bytes.fromhex('00 ff0000 00ff00 0000ff 000000'))
        with self.assertRaises(ValueError):
            encode_mask(bytes([4]) * SIZE*SIZE)

    def test_layouts_preserve_approved_spacing(self):
        looks = [{'name':str(i)} for i in range(4)]
        data = {'id':'JellyfishMoon','looks':looks}
        styles = layouts_for(data,looks)
        styles['2']['fin_center'] = .88
        data['regional_styles'] = styles
        self.assertEqual(layouts_for(data, looks)['2']['fin_center'], .88)
        self.assertEqual(len({s['offset'] for s in styles.values()}),4)
        styles['2']['width'] = float('nan')
        with self.assertRaises(ValueError):
            validate_layouts(looks,styles)

    def test_offline_animation_has_each_frame_and_cycle_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(2):
                (Path(tmp)/f'pose_{i:02}.png').write_bytes(encode_mask(bytes([i])*SIZE*SIZE))
            png=animation(Path(tmp).resolve(),'pose',range(2),3)
        frames=png.index(b'acTL')+4
        self.assertEqual(struct.unpack_from('>II',png,frames),(2,0))
        self.assertEqual(png.count(b'fcTL'),2)
        ticks=png.index(b'fcTL')+4+20
        self.assertEqual(struct.unpack_from('>HH',png,ticks),(1500,1000))
