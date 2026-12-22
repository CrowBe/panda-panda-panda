"""Assembly frames and hand-build outputs for native projects."""

import json

import pytest

pytest.importorskip('manifold3d')
pytest.importorskip('build123d')
pytest.importorskip('pydantic', minversion='2')

from builds.instructions import instructions
from cad_lib.features import build
from test_builds_editor import api


def test_two_knobs_keep_their_frames_across_plates():
    case = dict(kernel='manifold3d', color='#665544', features=[
        dict(id='box', op='extrude', profile=dict(type='rect', width=60, depth=30), height=8)])
    knob = dict(kernel='manifold3d', color='#ffbb00', features=[
        dict(id='dial', op='extrude', profile=dict(type='circle', diameter=12), height=6)])
    scene = build(dict(schema_version=1, unit='mm', parts=dict(case=case, knob=knob), instances={
        'case': dict(part='case', rotate=[0, 0, 90]),
        'lower': dict(part='knob', at=[0, -12, 8]), 'upper': dict(part='knob', at=[0, 12, 8])}))
    plates = [dict(instance_ids=['case', 'lower']), dict(instance_ids=['upper'])]
    kit = instructions(scene, plates=plates)
    assert instructions(scene, plates=plates[::-1]) == kit
    assert kit['parts']['knob'] == dict(required=2, printed=2, missing=0)
    assert kit['frames']['case']['rotate'] == [0, 0, 90]
    assert kit['frames']['lower']['at'] == [0, -12, 8]
    assert kit['frames']['upper']['at'] == [0, 12, 8]
    assert kit['frames']['upper']['offset_mm'] != kit['frames']['lower']['offset_mm']
    shortage = instructions(scene, plates=plates[:1] * 2)
    assert shortage['parts']['knob'] == dict(required=2, printed=1, missing=1)
    assert shortage['missing_instances'] == ['upper']


def test_slider_explodes_along_rotated_parent_axis():
    block = dict(kernel='manifold3d', color='#665544', features=[
        dict(id='box', op='extrude', profile=dict(type='rect', width=20, depth=10), height=8)])
    scene = build(dict(schema_version=1, unit='mm', parts=dict(block=block), instances={
        'rail': dict(part='block', at=[12, 20, 0], rotate=[0, 90, 0]),
        'slide': dict(part='block', at=[32, 20, 0])}, joints={
        'travel': dict(kind='slider', parent='rail', child='slide', axis=[0, 0, 1], limits=[0, 30])}))
    x, y, z = instructions(scene)['frames']['slide']['offset_mm']
    assert x > 0 and (y, z) == pytest.approx((0, 0))


def test_shelf_stock_and_hardware(api, tmp_path):
    project = api('/api/project?project=shelf')
    payload = dict(project='shelf', base_revision=project['revision_id'], edits=[])
    path = tmp_path / 'hardware_inventory.json'
    drawer = dict(parts=[dict(id='M4', qty=2, notes='private'),
                         dict(id='order', catalog_id='M4', status='ordered', qty=3)])
    path.write_text(json.dumps(drawer))
    assert api('/api/instructions', payload)['hardware']['M4']['buy'] is None
    payload['use_inventory'] = True
    kit = api('/api/instructions', payload)
    assert 'private' not in json.dumps(kit)
    assert kit['hardware']['M4'] == dict(required=6, on_hand=2, pending=3, missing_today=4, buy=1)
    assert kit['parts']['side']['required'] == 2
    assert kit['cut_list']['side']['size_mm'] == [100, 120, 18]
    assert kit['cut_list']['deck']['size_mm'] == [300, 120, 18]
    assert kit['cut_list']['deck']['holes_mm'] == [[x, y, 4.5] for x in (30, 270) for y in (20, 60, 100)]
    assert kit['steps'][-1]['instance'] == 'top'
    assert kit['tools'] and kit['kerf_mm'] == 2
    del drawer['parts'][1]['qty']
    path.write_text(json.dumps(drawer))
    payload['edits'] = [dict(op='set_dimension', name='thickness', value=20)]
    changed = api('/api/instructions', payload)
    assert changed['hardware']['M4'] == dict(required=6, on_hand=2, pending=None, missing_today=4, buy=None)
    assert changed['cut_list']['side']['size_mm'] == [100, 120, 20]


def test_tiled_pattern_and_refusal_for_curved_organizer(api):
    pytest.importorskip('reportlab')
    path = '/api/export?format=patterns'
    shelf = api('/api/project?project=shelf')
    payload = dict(project='shelf', base_revision=shelf['revision_id'], edits=[])
    pdf = api(path, payload)
    assert pdf.startswith(b'%PDF-') and pdf.count(b'/Type /Page\n') == 3
    assert b'300 x 120 x 18 mm' in pdf and b'50 mm' in pdf
    assert b'2.834646 0 0 2.834646' in pdf  # PDF points per mm
    assert b'0 0 300 120 re' in pdf
    payload = dict(project='organizer', base_revision=api('/api/project')['revision_id'], edits=[])
    kit = api('/api/instructions', payload)
    assert not kit['cut_list'] and 'panel' in kit['unsupported']
    assert [step['instance'] for step in kit['steps']] == ['tray', 'compartment']
    assert kit['frames']['compartment']['offset_mm'][2] > 31
    assert 'panel' in api(path, payload, 400)['error']
