"""승인한 줄기/잔가지형 내부 조직의 조절 가능한 후보. 숨은 장기 복원이 아니다."""

import math
import random

import bpy
from mathutils import Vector

from geometry import bounds, world_tree


def make_interior(shells, options):
    low,high=bounds(shells)
    extent=high-low
    center=(high+low)*0.5
    if options['axis']=='AUTO':
        depth=min(range(3),key=lambda i:extent[i])
        rest=[i for i in range(3) if i!=depth]
        height=2 if 2 in rest else 1
        width=next(i for i in rest if i!=height)
    else:
        width,height={'XY':(0,1),'XZ':(0,2),'YZ':(1,2)}[options['axis']]
        depth=next(i for i in range(3) if i not in (width,height))
    if min(extent)<=0:
        return [],{'status':'not_created','reason':'입체 범위를 확인할 수 없음'}
    tree,_=world_tree(shells)
    diagonal=extent.length
    epsilon=diagonal*1e-6
    direction=Vector([1.0 if i==depth else 0.0 for i in range(3)])
    clearance=[]

    def place(x,y):
        point=center.copy()
        point[width]+=x*extent[width]*options['interior_width']
        point[height]+=y*extent[height]*options['interior_height']
        point[depth]=low[depth]-diagonal
        hits=[]
        travel=diagonal*3
        for _ in range(64):
            hit,normal,index,distance=tree.ray_cast(point,direction,travel)
            if hit is None:
                break
            hits.append(hit[depth])
            point=hit+direction*epsilon
        if len(hits)<2:
            return None
        pairs=[(hits[i],hits[i+1]) for i in range(0,len(hits)-1,2) if hits[i+1]-hits[i]>epsilon*8]
        if not pairs:
            return None
        a,b=min(pairs,key=lambda p:abs((p[0]+p[1])*0.5-center[depth]))
        point[depth]=a+(b-a)*options['interior_depth']
        gap=min(point[depth]-a,b-point[depth])
        clearance.append(gap)
        return point,gap

    anchor_method='원본 전체 범위 중심'
    original_center=place(0,0)
    # 중앙이 촉수 사이의 빈 곳/매우 얇은 곳이면 두 표면 간격이 있는 영역을 찾는다.
    cells={}
    for gx in range(17):
        for gy in range(17):
            x=(gx/16-0.5)/options['interior_width']
            y=(gy/16-0.5)/options['interior_height']
            found=place(x,y)
            if found:
                cells[(gx,gy)]=found
    if cells and (original_center is None or original_center[1]<max(v[1] for v in cells.values())*0.25):
        seed=max(cells,key=lambda key:cells[key][1])
        minimum_gap=cells[seed][1]*0.2
        region={seed}
        stack=[seed]
        while stack:
            gx,gy=stack.pop()
            for neighbor in ((gx-1,gy),(gx+1,gy),(gx,gy-1),(gx,gy+1)):
                if neighbor in cells and neighbor not in region and cells[neighbor][1]>=minimum_gap:
                    region.add(neighbor)
                    stack.append(neighbor)
        points=[cells[key][0] for key in region]
        for axis in (width,height):
            a=min(p[axis] for p in points)
            b=max(p[axis] for p in points)
            center[axis]=(a+b)*0.5
            extent[axis]=max(b-a,extent[axis]/16)
        anchor_method='17×17 ray 격자에서 두 표면 간격이 있는 연결 영역. 장기/외피의 의미 분류는 아님'
    rng=random.Random(options['branch_seed'])
    paths=[]
    trunk=[(0.035*math.sin(i*0.28),-0.48+i/32*0.92,1.0-0.65*i/32) for i in range(33)]
    paths.append(trunk)
    for i in range(options['branch_count']):
        y=-0.35+0.70*(i+0.5)/options['branch_count']+rng.uniform(-0.025,0.025)
        sign=-1 if i%2==0 else 1
        reach=rng.uniform(0.27,0.48)*sign
        rise=rng.uniform(0.08,0.23)
        branch=[]
        for j in range(13):
            t=j/12
            branch.append((0.02*math.sin(y*8)+reach*t,y+rise*t+0.04*math.sin(math.pi*t),
                           (0.52-0.40*t)*rng.uniform(0.97,1.03)))
        paths.append(branch)
        if i%2==0:
            x0,y0,_=branch[7]
            paths.append([(x0+sign*0.13*j/8,y0+0.12*j/8,0.20-0.15*j/8) for j in range(9)])
    curve=bpy.data.curves.new('Editable_Branching_Tissue_Candidate','CURVE')
    curve.dimensions='3D'
    curve.resolution_u=1
    curve.bevel_depth=diagonal*0.005
    curve.bevel_resolution=2
    curve.use_fill_caps=True
    skipped=0
    placed=0
    for path in paths:
        resolved=[place(x,y) for x,y,radius in path]
        if any(p is None for p in resolved):
            skipped+=1
            continue
        spline=curve.splines.new('POLY')
        spline.points.add(len(path)-1)
        for at,((x,y,radius),(position,gap)) in enumerate(zip(path,resolved)):
            spline.points[at].co=(*position,1)
            spline.points[at].radius=min(radius,max(0.01,gap/(curve.bevel_depth*3)))
        placed+=1
    if placed==0:
        bpy.data.curves.remove(curve)
        return [],{'status':'not_created','reason':'원본 외피에서 안전한 양쪽 표면 구간을 찾지 못함',
                   'paths_skipped':skipped,'decision':'사람 확인 필요; 외피 단순 축소로 대체하지 않음'}
    editable=bpy.data.objects.new('Interior_Curve_Editable_Candidate',curve)
    bpy.context.scene.collection.objects.link(editable)
    editable.hide_render=True
    editable.hide_set(True)
    mesh_object=editable.copy()
    mesh_object.data=editable.data.copy()
    mesh_object.name='Interior_Tissue_Candidate'
    bpy.context.scene.collection.objects.link(mesh_object)
    mesh_object.hide_set(False)
    mesh_object.hide_render=False
    bpy.ops.object.select_all(action='DESELECT')
    mesh_object.select_set(True)
    bpy.context.view_layer.objects.active=mesh_object
    bpy.ops.object.convert(target='MESH')
    mesh_object=bpy.context.object
    material=bpy.data.materials.new('M_Interior_Tissue_Candidate')
    material.use_nodes=True
    shader=next(n for n in material.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    color=options['tissue_color'].lstrip('#')
    srgb=[int(color[i:i+2],16)/255 for i in (0,2,4)]
    linear=[v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in srgb]
    shader.inputs['Base Color'].default_value=(*linear,1)
    shader.inputs['Roughness'].default_value=0.5
    mesh_object.data.materials.clear()
    mesh_object.data.materials.append(material)
    for polygon in mesh_object.data.polygons:
        polygon.use_smooth=True
    # 면의 중심선만이 아니라 실제 변환된 표면 정점의 ray 구간 포함도 관측한다.
    outside=0
    for vertex in mesh_object.data.vertices:
        p=mesh_object.matrix_world@vertex.co
        q=center.copy()
        q[width]=p[width]
        q[height]=p[height]
        q[depth]=low[depth]-diagonal
        hits=[]
        for _ in range(64):
            h,_,_,_=tree.ray_cast(q,direction,diagonal*3)
            if h is None:
                break
            hits.append(h[depth])
            q=h+direction*epsilon
        if not any(a+epsilon<p[depth]<b-epsilon for a,b in zip(hits[::2],hits[1::2])):
            outside+=1
    return [mesh_object],{'status':'candidate_created','template':'candidate_001 중앙 줄기·잔가지 참고 프리셋',
            'image_analysis':'새 자동 이미지 분석이나 숨은 기관 복원 아님',
            'axes':{'width':'XYZ'[width],'height':'XYZ'[height],'depth':'XYZ'[depth]},
            'anchor_method':anchor_method,
            'paths_created':placed,'paths_skipped':skipped,'minimum_centerline_clearance':min(clearance),
            'surface_vertices_outside_observed_ray_intervals':outside,
            'containment_decision':'사람 확인 필요. 열린 막/다중 겹침에서 ray 구간은 절대 안팎 증명이 아님',
            'editable_curve':editable.name,'emission':0,
            'parameters':{k:options[k] for k in ('interior_width','interior_height','interior_depth','branch_count','branch_seed','tissue_color','axis')},
            'color':'컨셉의 따뜻한 조직색을 참고한 조절용 후보값. 원본 색 텍스처를 추출한 것 아님'}
