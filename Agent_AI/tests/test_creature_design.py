import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_confirmed_steps as fixtures
from confirmed_assets import save, validate_looks
from confirmed_console import creature_menu, guided_run, guided_step
from creature_design import design
from design_review import render_cards
from swim_math import path_sample, stroke_phase


class DesignTests(unittest.TestCase):
    setUp=fixtures.ConfirmedStepsTests.setUp

    def test_mesh_prompt_accepts_input_before_rig_lookup(self):
        data=self.c.checked()
        data['metadata']['meshes']*=2
        save(self.c.path,data)
        answers=iter(['1','', '0'])
        app=SimpleNamespace(ask=lambda _:next(answers),write=lambda _:None)
        data['metadata']['meshes'][0].update(name='Fish',faces=10)
        save(self.c.path,data)
        with patch('rigging.latest',side_effect=AssertionError('mesh not selected')):
            creature_menu(app,self.c,design_first=True)
        self.assertNotIn('mesh_index',self.c.checked())

    def test_broken_status_leaves_menu_without_polling(self):
        app=SimpleNamespace(write=lambda _:None)
        with patch.object(self.c,'checked',side_effect=ValueError('source changed')) as read:
            creature_menu(app,self.c,design_first=True)
            self.assertEqual(read.call_count,1)

    def test_old_approved_looks_can_be_reworked_then_resume(self):
        self.c.approve('bindings',self.bindings,'fixture')
        self.assertEqual(guided_step(self.c,design_first=True)[0],'parts')
        from paint_regions import identity
        d=self.c.checked()
        d['part_masks']={'target':identity(d),'hashes':['fixture']}
        save(self.c.path,d)
        self.assertEqual(guided_step(self.c,design_first=True)[0],'looks')
        self.c.approve('looks',self.c.checked()['looks'],'fixture',visually_reviewed=True)
        self.assertEqual(guided_step(self.c,design_first=True)[0],'regions')

    def test_cancel_never_repeats_same_action(self):
        app=SimpleNamespace(write=lambda _:None)
        with patch('confirmed_console.advance') as advance:
            guided_run(app,self.c)
            advance.assert_called_once()

    def test_family_selection_and_preserved_material_ids(self):
        with patch('creature_design.linked_movement',return_value=[{'text':'단단한 등껍질과 양옆 막'}]):
            looks,_,_,mode,_,_=design(self.c)
        validate_looks(looks)
        self.assertEqual(mode,'1')
        self.assertEqual([x['name'] for x in looks],[x['name'] for x in self.c.checked()['looks']])
        self.assertIn('chevrons',{x['pattern'] for x in looks})
        d=self.c.checked();d.update(id='04_JellyfishMoon',surface_regions=None)
        with patch.object(self.c,'checked',return_value=d):
            jelly,*_,mode,_,_=design(self.c)
            self.assertEqual(mode,'4')
            self.assertNotEqual([x['pattern'] for x in jelly],[x['pattern'] for x in looks])
            d['metadata'].update(bones=5,animations=[{'name':'Swim','duration':2}])
            self.assertEqual(design(self.c)[3],'5')

    def test_unmodified_review_renders_are_reused(self):
        d=self.c.checked();d['metadata']['meshes'][0]['name']='Fixture'
        save(self.c.path,d)
        self.c.approve('bindings',self.bindings,'fixture')
        looks=d['looks']
        previous={json.dumps(x,sort_keys=True):b'image' for x in looks}
        with patch('design_review.subprocess.run',side_effect=AssertionError('redundant render')):
            cards=render_cards(self.c,looks,previous)
        self.assertEqual(len(cards),5)

    def test_loop_and_heading_follow_each_travel_profile(self):
        for mode in ['bell_pulse','body_wave','fins_tail','fins_only','existing']:
            a,_=path_sample(0,4,2,24,mode);b,_=path_sample(24,4,2,24,mode)
            self.assertLess(math.dist(a,b),1e-10)
            a,yaw=path_sample(3,4,2,24,mode);b,_=path_sample(3.0001,4,2,24,mode)
            self.assertAlmostEqual(math.atan2(b[1]-a[1],b[0]-a[0]),yaw,places=4)
        self.assertNotEqual(stroke_phase(.7,'short_pulse'),stroke_phase(.7,'stroke_glide'))
