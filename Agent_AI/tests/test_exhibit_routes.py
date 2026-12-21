import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from exhibit_routes import create_route, measure
from confirmed_storage import extracted_folder


class ExhibitRouteTests(unittest.TestCase):
    def test_smooth_wrap_and_bounded_heading(self):
        for n in (1,2,3,5,6,7,8):
            with self.subTest(n=n):
                route = create_route(n)
                info = measure(route)
                self.assertLess(math.dist(route[0][:3], route[-1][:3]), 1e-6)
                self.assertAlmostEqual(route[-1][5]-route[0][5], 360, places=4)
                self.assertLess(info['max_yaw_step_deg'], 2)
                slow, fast = info['speed_cm_s']
                self.assertGreater(slow, 0)
                self.assertLess(fast/slow, 1.001)
                first = [b-a for a,b in zip(route[0],route[1])]
                last = [b-a for a,b in zip(route[-2],route[-1])]
                self.assertLess(math.dist(first[:3],last[:3]), .001)

    def test_vertical_bell_and_level_crawl(self):
        bell = create_route(4)
        self.assertTrue(all(row[0:2]==[0,0] and row[3:]==[0,0,0] for row in bell))
        self.assertAlmostEqual(measure(bell)['span_cm'][2],21,places=1)
        self.assertTrue(all(row[2:5]==[0,0,0] for row in create_route(5)))

    def test_named_zip_points_to_managed_extracted_directory(self):
        zip_path = Path('전달/01_Footballfish.zip')
        cache = 'rig_'+'a'*32
        self.assertEqual(extracted_folder(zip_path,{'cache_folder':cache}),zip_path.parent/cache)
        for name in ('../원본', '/tmp', 'manual', 'rig_'):
            with self.assertRaises(ValueError):
                extracted_folder(zip_path,{'cache_folder':name})
