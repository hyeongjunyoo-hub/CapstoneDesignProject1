"""Exercise the same C++ path sampler used by the runtime component on the actual presets."""
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from exhibit_package import PLUGIN, TEMPLATES, projected_point


class WallProjectionTests(unittest.TestCase):
    def test_current_project_calibration(self):
        asset = ROOT.parent/'CapstoneDesignProject1/Content/CDP_Level/NDC_DeepSea_3Wall.uasset'
        if not asset.exists():
            self.skipTest('Team nDisplay project is not checked out')
        raw = asset.read_bytes()
        config, _ = json.JSONDecoder().raw_decode(raw[raw.index(b'{"nDisplay"'):].decode(errors='replace'))
        scene = config['nDisplay']['scene']
        eye = scene['cameras']['DefaultViewPoint']['location']
        self.assertEqual(eye, dict(x=0,y=0,z=50))
        for side, width, x, y in [('Front',320,100,0),('Left',355,-77.5,-160),('Right',355,-77.5,160)]:
            screen = scene['screens']['Screen_'+side]
            self.assertEqual(screen['size'], dict(width=width,height=240))
            self.assertEqual(screen['location'], dict(x=x,y=y,z=50))

    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler required')
    def test_runtime_positions_project_to_published_wall_ranges(self):
        code = r'''
#include "WallPath.h"
#include <cstdio>
int main() {
    int shape;
    WallPath::Settings s{};
    while (std::scanf("%d%lf%lf%lf%lf%lf%lf", &shape, &s.Center, &s.Width,
        &s.MidHeight, &s.Height, &s.Distance, &s.Depth) == 7) {
        s.Mode = static_cast<WallPath::Shape>(shape);
        for (int i=0; i<=720; ++i) {
            const auto v = WallPath::Sample(s, i/720.);
            std::printf("%.10f %.10f %.10f\n", v.X, v.Y, v.Z);
        }
    }
}'''
        shapes = ['ORBIT','FIGURE_EIGHT','VERTICAL_BOB','FLOOR_CRAWL']
        presets = json.loads((TEMPLATES/'exhibit_presets.json').read_text())
        for number in range(1, 9):
            self.assertTrue(any(name.startswith(f'{number:02d}_') for name in presets))
        self.assertIn('deepcreature_011', presets)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/'sample.cpp'
            src.write_text(code)
            exe = Path(tmp)/'sample'
            subprocess.run(['c++','-std=c++17','-I',str(PLUGIN/'Source/CreatureExhibitMotion/Private'),
                            str(src),'-o',str(exe)], check=True)
            for name,p in presets.items():
                with self.subTest(creature=name):
                    args = [shapes.index(p['path_shape']), *(p[k] for k in ('wall_center_cm','wall_width_cm',
                            'wall_mid_height_cm','wall_height_cm','view_distance_cm','depth_swing_cm'))]
                    run = subprocess.run([str(exe)],input=' '.join(map(str,args)),text=True,capture_output=True,check=True)
                    points = [tuple(map(float,line.split())) for line in run.stdout.splitlines()]
                    self.assertEqual(len(points),721)
                    self.assertLess(math.dist(points[0],points[-1]), 1e-7)
                    horizontal, vertical = [], []
                    for i,(x,y,z) in enumerate(points):
                        # Ray-plane intersections independently of the runtime's polar formula.
                        hits = []
                        if x > 0 and abs(100*y/x) <= 160: hits.append((100/x,100*y/x))
                        if abs(y)>1e-8 and 160*x/abs(y)<=100:
                            hits.append((160/abs(y),math.copysign(260-160*x/abs(y),y)))
                        t,u = min(hits)
                        h = t*z
                        self.assertLess(math.dist((u,h),projected_point(p,i/720)),1e-6)
                        horizontal.append(u)
                        vertical.append(h)
                    self.assertAlmostEqual(max(horizontal)-min(horizontal),p['wall_width_cm'],places=5)
                    self.assertAlmostEqual(max(vertical)-min(vertical),p['wall_height_cm'],places=5)
                    if p['path_shape']=='VERTICAL_BOB':
                        self.assertTrue(all(pt[:2]==points[0][:2] for pt in points))
                    else:
                        self.assertGreater(min(math.dist(a,b) for a,b in zip(points,points[1:])),.01)
                    if name == 'deepcreature_011':
                        # Include the loop seam and both reversals across the side walls.
                        dt = p['loop_seconds'] / (len(points) - 1)
                        headings = [math.atan2(b[1]-a[1], b[0]-a[0]) for a,b in zip(points,points[1:])]
                        turns = [abs(math.degrees(math.remainder(b-a, math.tau))) / dt
                                 for a,b in zip(headings, headings[1:] + headings[:1])]
                        self.assertLess(max(turns), 20)
                        self.assertGreater(min(math.dist(a[:2], b[:2]) / dt
                                               for a,b in zip(points, points[1:])), 25)
