"""승인된 원본 맵과 UV 위의 절차 무늬를 비교 렌더. UE 화면의 대체 검증은 아니다."""
import json,sys,math
from pathlib import Path
import bpy
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from confirmed_assets import safe_file
from rig_worker import setup_render


def material(binding,look,request,jelly):
    m=bpy.data.materials.new('Preview_'+binding['slot']);m.use_nodes=True
    n=m.node_tree.nodes;l=m.node_tree.links;bs=n.get('Principled BSDF')
    def mathnode(op,a,b=None):
        x=n.new('ShaderNodeMath');x.operation=op
        for i,value in enumerate((a,b)):
            if value is None:continue
            if isinstance(value,(int,float)):x.inputs[i].default_value=value
            else:l.new(value,x.inputs[i])
        return x.outputs[0]
    def tex(path):
        t=n.new('ShaderNodeTexImage');t.image=bpy.data.images.load(str(path),check_existing=True);return t.outputs['Color']
    base=tex(safe_file(request['source'],binding['base']))
    uv=n.new('ShaderNodeTexCoord')
    def pattern(look):
        scale=n.new('ShaderNodeVectorMath');scale.operation='SCALE'
        l.new(uv.outputs['UV'],scale.inputs[0]);scale.inputs[3].default_value=look['scale']
        vor=n.new('ShaderNodeTexVoronoi');l.new(scale.outputs[0],vor.inputs['Vector'])
        if look['pattern']=='cells':vor.feature='DISTANCE_TO_EDGE';mask=mathnode('LESS_THAN',vor.outputs['Distance'],.08)
        elif look['pattern']=='spots':mask=mathnode('LESS_THAN',vor.outputs['Distance'],.25)
        else:
            sep=n.new('ShaderNodeSeparateXYZ');l.new(scale.outputs[0],sep.inputs[0])
            if look['pattern']=='rays':a=mathnode('ARCTAN2',sep.outputs['Y'],sep.outputs['X']);a=mathnode('MULTIPLY',a,look['scale'])
            else:a=mathnode('MULTIPLY',mathnode('ADD',sep.outputs['X'],mathnode('MULTIPLY',mathnode('SINE',sep.outputs['Y']),.35)),2*math.pi)
            mask=mathnode('POWER',mathnode('MULTIPLY',mathnode('ADD',mathnode('SINE',a),1),.5),8)
        if look['pattern'] in ('rings','chevrons','lace'):
            x, y = sep.outputs['X'], sep.outputs['Y']
            if look['pattern']=='lace':
                sx=mathnode('SINE',mathnode('MULTIPLY',x,math.pi))
                sy=mathnode('SINE',mathnode('MULTIPLY',y,math.pi))
                mask=mathnode('POWER',mathnode('SUBTRACT',1,mathnode('ABSOLUTE',mathnode('MULTIPLY',sx,sy))),8)
            else:
                if look['pattern']=='rings':
                    dx=mathnode('SUBTRACT',x,look['scale']/2);dy=mathnode('SUBTRACT',y,look['scale']/2)
                    phase=mathnode('SQRT',mathnode('ADD',mathnode('MULTIPLY',dx,dx),mathnode('MULTIPLY',dy,dy)))
                else:
                    phase=mathnode('ADD',y,mathnode('ABSOLUTE',mathnode('SUBTRACT',mathnode('FRACT',x),.5)))
                wave=mathnode('COSINE',mathnode('MULTIPLY',phase,2*math.pi))
                mask=mathnode('POWER',mathnode('MULTIPLY',mathnode('ADD',wave,1),.5),6)
        if look['pattern']=='bars':
            phase=mathnode('ADD',sep.outputs['X'],mathnode('MULTIPLY',sep.outputs['Y'],.45))
            wave=mathnode('COSINE',mathnode('MULTIPLY',phase,2*math.pi))
            band=mathnode('ADD',.5,mathnode('MULTIPLY',2,wave))
            mask=mathnode('MINIMUM',1,mathnode('MAXIMUM',0,band))
        mask=mathnode('MULTIPLY',mask,look['strength'])
        return mask
    mask=pattern(look)
    parts=None
    if request.get('part_files'):
        idx=request['bindings'].index(binding)
        sample=tex(Path(request['part_files'][idx]))
        sample.node.image.colorspace_settings.name='Non-Color'
        parts=n.new('ShaderNodeSeparateColor');l.new(sample,parts.inputs[0])
        layout=request['placement'][look['name']]
        xy=n.new('ShaderNodeSeparateXYZ');l.new(uv.outputs['UV'],xy.inputs[0])
        dist=mathnode('ABSOLUTE',mathnode('SUBTRACT',mathnode('FRACT',mathnode('ADD',xy.outputs['X'],1.5-layout['offset'])),.5))
        gate=mathnode('MINIMUM',1,mathnode('MAXIMUM',0,mathnode('MULTIPLY',12,mathnode('SUBTRACT',layout['width']/2,dist))))
        mask=mathnode('MULTIPLY',mask,mathnode('MULTIPLY',gate,parts.outputs['Red']))
        fin=pattern(dict(pattern=layout['fin'],scale=look['scale']*layout['ratio'],strength=layout['intensity']))
        fd=mathnode('ABSOLUTE',mathnode('SUBTRACT',mathnode('FRACT',mathnode('ADD',xy.outputs['Y'],1.5-layout['fin_center'])),.5))
        fg=mathnode('MINIMUM',1,mathnode('MAXIMUM',0,mathnode('MULTIPLY',12,mathnode('SUBTRACT',layout['fin_width']/2,fd))))
        fin=mathnode('MULTIPLY',fin,mathnode('MULTIPLY',parts.outputs['Green'],fg))
    art=request.get('art_tiles',{}).get(look['name'])
    if art and parts:
        def pigment(path,frequency):
            sample=tex(path)
            coords=n.new('ShaderNodeVectorMath');coords.operation='SCALE'
            l.new(uv.outputs['UV'],coords.inputs[0]);coords.inputs[3].default_value=frequency
            l.new(coords.outputs[0],sample.node.inputs['Vector'])
            return sample
        mask=mathnode('MULTIPLY',mathnode('ADD',mathnode('MULTIPLY',mask,.2),
                      mathnode('MULTIPLY',parts.outputs['Red'],mathnode('MULTIPLY',mathnode('ADD',.65,mathnode('MULTIPLY',gate,.35)),.8*look['strength']))),1)
        fin=mathnode('ADD',mathnode('MULTIPLY',fin,.2),
                     mathnode('MULTIPLY',parts.outputs['Green'],mathnode('MULTIPLY',mathnode('ADD',.55,mathnode('MULTIPLY',fg,.45)),.8*layout['intensity'])))
    region=request.get('regions')
    if region and not parts:mask=mathnode('MULTIPLY',mask,mathnode('SUBTRACT',1,tex(Path(region['mask']))))
    def rgb(color):
        c=[int(color[i:i+2],16)/255 for i in (1,3,5)]
        return [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in c]+[1]
    mix=n.new('ShaderNodeMixRGB');l.new(mask,mix.inputs[0]);l.new(base,mix.inputs[1]);mix.inputs[2].default_value=rgb(look['color'])
    def tinted_pigment(path,frequency,tint):
        node=n.new('ShaderNodeMixRGB');node.inputs[0].default_value=.07
        l.new(pigment(path,frequency),node.inputs[1]);node.inputs[2].default_value=rgb(tint)
        return node.outputs[0]
    if art and parts:l.new(tinted_pigment(art[0],look['scale']/8,look['color']),mix.inputs[2])
    color=mix.outputs[0]
    if parts:
        extra=n.new('ShaderNodeMixRGB');l.new(fin,extra.inputs[0]);l.new(color,extra.inputs[1]);extra.inputs[2].default_value=rgb(layout['tint']);color=extra.outputs[0]
        if art:l.new(tinted_pigment(art[1],look['scale']*layout['ratio']/8,layout['tint']),extra.inputs[2])
    if region:
        shell=n.new('ShaderNodeMixRGB');shell.blend_type='MULTIPLY';shell.inputs[0].default_value=.45
        l.new(base,shell.inputs[1]);shell.inputs[2].default_value=rgb(region['shell_tints'][look['name']])
        shell_output=shell.outputs[0]
        if art:
            channels=n.new('ShaderNodeSeparateColor');l.new(base,channels.inputs[0])
            value=mathnode('MAXIMUM',channels.outputs[0],mathnode('MAXIMUM',channels.outputs[1],channels.outputs[2]))
            tone=n.new('ShaderNodeMixRGB');tone.blend_type='MULTIPLY';tone.inputs[0].default_value=1
            l.new(value,tone.inputs[1]);tone.inputs[2].default_value=rgb(region['shell_tints'][look['name']])
            enamel=n.new('ShaderNodeMixRGB');enamel.inputs[0].default_value=.83
            l.new(base,enamel.inputs[1]);l.new(tone.outputs[0],enamel.inputs[2]);shell_output=enamel.outputs[0]
        out=n.new('ShaderNodeMixRGB');shell_weight=tex(Path(region['mask']))
        if parts:shell_weight=mathnode('MULTIPLY',shell_weight,mathnode('SUBTRACT',1,mathnode('MAXIMUM',parts.outputs['Red'],mathnode('MAXIMUM',parts.outputs['Green'],parts.outputs['Blue']))))
        l.new(shell_weight,out.inputs[0]);l.new(color,out.inputs[1]);l.new(shell_output,out.inputs[2]);color=out.outputs[0]
    l.new(color,bs.inputs['Base Color']);bs.inputs['Roughness'].default_value=.25
    for role,target in [('roughness','Roughness'),('metallic','Metallic')]:
        if binding.get(role):
            path=safe_file(request['source'],binding[role]);output=tex(path)
            output.node.image.colorspace_settings.name='Non-Color';l.new(output,bs.inputs[target])
    if jelly:
        bs.inputs['Transmission Weight'].default_value=.35;bs.inputs['Subsurface Weight'].default_value=.12
        l.new(color,bs.inputs['Emission Color']);bs.inputs['Emission Strength'].default_value=.15
    if parts and binding.get('emission'):
        emission=n.new('ShaderNodeMixRGB');emission.blend_type='MULTIPLY';emission.inputs[0].default_value=1
        l.new(tex(safe_file(request['source'],binding['emission'])),emission.inputs[1]);l.new(parts.outputs['Blue'],emission.inputs[2])
        l.new(emission.outputs[0],bs.inputs['Emission Color']);bs.inputs['Emission Strength'].default_value=1
    return m


def main(folder):
    request=json.loads((folder/'request.json').read_text());output=folder/'images';output.mkdir()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=request['fbx'],use_image_search=False,use_anim=False)
    objects=[o for o in bpy.context.scene.objects if o.type=='MESH']
    if request.get('mesh_name'):
        selected=[obj for obj in objects if request['mesh_name'] in (obj.name,obj.data.name)]
        if len(selected)!=1:raise ValueError('비교할 메시를 식별할 수 없습니다.')
        for other in objects:
            if other!=selected[0]:other.hide_render=True
        objects=selected
    if len(objects)!=1:raise ValueError('비교 렌더에는 선택된 메시1개가 필요합니다.')
    obj=objects[0]
    if obj.data.uv_layers:obj.data.uv_layers[0].active_render=True
    if len(obj.data.materials)!=len(request['bindings']):raise ValueError('렌더 슬롯 불일치')
    cam,center,span=setup_render([obj],640)
    cam.location=center+Vector((1,-2,1.2)).normalized()*span*3
    cam.rotation_euler=(center-cam.location).to_track_quat('-Z','Y').to_euler()
    # Frame the visible silhouette along the camera axes, including the imported pose.
    bpy.context.view_layer.update()
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    rotation=cam.rotation_euler.to_quaternion()
    right,up=rotation@Vector((1,0,0)),rotation@Vector((0,1,0))
    points=[evaluated.matrix_world@v.co-center for v in evaluated.data.vertices]
    xs=[v.dot(right) for v in points];ys=[v.dot(up) for v in points]
    cam.location+=right*((min(xs)+max(xs))/2)+up*((min(ys)+max(ys))/2)
    cam.data.ortho_scale=1.16*max(max(xs)-min(xs),max(ys)-min(ys))
    for lamp in bpy.context.scene.objects:
        if lamp.type=='LIGHT' and lamp.name.startswith('PreviewLight'):
            lamp.data.energy*=3.5
    bpy.context.scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=1.5
    from abyss_art import RECIPES, write_tile
    import tempfile
    tiles=tempfile.TemporaryDirectory(prefix='creature_art_')
    request['art_tiles']={}
    for look in request['looks']:
        name=look['name']
        if name in RECIPES and request.get('part_files'):
            pair=[Path(tiles.name)/(name+suffix+'.png') for suffix in ('_body','_fin')]
            for idx,path in enumerate(pair):write_tile(path,name,fin=bool(idx))
            request['art_tiles'][name]=pair
        for mode in request.get('modes',('opaque','jelly')):
            for i,binding in enumerate(request['bindings']):obj.data.materials[i]=material(binding,look,request,mode=='jelly')
            bpy.context.scene.render.filepath=str(output/(look['name']+'_'+mode+'.png'));bpy.ops.render.render(write_still=True)
if __name__=='__main__':main(Path(sys.argv[sys.argv.index('--')+1]).resolve())
