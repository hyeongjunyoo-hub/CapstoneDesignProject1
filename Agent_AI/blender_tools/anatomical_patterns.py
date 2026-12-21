"""Build region-specific look atlases on the reviewed skeletal FBX inside Blender."""
import array
import base64
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import zlib

import bpy
import numpy as np
from io_scene_fbx import parse_fbx, encode_bin

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
from abyss_art import ROWS, RECIPES, chunk, write_tile
from confirmed_assets import digest, inventory, save
from anatomical_delivery import design_inputs

NAMES = {
 1: ['몸통','발광 유인구','입 안','이빨','눈','지느러미','배쪽 부착체'],
 2: ['머리·외투막','귀지느러미','팔 사이 물갈퀴','팔·끝','눈'],
 3: ['중앙 몸통','앞쪽 머리','뒤쪽 부채막','긴 실 모양 돌기','짧은 측면 돌기'],
 4: ['우산 윗면','우산 테두리','우산 안쪽','촉수 뿌리','촉수 끝'],
 5: ['가슴·등','머리','다리 뿌리','다리 끝의 노','뒤쪽 지느러미'],
 6: ['둥근 외피','외피 아래쪽','외피 가장자리','한 쌍의 돌기','돌기 끝'],
 7: ['등껍질 판','앞몸','옆 막지느러미','배면','뒤쪽 꼬리'],
 8: ['몸통·중앙 능선','양쪽 날개 윗면','양쪽 날개 아랫면','날개 앞 가장자리','날개 뒤 가장자리'],
}

def geometry(mesh):
    mesh.calc_loop_triangles()
    loops=np.array([l.vertex_index for l in mesh.loops])
    starts=np.array([p.loop_start for p in mesh.polygons])
    uv=np.array([tuple(p.uv) for p in mesh.uv_layers[0].data])
    return loops, starts, uv

def image_rgb(path):
    image=bpy.data.images.load(str(path),check_existing=False)
    image.colorspace_settings.name='Non-Color'
    if max(image.size)>1400:
        w,h=image.size[:]; image.scale(round(w*1400/max(w,h)),round(h*1400/max(w,h)))
    w,h=image.size[:]
    values=np.empty(w*h*4,np.float32)
    image.pixels.foreach_get(values)
    bpy.data.images.remove(image)
    return values.reshape(h,w,4)[::-1,:,:3].copy()

def sample(image, uv):
    h,w=image.shape[:2]
    return image[(np.floor((1-uv[...,1])*h).astype(int))%h,(np.floor(uv[...,0]*w).astype(int))%w]

def classify(n,center,slots,old,vertices):
    x,y,z=center.T
    span=np.abs(y-.5)*2
    ids=np.ones(len(x),np.int32)
    if n==1:
        for slot,part in [(1,3),(2,4),(3,5),(4,6),(5,6),(6,7)]:
            ids[slots==slot]=part
        ids[(slots==0)&(z>.82)&(x>.60)]=2
    elif n==2:
        ids[(slots==0)&(z<.36)&(np.hypot(x-.5,y-.5)>.22)]=4
        ids[slots==2]=3; ids[(slots==2)&(z>.54)]=2; ids[slots==1]=5
    elif n==3:
        islands=vertices
        ids[x>.77]=2;ids[x<.35]=3
        for island in np.unique(islands):
            group=islands==island
            if group.sum()<len(ids)//4:
                ids[group]=4 if np.ptp(x[group])>.30 else 5
    elif n==4:
        radial=np.hypot((y-.50)*2,(z-.51)*2)
        ids[(slots==0)&(radial>.84)]=2;ids[slots==1]=3
        ids[slots==2]=4;ids[(slots==2)&(x<.39)]=5
    elif n==5:
        ids[(x>.76)&(z>.37)]=2
        ids[(span>.19)&(z<.62)]=3
        ids[(span>.43)&(z<.48)]=4
        ids[(x<.32)&(z>.42)]=5
    elif n==6:
        ids[z<.43]=2;ids[(z>=.36)&(z<.55)]=3
        ids[x<.41]=4;ids[x<.20]=5
    elif n==7:
        ids[:]=2;ids[z<.43]=4;ids[span>.30]=3;ids[(x<.46)&(span<.32)]=5
        ids[old]=1
    elif n==8:
        # The original FBX faces and reviewed zero-based mesh loops must be identical.
        src,source_ids=vertices
        ids=source_ids.copy()
    counts=np.bincount(ids,minlength=len(NAMES[n])+1)
    if np.any(counts[1:]==0):raise ValueError(f'{n} empty region {counts}')
    return ids

def encode_fbx(source,target,loops,coords):
    root,version=parse_fbx.parse(str(source))
    def one(e,key):return next(c for c in e.elems if c.id==key)
    g,=[e for e in one(root,b'Objects').elems if e.id==b'Geometry' and e.props[-1]==b'Mesh']
    poly=np.array(one(g,b'PolygonVertexIndex').props[0]);poly[poly<0]^=-1
    assert np.array_equal(poly,loops)
    sets=[e for e in g.elems if e.id==b'LayerElementUV'];idx=len(sets)
    assert sorted(e.props[0] for e in sets)==list(range(idx))
    def elem(parent,key,*props):
        node=encode_bin.FBXElem(key);parent.elems.append(node)
        for method,value in props:getattr(node,'add_'+method)(value)
        return node
    methods=dict(zip('BCZYILFDRSifdlbc',['bool','char','int8','int16','int32','int64','float32','float64','bytes','string','int32_array','float32_array','float64_array','int64_array','bool_array','byte_array']))
    def copy(node):
        result=encode_bin.FBXElem(node.id)
        for kind,value in zip(node.props_type,node.props):
            getattr(result,'add_'+methods[chr(kind)])(value)
        result.elems=[copy(c) for c in node.elems]
        if node is g:
            uv=elem(result,b'LayerElementUV',('int32',idx))
            elem(uv,b'Version',('int32',101));elem(uv,b'Name',('string',b'AnatomicalPattern'))
            elem(uv,b'MappingInformationType',('string',b'ByPolygonVertex'))
            elem(uv,b'ReferenceInformationType',('string',b'IndexToDirect'))
            values,indices=np.unique(coords.astype(np.float32),axis=0,return_inverse=True)
            elem(uv,b'UV',('float64_array',array.array('d',values.astype('d').ravel())))
            elem(uv,b'UVIndex',('int32_array',array.array('i',indices.astype('i').ravel())))
            layer=elem(result,b'Layer',('int32',idx));elem(layer,b'Version',('int32',100))
            link=elem(layer,b'LayerElement');elem(link,b'Type',('string',b'LayerElementUV'))
            elem(link,b'TypedIndex',('int32',idx))
        return result
    encode_bin.write(str(target),copy(root),version)
    # Read back every original animation, weight, pose, polygon and UV property.
    new,_=parse_fbx.parse(str(target))
    new_g,=[e for e in one(new,b'Objects').elems if e.id==b'Geometry' and e.props[-1]==b'Mesh']
    new_g.elems[:]=[e for e in new_g.elems if not(e.id in (b'Layer',b'LayerElementUV') and e.props==[idx])]
    assert one(new,b'Objects')==one(root,b'Objects') and one(new,b'Connections')==one(root,b'Connections')
    return idx

def png(path,img):
    h,w,ch=img.shape
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6 if ch==4 else 2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(b'\0'+row.tobytes() for row in img),6))+chunk(b'IEND',b''))

def facial_protection(n, points, loops, triangles, slots, face, coords, size=384):
    """Bake a separate coverage field into the pigment atlas without moving the original UVs."""
    from mathutils.kdtree import KDTree
    q=(points-points.min(0))/np.ptp(points,axis=0)
    x,y,z=q.T
    def ramp(value,start,end):
        t=np.clip((value-start)/(end-start),0,1)
        return t*t*(3-2*t)
    def near_slots(indices, radius):
        anchors=np.unique(loops[triangles[np.isin(slots[face],indices)]])
        tree=KDTree(len(anchors))
        for i in anchors:tree.insert(points[i],int(i))
        tree.balance()
        distance=np.array([tree.find(p)[2] for p in points])/np.ptp(points,axis=0).max()
        return 1-ramp(distance,radius*.45,radius)
    if n==1:
        strength=near_slots([1,2,3],.052)
    elif n==2:
        strength=near_slots([1],.060)
    elif n==3:
        strength=ramp(x,.815,.90)
    elif n==5:
        strength=ramp(x,.835,.915)*(1-ramp(abs(y-.5),.12,.20))
    elif n==6:
        # The sculpt has a continuous anterior shell rim, without separate facial slots.
        strength=ramp(x,.88,.967)
    elif n==7:
        strength=ramp(x,.74,.84)*(1-ramp(abs(y-.50),.18,.32))
    elif n==8:
        strength=ramp(x,.79,.94)*(1-ramp(abs(y-.50),.105,.235))
    else:
        return None
    h,w=2*size,4*size
    mask=np.zeros((h,w),np.float32)
    pix=coords*np.array([w,-h])+[-.5,h-.5]
    for corners in triangles:
        weights=strength[loops[corners]]
        if weights.max()<=.001:continue
        p=pix[corners];a,b=p[1:]-p[0];det=a[0]*b[1]-a[1]*b[0]
        if abs(det)<1.e-9:continue
        left,top=np.maximum(np.floor(p.min(0)).astype(int),0)
        right,bottom=np.minimum(np.ceil(p.max(0)).astype(int),[w-1,h-1])
        yy,xx=np.ogrid[top:bottom+1,left:right+1]
        dx=xx-p[0,0];dy=yy-p[0,1]
        s=(dx*b[1]-dy*b[0])/det;t=(a[0]*dy-a[1]*dx)/det
        coverage=weights[0]*(1-s-t)+weights[1]*s+weights[2]*t
        covered=(s>=0)&(t>=0)&(s+t<=1)
        tile=mask[top:bottom+1,left:right+1]
        np.maximum(tile,np.where(covered,coverage,0),out=tile)
    # Pad only within each tile for filtering at UV borders and very thin triangles.
    for i in range(len(NAMES[n])):
        row,col=divmod(i,4)
        tile=mask[row*size:(row+1)*size,col*size:(col+1)*size]
        if (n==1 and i in (1,2,3,4)) or (n==2 and i==4):
            tile[:]=1
            continue
        for _ in range(3):
            padded=np.pad(tile,1,mode='edge')
            tile[:]=np.maximum.reduce([padded[j:j+size,k:k+size] for j,k in ((0,1),(2,1),(1,0),(1,2),(1,1))])
    return mask


def make_atlas(n,look,variant,out,protection=None):
    row=ROWS[RECIPES[look['name']]]
    colors=np.array([list(bytes.fromhex(c)) for c in row[2:]])/255
    # Sample the species' original motif library in anatomical coordinates.
    size=384
    with tempfile.TemporaryDirectory() as tmp:
        tiles=[]
        for fin in (False,True):
            path=Path(tmp)/'tile.png';write_tile(path,look['name'],fin=fin,size=256)
            tiles.append(image_rgb(path))
    y,x=(np.indices((size,size))+.5)/size
    atlas=np.zeros((size*2,size*4,4),np.uint8)
    for i in range(len(NAMES[n])):
        # Each domain has its own direction, frequency, pigment and coverage.
        phase=(variant*.21+i*.13)
        angle=(.17,.72,-.65,1.2)[variant]+i*.49
        u=(x-.5)*np.cos(angle)+(y-.5)*np.sin(angle)
        v=(y-.5)*np.cos(angle)-(x-.5)*np.sin(angle)
        warp=np.sin(2*np.pi*(v+phase))*(.07+.025*(i%3))
        freq=(.8,1.1,.95,1.35)[variant]*(1+.12*(i%3))
        s=(u+warp)*freq+phase;t=v*(.80+.19*(i%4))+.11*np.cos(2*np.pi*u)
        ink=sample(tiles[int(i%3!=0)],np.stack([s,t],axis=-1))
        zone=np.clip(.55+.44*np.cos(2*np.pi*(.38*u+.52*v+phase)),0,1)
        weight=.45+.48*zone
        if i in (3,4) and n==8:
            stripe=.5+.5*np.cos(2*np.pi*((4+variant)*x+.3*np.sin(6*y)))
            ink=colors[2]*(1-stripe[...,None])+colors[3]*stripe[...,None]
        if n==8 and i in (1,2):
            # Mirror about the spine. Place focal markings along the wing span.
            eye=np.hypot((x-.47)*2.8,(y-.59)*3.8)
            if variant==0:
                spine=y-.42-.34*x
                quills=np.exp(-18*abs(np.sin(24*x+11*abs(spine))))
                ink=.48*ink+.52*(colors[1]+(colors[2]-colors[1])*np.clip(1-abs(spine)*4,0,1)[...,None])
                ink=ink*(1-.68*quills[...,None])+colors[3]*.68*quills[...,None]
            elif variant==1:
                ring=np.exp(-((eye-.42)/.068)**2)+.75*np.exp(-((eye-.24)/.055)**2)
                inside=np.clip((.42-eye)*10,0,1)[...,None]
                ink=ink*(1-inside)+colors[0]*inside
                ink=ink*(1-ring.clip(0,1)[...,None])+colors[3]*ring.clip(0,1)[...,None]
            elif variant==2:
                knot=np.abs(np.sin(16*(x+y)) * np.sin(17*(x-y+.11*np.cos(7*x))))
                line=np.exp(-9*knot)[...,None]
                ink=.37*ink+.63*colors[0]
                ink=ink*(1-line)+colors[2]*line
            else:
                pleats=.5+.5*np.cos(40*(y-.29*x)+2.3*np.sin(7*x))
                ink=.38*ink+.62*(colors[0]+(colors[2]-colors[0])*pleats[...,None])
            if i==2:ink=.63*ink+.37*colors[0]
        if n==7 and i==0:
            tint=(.30+.35*zone)[...,None];ink=(1-tint)*colors[1]+tint*colors[2]
            weight=.48+.09*zone
        if (n==1 and i in (1,3,4)) or (n==2 and i==4):weight*=0
        rgb=ink.clip(0,1)
        block=np.dstack([rgb,weight.clip(0,1)])
        r,c=divmod(i,4)
        atlas[r*size:(r+1)*size,c*size:(c+1)*size]=np.rint(255*block).astype('B')
    if protection is not None:
        atlas[:,:,3] = np.rint(atlas[:,:,3]*(1-protection)).astype(np.uint8)
    png(out,atlas)
    return atlas

def look_uv(q,parts,n):
    # A symmetric rest-space coordinate field, independent of UV seams and skin deformation.
    x,y,z=q.T; span=np.abs(y-.5)*2
    u=.78*x+.22*span;v=.69*z+.31*span
    if n in (2,4):
        if n==2: u=.5+.48*(x-.5)*2;v=.52*span+.48*z
        else:u=.5+.95*(y-.5);v=.65*z+.35*x
    if n in (7,8):
        u=span;v=x
        body=parts==1;u=np.where(body,.70*x+.3*z,u);v=np.where(body,.7*z+.3*span,v)
    if n==5:u=.75*x+.25*z;v=.69*span+.31*z
    if n==6:u=.82*x+.18*span;v=.65*z+.35*span
    i=parts-1
    return np.column_stack([((i%4)+.018+.964*u.clip(0,1))/4,
                            1-((i//4)+.018+.964*v.clip(0,1))/2])

def render_map(points,loops,tri,axis):
    axis=np.asarray(axis,dtype=float);axis/=np.linalg.norm(axis)
    right=np.cross([0,0,1],axis) if abs(axis[2])<.999 else np.array([0.,1.,0.]);right/=np.linalg.norm(right)
    up=np.cross(axis,right)
    w,h=620,400
    xy=points@np.column_stack([right,-up]);xy=(xy-(xy.min(0)+xy.max(0))/2)*min((w-34)/np.ptp(xy[:,0]),(h-26)/np.ptp(xy[:,1]))+[w/2,h/2]
    depth=points@axis
    front=np.full((h,w),-np.inf);which=np.full((h,w),-1);bc=np.zeros((h,w,3))
    verts=loops[tri]
    for j,vi in enumerate(verts):
        q=xy[vi];lo=np.maximum(0,np.floor(q.min(0)).astype(int));hi=np.minimum([w-1,h-1],np.ceil(q.max(0)).astype(int))
        A,B=q[1:]-q[0];det=A[0]*B[1]-A[1]*B[0]
        if abs(det)<1e-8:continue
        yy,xx=np.ogrid[lo[1]:hi[1]+1,lo[0]:hi[0]+1]
        dx=xx+.5-q[0,0];dy=yy+.5-q[0,1]
        b=(dx*B[1]-dy*B[0])/det;c=(A[0]*dy-A[1]*dx)/det;a=1-b-c
        zz=a*depth[vi[0]]+b*depth[vi[1]]+c*depth[vi[2]]
        tile=np.s_[lo[1]:hi[1]+1,lo[0]:hi[0]+1]
        good=(a>=0)&(b>=0)&(c>=0)&(zz>front[tile])
        if good.any():
            front[tile][good]=zz[good];which[tile][good]=j
            bc[tile][good]=np.column_stack([a[good],b[good],c[good]])
    active=which>=0;idx=which[active]
    normal=np.cross(points[verts[:,1]]-points[verts[:,0]],points[verts[:,2]]-points[verts[:,0]])
    normal/=np.maximum(np.linalg.norm(normal,axis=1),1e-10)[:,None]
    light=axis+np.array([-.25,-.30,.68]);light/=np.linalg.norm(light)
    shade=.56+.44*abs(normal[idx]@light)
    return active,tri[idx],idx,bc[active],shade[:,None]

def generate(folder, output=None):
    reg=json.loads((folder/'등록.json').read_text());n=int(folder.name[:2])
    job=folder/'리깅_유영'/reg['selected_motion_job'];fbx=job/'result/rigged.fbx'
    inputs=design_inputs(reg,job)
    output=output or folder/'부위/형태별_머테리얼'
    output.mkdir(exist_ok=True);(output/'Model').mkdir(exist_ok=True);(output/'Patterns').mkdir(exist_ok=True)
    approved=None
    if n==8:
        bpy.ops.wm.open_mainfile(filepath=str(next(folder.glob('부위/*5영역*/*.blend'))))
        shape,=[o for o in bpy.context.scene.objects if o.type=='MESH']
        approved=(geometry(shape.data),np.array([a.value for a in shape.data.attributes['WingRegionID'].data]))
        original_points=np.array([tuple(shape.matrix_world@v.co) for v in shape.data.vertices])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(fbx),use_image_search=False,use_anim=False)
    obj,=[o for o in bpy.context.scene.objects if o.type=='MESH']
    m=obj.data;loops,starts,uv=geometry(m)
    tri=np.array([t.loops[:] for t in m.loop_triangles]);face=np.array([t.polygon_index for t in m.loop_triangles])
    slots=np.array([p.material_index for p in m.polygons])
    verts=np.array([tuple(obj.matrix_world@v.co) for v in m.vertices])
    q=(verts-verts.min(0))/np.ptp(verts,axis=0)
    if n==8:
        assert all(np.array_equal(a,b) for a,b in zip(approved[0],(loops,starts,uv)))
        # Reference plane is the original anatomical X=0 rather than bounding-box midpoint.
        q[:,1]=.5+original_points[:,0]/(2*max(abs(original_points[:,0])))
    counts=np.diff(np.r_[starts,len(loops)])
    centers=np.add.reduceat(q[loops],starts)/counts[:,None]
    shell=None
    if n==7:
        shell_img=image_rgb(folder/reg['surface_regions']['mask'])
        shell=sample(shell_img,np.add.reduceat(uv,starts)/counts[:,None])[:,0]>.5
    if n==3:
        # Group actual disconnected fins/feelers across duplicated texture seam vertices.
        _,weld=np.unique(np.round(q,5),axis=0,return_inverse=True)
        parents=list(range(len(np.unique(weld))))
        def component(k):
            while parents[k]!=k:
                parents[k]=parents[parents[k]]
                k=parents[k]
            return k
        for a,b,c in weld[loops[tri]]:
            key=component(a)
            parents[component(b)]=key
            parents[component(c)]=key
        approved=np.array([component(i) for i in weld[loops[starts]]])
    ids=classify(n,centers,slots,shell,approved)
    coords=look_uv(q[loops],np.repeat(ids,counts),n)
    model=output/'Model/rigged.fbx'
    channel=encode_fbx(fbx,model,loops,coords)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(model),use_anim=True,use_image_search=False)
    imported,=[o for o in bpy.context.scene.objects if o.type=='MESH']
    assert len(imported.data.uv_layers)==channel+1 and len(bpy.data.actions)>0
    assert [s.name for s in imported.material_slots]==[b['slot'] for b in reg['bindings']]
    actual=np.array([tuple(l.uv) for l in imported.data.uv_layers[channel].data])
    assert np.allclose(coords,actual,atol=2e-6)
    images=[image_rgb(folder/'원본'/b['base']) if b.get('base') else None for b in reg['bindings']]
    axes=([0,0,1],[0,0,-1]) if n==8 else ([.65,-1.6,.52],[.4,-.6,1.8])
    if n==4:axes=([1.25,-1.45,.6],[-1.65,-.60,.3])
    mapping=[]
    for view,axis in enumerate(axes):
        active,tl,idx,bary,shade=render_map(verts,loops,tri,axis)
        U=(uv[tl]*bary[:,:,None]).sum(1); P=(coords[tl]*bary[:,:,None]).sum(1)
        s=slots[face[idx]]
        base=np.full((len(s),3),.5)
        for slot,img in enumerate(images):
            if img is not None:base[s==slot]=sample(img,U[s==slot])
        bg=np.empty((*active.shape,3),np.uint8);bg[:]=[27,37,49]
        palette=np.array([[253,158,83],[66,204,180],[174,130,250],[249,215,84],[244,103,125],[88,162,245],[240,154,214]])
        mask=bg.copy();mask[active]=(palette[ids[face[idx]]-1]*shade).astype('B')
        png(output/'무늬4종_비교'/f'regions_{view+1}.png',mask)
        mapping.append((active,P,shade,base,bg))
    protection=facial_protection(n,verts,loops,tri,slots,face,coords)
    textures={}
    for variant,look in enumerate(reg['looks']):
        name=look['name'];rel='Patterns/'+name+'.png';textures[name]=rel
        tex=make_atlas(n,look,variant,output/rel,protection)/255
        for suffix,(active,P,shade,base,bg) in zip(('opaque','alternate'),mapping):
            ink=sample(tex,P);alpha=ink[:,3:4]
            # Same base-detail blend used by the UE master, rendered with inspection lighting.
            linear=lambda a:np.where(a<=.04045,a/12.92,((a+.055)/1.055)**2.4)
            B=linear(base);T=linear(ink[:,:3])
            detail=.68+.32*np.sqrt(B.max(1,keepdims=True))
            rgb=(B*(1-alpha)+T*alpha*detail)*shade
            result=bg.copy();result[active]=(255*np.where(rgb<=.0031308,12.92*rgb,1.055*rgb**(1/2.4)-.055).clip(0,1)).astype('B')
            png(output/'무늬4종_비교'/(name+'_'+suffix+'.png'),result)
    files=inventory(output);files.pop('design.json',None)
    save(output/'design.json',dict(inputs=inputs,files=files,names=NAMES[n],face_counts=np.bincount(ids)[1:].tolist(),uv_channel=channel,textures=textures))
    print('REGIONS READY',n,np.bincount(ids)[1:],flush=True)

if __name__=='__main__':
    for number in sys.argv[sys.argv.index('--')+1:]:
        generate(next((TOOLS.parent/'확정생물').glob(f'{int(number):02d}_*')).resolve())
