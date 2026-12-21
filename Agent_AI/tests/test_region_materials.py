import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from confirmed_assets import ConfirmedCreature,digest,save,default_proposals
from region_materials import checked_regions,approve_regions


class RegionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.creature=ConfirmedCreature(self.root,'Test')
        source=self.creature.folder/'원본';source.mkdir(parents=True)
        (source/'model.fbx').write_bytes(b'fixture')
        self.creature.register(source,inspector=lambda p:{'bones':0,'skins':0,'meshes':[{'uv_sets':1,'slots':['Body']}],'animations':[]})
        (self.creature.folder/'mask.png').write_bytes(b'fixture mask')
        data=self.creature.checked();data['looks']=default_proposals()
        data['surface_regions']={'mask':'mask.png','mask_sha256':digest(self.creature.folder/'mask.png'),
            'source_fbx_sha256':data['files']['model.fbx'],
            'shell_tints':{v['name']:'#AABBCC' for v in data['looks']}}
        save(self.creature.path,data)

    def test_boundary_needs_explicit_confirmation(self):
        self.assertIsNotNone(checked_regions(self.creature,False))
        with self.assertRaises(ValueError):checked_regions(self.creature)
        approve_regions(self.creature,'test')
        self.assertEqual(checked_regions(self.creature)['approved_by'],'test')

    def test_changed_mask_invalidates_confirmation(self):
        approve_regions(self.creature,'test')
        (self.creature.folder/'mask.png').write_bytes(b'changed')
        with self.assertRaises(ValueError):checked_regions(self.creature)

    def test_other_model_and_missing_palette_blocked(self):
        data=self.creature.checked();data['surface_regions']['source_fbx_sha256']='other';save(self.creature.path,data)
        with self.assertRaises(ValueError):checked_regions(self.creature,False)
        data['surface_regions']['source_fbx_sha256']=data['files']['model.fbx']
        data['surface_regions']['shell_tints']={};save(self.creature.path,data)
        with self.assertRaises(ValueError):checked_regions(self.creature,False)

    def test_regular_export_cannot_drop_region(self):
        from confirmed_delivery import export_confirmed
        with self.assertRaisesRegex(ValueError,'부위별'):export_confirmed(self.creature,'test')

    def test_four_region_variants_gate_pattern_and_emission(self):
        import runpy,shutil
        from test_confirmed import fake_ue
        from rig_delivery import TEMPLATE,MATERIAL_TEMPLATE
        ue=fake_ue();ue.load_asset=ue.EditorAssetLibrary.load_asset
        folder=self.root/'render';folder.mkdir();shutil.copyfile(MATERIAL_TEMPLATE,folder/'confirmed_builder.py')
        looks=default_proposals()
        config={'looks':looks,'bindings':[{'slot':'Body','base':'color.png','emission':None,'opacity':None,'opacity_channel':'R','roughness':None,'metallic':None}],
            'mesh':{'slots':['Body'],'uv_sets':1},'surface_regions':{'mask':'mask.png','shell_tints':{x['name']:'#AACCDD' for x in looks}}}
        variants=runpy.run_path(str(TEMPLATE))['create_variants'](folder,ue,'/Game/Test',config,{})
        self.assertEqual(len(variants),8)
        self.assertTrue(all(len(v)==1 for v in variants.values()))
        self.assertEqual(sum(1 for _,name,_ in ue._test.vectors if name=='ShellTint'),8)
        inverses=[n for n in ue._test.nodes if type(n).__name__=='OneMinus']
        self.assertEqual(len(inverses),1)
        self.assertTrue(any(source is inverses[0] and type(target).__name__=='Multiply' for source,_,target,_ in ue._test.connections))
        self.assertFalse(any(prop=='MP_WORLD_POSITION_OFFSET' for _,prop in ue._test.properties))


if __name__=='__main__':unittest.main()
