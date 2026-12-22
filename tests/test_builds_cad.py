"""Native editing and file exchange (optional Builds stack)."""

import json
import math
from pathlib import Path

import pytest

pytest.importorskip('manifold3d')
cad = pytest.importorskip('build123d')
pytest.importorskip('pydantic', minversion='2')

from cad_lib.features import build, GENERATOR
from cad_lib.exchange import import_reference
from cad_lib.exporters import export_model
from bambu_projects import ProjectStore


def organizer():
    return json.loads((Path(__file__).parents[1] / 'examples/organizer.json').read_text())


def plate():
    return dict(schema_version=1, unit='mm', dimensions={'cap': 5, 'well': {'ref': 'cap', 'offset': 1}},
                parts={'plate': dict(kernel='build123d', color='#993311', features=[
                    dict(id='stock', op='extrude', profile={'type': 'rect', 'width': 40, 'depth': 20}, height=4),
                    dict(id='well', op='extrude', mode='cut', profile={'type': 'circle', 'diameter': 'well'}, height=4),
                ])}, instances={'base': {'part': 'plate'}})


def test_derived_well_drilled_step_and_archived_base(tmp_path):
    original = plate()
    scene = build(original, edits=[{'op': 'set_dimension', 'name': 'cap', 'value': 7}])
    assert original['dimensions']['cap'] == 5
    assert scene.dimensions['well'] == 8
    step = export_model(scene, 'step')
    path = tmp_path / 'plate.step'
    path.write_bytes(step)
    reopened = cad.import_step(path)
    assert len(reopened.solids()) == 1
    assert [f.radius for f in reopened.faces() if f.geom_type == cad.GeomType.CYLINDER] == pytest.approx([4], abs=1e-6)
    assert reopened.volume == pytest.approx((800 - 16 * math.pi) * 4, rel=1e-7)
    assert import_reference(step, 'step')['kind'] == 'solid'
    original['parts']['plate']['features'] = [dict(op='step', id='base', asset='source.step')]
    imported = build(original, {'source.step': step})
    assert imported.bodies['base'].solid.volume == pytest.approx(reopened.volume, rel=1e-7)
    store = ProjectStore(tmp_path, generators=[GENERATOR])
    rev = store.save('plate', imported.design, expected_base=None, request_id='one',
                     generator=GENERATOR, assets=imported.assets())
    assert store.asset('plate', rev['revision_id'], 'source.step') == step
    assert json.loads(store.asset('plate', rev['revision_id'], 'preview.json')) == imported.preview()


def test_selected_opening_and_exchange():
    original = organizer()
    before = build(original)
    after = build(original, edits=[dict(op='set_dimension', name='left_width',
                                        value=before.dimensions['left_width'] + 2)])
    a, b = before.bodies['tray'], after.bodies['tray']
    assert a.solid.volume > b.solid.volume
    assert {'left', 'right'} <= set(b.triangle_features)
    assert before.dimensions['right_width'] == after.dimensions['right_width']
    assert set(after.bodies) == {'tray', 'compartment'} and after.design['joints']
    stl = import_reference(export_model(after, 'stl'), 'stl', mm_per_unit=1)
    assert stl['kind'] == 'mesh' and 'sketch' not in stl
    assert len(stl['instances'][0]['faces']) == sum(len(v.mesh.faces) for v in after.bodies.values())
    color = import_reference(export_model(after, '3mf'), '3mf')
    assert {i['name'] for i in color['instances']} == set(after.bodies)
    assert {v['color'] for v in color['palette']} == {v.color for v in after.bodies.values()}


def test_invalid_edit_is_atomic():
    graph = plate()
    graph['protected'] = ['cap']
    with pytest.raises(ValueError, match='protected'):
        build(graph, edits=[dict(op='set_dimension', name='cap', value=7)])
    with pytest.raises(ValueError):
        build(graph, edits=[dict(op='python', script='pass')])
    assert graph == dict(plate(), protected=['cap'])
    with pytest.raises(ValueError, match='constraint'):
        build(organizer(), edits=[dict(op='set_dimension', name='left_width', value=200)])
    with pytest.raises(ValueError, match='unknown'):
        build(dict(graph, constraints=[dict(left='missing', op='==', right='missing')]))
    with pytest.raises(ValueError, match='cut'):
        build(graph, edits=[dict(op='add_feature', part='plate', feature=dict(
            id='miss', op='extrude', mode='cut', at=[120, 0, 0], height=4,
            profile=dict(type='circle', diameter=3)))])


@pytest.mark.parametrize('kernel', ['build123d', 'manifold3d'])
def test_build_from_blank_and_replay_patterns(kernel):
    part = dict(kernel=kernel, color='#112233', features=[dict(
        id='ring', op='revolve', profile=dict(type='polygon', points=[[1, 0], [2, 0], [2, 3], [1, 3]]),
        mirror='YZ', repeat=dict(count=2, step=[6, 0, 0]), at=['offset', 0, 0])])
    scene = build(dict(schema_version=1, unit='mm', parts={}, instances={}), edits=[
        dict(op='add_dimension', name='offset', value=3),
        dict(op='add_part', name='rings', part=part),
        dict(op='add_instance', name='a', instance={'part': 'rings'}),
        dict(op='add_instance', name='b', instance={'part': 'rings'}),
        dict(op='move_instance', name='b', at=[0, 20, 0], rotate=[0, 0, 90]),
        dict(op='add_joint', name='pair', joint={'kind': 'fixed', 'parent': 'a', 'child': 'b'}),
    ])
    assert build(scene.design).design['joints']['pair']['child'] == 'b'
    assert scene.bodies['a'].mesh.volume == pytest.approx(36 * math.pi, rel=0.001)
    assert scene.bodies['b'].mesh.bounds[:, 1] == pytest.approx([9, 31], abs=0.01)


def test_resize_around_measured_magnet_and_hardware():
    part = dict(kernel='manifold3d', color='#112233', features=[
        dict(id='base', op='extrude', profile=dict(type='rect', width='width', depth=32), height=10),
        dict(id='pocket', op='magnet', diameter='measured', thickness=3, at=[-18, 0, 0]),
        dict(id='switch', op='switch', depth=10),
        dict(id='bore', op='fastener', size='M3', depth=10, at=[18, 0, 0]),
        dict(id='mark', op='text', text='A', height=5, depth=1, at=[-18, 0, 10]),
    ])
    graph = dict(schema_version=1, unit='mm', dimensions={'measured': 6.1, 'width': 54},
                 protected=['measured'], parts={'holder': part}, instances={'a': {'part': 'holder'}})
    first = build(graph)
    second = build(graph, edits=[dict(op='set_dimension', name='width', value=64)])
    for scene in (first, second):
        body = scene.bodies['a']
        assert body.solid is None
        assert set(body.triangle_features) == {'base', 'pocket', 'switch', 'bore', 'mark'}
        triangles = body.mesh.triangles[[name == 'pocket' for name in body.triangle_features]]
        assert triangles[:, :, 0].max() - triangles[:, :, 0].min() == pytest.approx(6.3, abs=1e-5)
        assert triangles[:, :, 2].max() == pytest.approx(3.15, abs=1e-5)
    assert second.bodies['a'].mesh.volume - first.bodies['a'].mesh.volume == pytest.approx(3200)
    with pytest.raises(ValueError, match='mesh'):
        export_model(second, 'step')


def test_planar_and_mesh_references():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><polygon points="0,0 3,0 0,2"/></svg>'
    dxf = b'0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n90\n3\n70\n1\n10\n0\n20\n0\n10\n3\n20\n0\n10\n0\n20\n2\n0\nENDSEC\n0\nEOF\n'
    for data, fmt in [(svg, 'svg'), (dxf, 'dxf')]:
        result = import_reference(data, fmt, mm_per_unit=2)
        assert result['profile'] == {'type': 'polygon', 'points': [[0, 0], [6, 0], [0, 4]]}
        with pytest.raises(ValueError, match='scale'):
            import_reference(data, fmt)
    obj = b'v 0 0 0\nv 3 0 0\nv 0 2 0\nf 1 2 3\n'
    result = import_reference(obj, 'obj', mm_per_unit=2)
    assert result['instances'][0]['bounds_mm'] == [[0, 0, 0], [6, 4, 0]]
    for data, fmt in [(b'<svg><script/></svg>', 'svg'), (b'<svg onload="x"/>', 'svg'),
                      (b'mtllib external.mtl\n' + obj, 'obj'), (dxf.replace(b'LWPOLYLINE', b'INSERT'), 'dxf')]:
        with pytest.raises(ValueError):
            import_reference(data, fmt, mm_per_unit=1)
