"""Synthetic file exchange tests; these are not samples from a design service."""

from __future__ import annotations

import hashlib
import json
import struct
import zipfile

import pytest

import bambu_3mf_pack
import bambu_import as intake
import bambu_prepare as prep
import bambu_printers


def model(resources, build='', unit='millimeter'):
    return f'''<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
      xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
      xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02" unit="{unit}">
      <resources>{resources}</resources><build>{build}</build></model>'''


def mesh(oid=1, name='knob', attrs='', first='', second=''):
    return f'''<object id="{oid}" name="{name}" {attrs}><mesh>
      <vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>
      <vertex x="0" y="2" z="0"/><vertex x="0" y="0" z="3"/></vertices>
      <triangles><triangle v1="0" v2="1" v3="2" {first}/>
      <triangle v1="0" v2="2" v3="3" {second}/></triangles></mesh></object>'''


def rels(target):
    return f'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="r1" Target="{target}"
      Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'''


def package(tmp_path, root, extra=None):
    path = tmp_path / 'dock.3mf'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in {'_rels/.rels': rels('/3D/start.model'), '3D/start.model': root,
                           **(extra or {})}.items():
            zf.writestr(name, data)
    return path


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv('PPP_HOME', str(tmp_path / 'runtime'))
    return tmp_path / 'runtime'


def test_revised_dock_carries_expectations_and_survives_download_cleanup(tmp_path, home):
    expected = {'parts': {'dock': 1, 'knob': 2},
                'inserts': [{'part': 'dock', 'name': 'puck', 'count': 1, 'pause_mm': 8}]}
    objects = mesh() + mesh(2, 'dock')
    build = '<item objectid="2"/><item objectid="1"/>'
    path = package(tmp_path, model(objects, build))
    preview = intake.inspect_model(path)
    assert preview['completeness'] == 'unverified' and not home.exists()
    original = path.read_bytes()
    first = intake.import_model(path, expectations=expected)
    assert first['missing'] == {'knob': 1} and first['completeness'] == 'mismatch'
    assert first['source']['sha256'] == hashlib.sha256(original).hexdigest()

    package(tmp_path, model(objects, build + '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 5 0 0"/>'))
    second = intake.import_model(path, parent_id=first['candidate_id'])
    assert second['completeness'] == 'matched' and second['expectations'] == expected
    assert second['parent_id'] == first['candidate_id'] and second['missing'] == {}
    assert second['diff']['added'] == [second['instances'][2]['id']]
    assert second['diff']['changed'] == [] and second['diff']['removed'] == []
    assert intake.import_model(path, parent_id=second['candidate_id']) == second
    path.unlink()
    assert intake.load_candidate(first['candidate_id']) == first
    assert intake.load_candidate(second['candidate_id']) == second
    saved = home / 'candidates' / first['candidate_id'] / (first['source']['sha256'] + '.3mf')
    assert saved.read_bytes() == original
    saved.write_bytes(b'altered')
    with pytest.raises(ValueError, match='digest'):
        intake.load_scene(first['candidate_id'])


def test_nested_inch_components_keep_aligned_bodies_and_distinct_instances(tmp_path):
    parent = '''<object id="1" name="dial"><components><component objectid="2"
      transform="0 1 0 -1 0 0 0 0 1 0 1 0"/></components></object>
      <object id="2"><components><component p:path="parts.model" objectid="3"
      transform="1 0 0 0 1 0 0 0 1 2 0 0"/><component p:path="parts.model" objectid="4"/>
      </components></object>'''
    build = '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 3 0 0"/><item objectid="1"/>'
    leaf = '<basematerials id="8"><base name="PLA" displaycolor="#123456FF"/></basematerials>'
    leaf += mesh(3, attrs='pid="8" pindex="0"') + mesh(4, attrs='pid="8" pindex="0"')
    path = package(tmp_path, model(parent, build, 'inch'), {
        '3D/_rels/start.model.rels': rels('parts.model'), '3D/parts.model': model(leaf, unit='inch')})
    report = intake.import_model(path)
    scene = intake.load_scene(report['candidate_id'])
    a, b = scene['instances']
    assert (a['build_index'], b['build_index']) == (0, 1)
    assert a['part_id'] == b['part_id'] and a['id'] != b['id']
    assert a['transform'][9:] == pytest.approx([76.2, 0, 0])
    assert a['bounds_mm'][0] == pytest.approx([25.4, 25.4, 0])
    assert a['bounds_mm'][1] == pytest.approx([76.2, 101.6, 76.2])
    assert len(a['bodies']) == 2 and report['counts'] == {'dial': 2}
    body = a['bodies'][0]
    assert body['vertices'][1] == pytest.approx([0, 101.6, 0])
    assert body['faces'] == [[0, 1, 2], [0, 2, 3]] and body['tri_colors'] == [0, 0]
    assert scene['palette'] == [{'color': '#123456', 'material': 'PLA'}]


GROUP = '<m:colorgroup id="2"><m:color color="#AA0000"/><m:color color="#112233"/></m:colorgroup>'
ITEM = '<item objectid="1"/>'


def test_cli_binds_review_to_bytes_and_maker_list(tmp_path, capsys, home):
    path = package(tmp_path, model(mesh(), ITEM))
    expected = tmp_path / 'expected.json'
    expected.write_text('{"parts":{"knob":1},"inserts":[]}')
    args = [str(path), '--expectations', str(expected)]
    assert intake.main(['inspect', *args]) == 0
    candidate_id = json.loads(capsys.readouterr().out)['candidate_id']
    assert not home.exists()
    assert intake.main(['import', *args, '--reviewed-id', candidate_id]) == 0
    assert json.loads(capsys.readouterr().out)['completeness'] == 'matched'
    package(tmp_path, model(mesh(), ITEM * 2))
    assert intake.main(['import', *args, '--reviewed-id', candidate_id]) == 2
    assert 'changed' in json.loads(capsys.readouterr().out)['error']
    assert intake.main(['show', candidate_id]) == 0
    assert json.loads(capsys.readouterr().out)['counts'] == {'knob': 1}


def test_local_pack_is_one_instance_with_two_labeled_color_bodies(tmp_path):
    stl = tmp_path / 'triangle.stl'
    stl.write_bytes(struct.pack('<80sI12fH', b'', 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0))
    manifest = tmp_path / 'plate.json'
    manifest.write_text(json.dumps({
        'project_overrides': {'filament_colour': ['#FF0000'] * 4},
        'slot_materials': {'1': 'pla', '2': 'pla-matte'},
        'objects': [{'name': 'dial', 'extruder': 1, 'parts': [
            {'name': 'edge', 'source': str(stl), 'extruder': 2},
            {'name': 'fill', 'source': str(stl), 'extruder': 1}]}]}))
    path = tmp_path / 'generated.3mf'
    bambu_3mf_pack.pack_from_manifest(manifest, path)
    report = intake.import_model(path)
    assert report['counts'] == {'dial': 1}
    assert [(b['name'], b['colors']) for b in report['instances'][0]['bodies']] == [('edge', [0]), ('fill', [1])]
    assert [p['material'] for p in report['palette']] == ['PLA Matte', 'PLA Basic']
    slots = prep._slot_plan(report, bambu_printers.get_printer('a1_mini'), {}, {})
    assert [s['material'] for s in slots] == ['pla-matte', 'pla']


@pytest.mark.parametrize('metadata, expected', [
    ({'filament_type': ['PLA', 'PETG']}, ['PLA', 'PETG']),
    ({'filament_type': ['PLA', 'PLA', 'PETG', 'PETG'],
      'filament_settings_id': ['Bambu PLA Basic @BBL H2D', 'Bambu PETG HF @BBL H2D']}, ['PLA Basic', 'PETG HF']),
    ({'filament_type': ['PLA', 'PETG'], 'filament_settings_id': ['Bambu PLA Basic'] * 2}, ['PLA Basic', 'PETG']),
    ({'filament_type': ['PLA'], 'filament_settings_id': ['Bambu PLA Matte'] * 2 + [''] * 2}, ['PLA Matte', 'PLA']),
    ({'filament_settings_id': ['Bambu PETG HF', 'custom profile']}, ['PETG HF', None]),
    ({'filament_type': ['PLA', '']}, ['PLA', None]),
])
def test_same_color_paint_and_extruder_keep_slot_materials(tmp_path, metadata, expected):
    path = package(tmp_path, model(mesh(second='paint_color="8"'), ITEM), {
        'Metadata/project_settings.config': json.dumps({'filament_colour': ['#ff0000', '#FF0000FF'], **metadata}),
        'Metadata/model_settings.config': '<config><object id="1"><metadata key="extruder" value="1"/></object></config>'})
    scene = intake.load_scene(intake.import_model(path)['candidate_id'])
    assert scene['palette'] == [{'color': '#FF0000', 'material': material} for material in expected]
    assert scene['instances'][0]['bodies'][0]['tri_colors'] == [0, 1]


def test_standard_and_bambu_colors_agree_without_importing_machine_commands(tmp_path):
    standard = GROUP + mesh(attrs='pid="2" pindex="0"', second='pid="2" p1="1"')
    path = package(tmp_path, model(standard, ITEM))
    first = intake.import_model(path)
    package(tmp_path, model(mesh(second='paint_color="8"'), ITEM), {
        'Metadata/project_settings.config': json.dumps({'filament_colour': ['#aa0000', '#112233'],
                                                        'machine_start_gcode': 'FOREIGN'}),
        'Metadata/model_settings.config': '<config><object id="1"><metadata key="extruder" value="1"/></object></config>',
        'Metadata/plate_1.gcode': 'FOREIGN'})
    second = intake.import_model(path)
    for report in (first, second):
        scene = intake.load_scene(report['candidate_id'])
        assert [p['color'] for p in scene['palette']] == ['#AA0000', '#112233']
        assert [p['material'] for p in scene['palette']] == [None, None]
        assert scene['instances'][0]['bodies'][0]['tri_colors'] == [0, 1]
        assert 'FOREIGN' not in json.dumps(scene)


@pytest.mark.parametrize('binary', [False, True])
def test_stl_requires_scale_and_discloses_missing_colors(tmp_path, binary):
    path = tmp_path / 'piece.stl'
    if binary:
        path.write_bytes(struct.pack('<80sI12fH', b'solid', 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0))
    else:
        path.write_text('solid piece\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\n'
                        'vertex 0 1 0\nendloop\nendfacet\nendsolid piece\n')
    with pytest.raises(ValueError, match='unit'):
        intake.import_model(path)
    report = intake.import_model(path, stl_unit='inch')
    assert report['instances'][0]['dimensions_mm'] == [25.4, 25.4, 0]
    assert report['scale']['mm_per_unit'] == 25.4 and 'color' in ' '.join(report['losses'])
    assert intake.load_scene(report['candidate_id'])['instances'][0]['bodies'][0]['tri_colors'] == [None]


@pytest.mark.parametrize('resources, build, message', [
    (mesh(), '<item objectid="2"/>', 'missing'),
    (mesh() * 2, ITEM, 'duplicate'),
    (mesh(), '<item objectid="1" transform="1 2"/>', 'transform'),
    (mesh(), '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 NaN 0 0"/>', 'finite'),
    (mesh(), '<item objectid="1" transform="0 0 0 0 1 0 0 0 1 0 0 0"/>', 'transform'),
    (mesh().replace('x="1"', 'x="inf"'), ITEM, 'finite'),
    (mesh().replace('v1="0"', 'v1="-1"'), ITEM, 'index'),
    ('<object id="1"><components><component objectid="1"/></components></object>', ITEM, 'cycl'),
    (GROUP + mesh(first='pid="2" p1="0" p2="1" p3="0"'), ITEM, 'gradient'),
    (GROUP + mesh(first='pid="2" p1="0"'), ITEM, 'mixed'),
    (mesh(first='paint_color="unknown"'), ITEM, 'paint'),
    (mesh(first='paint_color="4"'), ITEM, 'palette'),
    (mesh(first='pid="7" p1="0"'), ITEM, 'property'),
    ('<object id="1"><components><component objectid="2" path="https://example.com/file" '
     'p:path="/3D/start.model"/></components></object>' + mesh(2), ITEM, 'ambiguous'),
    (mesh(), '<item objectid="1" path="https://example.com/file"/>', 'unsupported'),
])
def test_invalid_or_lossy_geometry_cannot_create_candidate(tmp_path, home, resources, build, message):
    with pytest.raises(ValueError, match=message):
        intake.import_model(package(tmp_path, model(resources, build)))
    assert not home.exists()


@pytest.mark.parametrize('extra', [
    {'../bad': 'bad'}, {'3D/START.model': 'duplicate'},
    {'_rels/.rels': rels('https://example.com/model')},
    {'3D/_rels/start.model.rels': rels('x').replace('Id=', 'TargetMode="External" Id=')},
])
def test_unsafe_packages_rejected(tmp_path, extra):
    with pytest.raises(ValueError):
        intake.import_model(package(tmp_path, model(mesh(), ITEM), extra))


def test_limits_apply_to_expanded_archive_and_repeated_mesh_work(tmp_path, monkeypatch):
    path = package(tmp_path, model(mesh(), ITEM * 2), {'ignored': b'x' * 8192})
    monkeypatch.setattr(intake, 'MAX_EXPANDED_BYTES', 4096)
    with pytest.raises(ValueError, match='archive'):
        intake.import_model(path)
    monkeypatch.setattr(intake, 'MAX_EXPANDED_BYTES', 16384)
    monkeypatch.setattr(intake, 'MAX_TRIANGLES', 3)
    with pytest.raises(ValueError, match='mesh'):
        intake.import_model(path)
    monkeypatch.setattr(intake, 'MAX_DEPTH', 1)
    wrapper = '<object id="1"><components><component objectid="2"/></components></object>'
    with pytest.raises(ValueError, match='depth'):
        intake.import_model(package(tmp_path, model(wrapper + mesh(2), ITEM)))
