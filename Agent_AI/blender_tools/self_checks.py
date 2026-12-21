"""합성 데이터에서만 실행하는 Blender 기하 처리 회귀 확인."""

import json
from pathlib import Path

import bpy
from geometry import clean_mesh, mesh_stats


def run(folder):
    folder=Path(folder).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mesh=bpy.data.meshes.new('Synthetic_Duplicate_Degenerate')
    mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0),(2,0,0),(3,0,0),(4,0,0),(9,9,9)],[],
                     [(0,1,2),(0,1,2),(3,4,5)])
    mesh.uv_layers.new(name='UV0')
    for face in mesh.polygons:
        for loop in face.loop_indices:
            vertex=mesh.vertices[mesh.loops[loop].vertex_index].co
            mesh.uv_layers[0].data[loop].uv=(vertex.x,vertex.y)
    mesh.normals_split_custom_set([(0,0,1)]*len(mesh.loops))
    obj=bpy.data.objects.new('Synthetic_Fixture',mesh)
    bpy.context.scene.collection.objects.link(obj)
    before=mesh_stats(obj)
    operation=clean_mesh(obj)
    after=mesh_stats(obj)
    assert operation['exact_zero_area_faces_removed']==1,operation
    assert operation['identical_attribute_duplicate_faces_removed']==1,operation
    assert operation['initial_isolated_vertices']==1,operation
    assert len(obj.data.polygons)==1,after
    assert len(obj.data.uv_layers)==1,after
    assert sorted(tuple(p.uv) for p in obj.data.uv_layers[0].data)==[(0.0,0.0),(0.0,1.0),(1.0,0.0)]
    assert all(tuple(n.vector)==(0.0,0.0,1.0) for n in obj.data.corner_normals)
    # 서로 다른 UV로 의도적으로 중첩한 동일 면은 자동 삭제하지 않는다.
    mesh2=bpy.data.meshes.new('Synthetic_Intentional_UV_Overlap')
    mesh2.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2),(0,1,2)])
    uv=mesh2.uv_layers.new(name='UV0')
    for i,point in enumerate(uv.data):
        point.uv=(i/10,0.2)
    obj2=bpy.data.objects.new('UV_Difference',mesh2)
    bpy.context.scene.collection.objects.link(obj2)
    keep=clean_mesh(obj2)
    assert keep['identical_attribute_duplicate_faces_removed']==0,keep
    assert len(mesh2.polygons)==2
    data={'status':'passed','checks':['정확한 중복/퇴화 면 정리','고립 정점 정리',
                                     '살아남은 UV 유지','코너 법선 유지','UV가 다른 중첩 면 보존'],
          'before':before,'after':after,'operation':operation}
    (folder/'self_check.json').write_text(json.dumps(data,ensure_ascii=False,indent=2))
    print('CAPSTONE_SELF_CHECK '+json.dumps(data,ensure_ascii=False),flush=True)
