"""편집용 삼각형 좌표와 UV만 내보낸다."""
import array
import json
import re
from pathlib import Path
import sys
import numpy as np
import bpy

folder=Path(sys.argv[-1])
settings=json.loads((folder/'request.json').read_text())
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=settings['fbx'],use_anim=False,use_image_search=False)
matches=[o for o in bpy.context.scene.objects if o.type=='MESH' and settings['mesh'] in (o.name,o.data.name)]
if len(matches)!=1:raise ValueError('선택한 메시를 식별할 수 없습니다.')
obj=matches[0]
mesh=obj.data
mesh.calc_loop_triangles()
if not mesh.uv_layers:raise ValueError('선택한 메시에 UV가 없습니다.')
uv=mesh.uv_layers[0].data
points=[obj.matrix_world@v.co for v in mesh.vertices]
lo=[min(v[i] for v in points) for i in range(3)]
hi=[max(v[i] for v in points) for i in range(3)]
span=max(b-a for a,b in zip(lo,hi))
parts=[array.array('f') for _ in mesh.materials]
# The original skin or a previously reviewed fin rig can suggest appendage faces.
# A shared UV remains shared; the editor presents these as editable suggestions.
hint=settings.get('fin_hint')
fin_groups={group.index for group in obj.vertex_groups
            if re.search(r'fin|flipper|tentacle|wing|pinna',group.name,re.I)}
def is_appendage(index):
    if any(g.group in fin_groups and g.weight>.45 for g in mesh.vertices[index].groups):
        return True
    if not hint:return False
    lateral=hint['lateral_axis']
    vertical=hint['up_axis']
    v=points[index]
    def unit(axis):
        return (v[axis]-lo[axis])/max(hi[axis]-lo[axis],1e-8)
    height=unit(vertical) if hint['up_sign']>0 else 1-unit(vertical)
    return abs(2*unit(lateral)-1)>hint['lateral_start'] and height<hint['shell_start']
appendage=[is_appendage(index) for index in range(len(points))]
# For an unlabelled single surface, suggest the outer lobes or the narrower
# end of the long axis. Only the human-reviewed UV map is used in materials.
if len(parts)==1 and not hint and not any(appendage) and len(points)>=6:
    xyz=np.asarray([tuple(v) for v in points],dtype=float)
    centered=xyz-np.mean(xyz,axis=0)
    _,axes=np.linalg.eigh(centered.T@centered)
    along,across,depth=(centered@axes[:,::-1]).T
    family=settings.get('family','')
    if family in {'wing','lobes','legs','octopus'}:
        # Paired appendages project sideways. Four-legged forms also have distal tips.
        radius=np.abs(across-np.median(across))
        if family=='legs':radius=np.hypot(radius,depth-np.median(depth))
        candidates=radius>=np.quantile(radius,.83)
    else:
        # Compare the cross-section near either end to propose a tail region.
        low,high=np.quantile(along,[.19,.81])
        left,right=along<low,along>high
        def cross_section(group):
            return np.ptp(across[group])*np.ptp(depth[group]) if group.any() else float('inf')
        candidates=left if cross_section(left)<cross_section(right) else right
    appendage=candidates.tolist()
    (folder/'estimated').touch()
fin_faces=[array.array('f') for _ in mesh.materials]
for tri in mesh.loop_triangles:
    if sum(appendage[v] for v in tri.vertices)>=2:
        for loop in tri.loops:
            fin_faces[tri.material_index].extend(uv[loop].uv)
    for loop in tri.loops:
        p=points[mesh.loops[loop].vertex_index]
        parts[tri.material_index].extend((2*p[i]-lo[i]-hi[i])/span for i in range(3))
        parts[tri.material_index].extend(uv[loop].uv)
for i,values in enumerate(parts):
    (folder/f'{i}.bin').write_bytes(values.tobytes())
    (folder/f'{i}.fin').write_bytes(fin_faces[i].tobytes())
