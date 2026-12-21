"""개체 식별자에 의존하지 않는 새 Blender 결과 → 재질 연결 판독."""

import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from material_profile import connect_material_stage


class MaterialProfileTests(unittest.TestCase):
    def result(self,interior=True):
        return {'after':[{'name':'AnyOuter','materials':['AnyMembrane'],'uv':[{'nonfinite_triangles':0}]}],
                'interior_meshes':[{'name':'AnyTissue','materials':['AnyTissueSlot']}] if interior else [],
                'textures':[{'role':r,'file':'textures/baked/'+r+'.png',
                    'normal_convention':'DirectX tangent / Green -Y' if r=='normal' else None}
                    for r in ('color','roughness','metallic','normal')],
                'options':{'tissue_color':'#abccff'},'errors':[],
                'roundtrip':{'checks':{'triangles':True,'uv':True,'materials':True}}}

    def test_new_named_meshes_connect_with_or_without_optional_tissue(self):
        for interior in (True,False):
            r=self.result(interior);ready=connect_material_stage(r)
            self.assertEqual(ready['status'],'ready_after_human_check')
            self.assertEqual(r['material_profile']['outer_slot'],'AnyMembrane')
            self.assertEqual(r['material_profile']['tissue_slot'],'AnyTissueSlot' if interior else None)
            self.assertEqual(ready['quality_decision'],'사람 확인 필요')

    def test_missing_color_failure_bad_roundtrip_or_multi_slot_does_not_connect(self):
        for change in ('color','error','roundtrip','slots','uv','normal'):
            r=self.result()
            if change=='color':r['textures']=r['textures'][1:]
            elif change=='error':r['errors']=['remesh failed']
            elif change=='roundtrip':r['roundtrip']['checks']['uv']=False
            elif change=='slots':r['after'][0]['materials'].append('unmapped_slot')
            elif change=='uv':r['after'][0]['uv']=[]
            else:r['textures'][-1]['normal_convention']='unknown'
            ready=connect_material_stage(r)
            self.assertEqual(ready['status'],'needs_input',change)
            self.assertTrue(ready['reasons'],change)
            self.assertNotIn('material_profile',r,change)
