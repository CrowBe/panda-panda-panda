"""Mechanism references use CAD geometry and the optional MuJoCo engine."""

import json
import math

import pytest

pytest.importorskip('manifold3d')
pytest.importorskip('build123d')
pytest.importorskip('mujoco')

from cad_lib.features import build
from builds.analysis.motion import calculate


def mechanism(kind='hinge'):
    bar = dict(kernel='manifold3d', color='#227766', features=[dict(
        op='extrude', id='stock', profile=dict(type='rect', width=40, depth=4), height=4)])
    return dict(schema_version=1, unit='mm', parts={'bar': bar}, instances={
        'support': dict(part='bar', at=[0, 0, -120]), 'arm': dict(part='bar', at=[20, 0, 0]),
    }, joints={'pivot': dict(parent='support', child='arm', kind=kind,
                            origin=[0, 0, 120], limits=[-100, 90])})


def dynamics(**changes):
    return dict(dict(mode='dynamic', joint='pivot', mass_kg=1, inertia_kg_m2=0.001,
                     timestep_s=0.0005, duration_s=0.1, gravity_m_s2=9.81,
                     contact='frictionless', push=0), **changes)


def point(frame, xyz):
    return [sum(a*b for a, b in zip(row, [*xyz, 1])) for row in frame['transform_mm']]


def test_sweep_rotates_about_fixed_anchor_without_editing_scene():
    scene = build(mechanism())
    original = scene.preview()
    result = calculate(scene, dict(mode='sweep', joint='pivot', target=90))
    json.dumps(result, allow_nan=False)
    assert result['child'] == 'arm' and result['unit'] == 'deg'
    assert scene.preview() == original
    frames = result['frames']
    assert len(frames) > 2
    for i, frame in enumerate(frames):
        angle = math.pi/2 * i/(len(frames)-1)
        assert point(frame, [0, 0, 0]) == pytest.approx([0, 0, 0])
        assert point(frame, [40, 0, 0]) == pytest.approx([40*math.cos(angle), 40*math.sin(angle), 0])
    with pytest.raises(ValueError, match='limits'):
        calculate(scene, dict(mode='sweep', joint='pivot', target=91))


def test_parent_frame_and_interference_at_intermediate_samples():
    design = mechanism('slider')
    design['instances']['support']['rotate'] = [0, 90, 0]
    design['instances']['stop'] = dict(part='bar', at=[65, 0, 0])
    result = calculate(build(design), dict(mode='sweep', joint='pivot', target=90))
    frames = result['frames']
    assert result['anchor_mm'] == pytest.approx([120, 0, -120])
    assert point(frames[-1], [40, 0, 0]) == pytest.approx([130, 0, 0])
    assert not frames[0]['contacts_mm'] and not frames[-1]['contacts_mm']
    assert frames[len(frames)//2]['contacts_mm']['stop'] == pytest.approx(4)


def test_drop_converges_to_analytic_position_and_reports_units():
    scene = build(mechanism('slider'))
    coarse = calculate(scene, dynamics(timestep_s=0.005))
    fine = calculate(scene, dynamics(timestep_s=0.00001))
    json.dumps(fine, allow_nan=False)
    assert coarse['state'] == 'inconclusive'
    assert fine['state'] == 'current' and fine['unit'] == 'mm'
    assert fine['convergence']['max_delta'] < coarse['convergence']['max_delta']
    for frame in fine['frames']:
        reference = -0.5 * 9810 * frame['time_s']**2
        assert point(frame, [0, 0, 0])[2] == pytest.approx(reference, rel=0.01)
    final = fine['frames'][-1]
    assert final['time_s'] == pytest.approx(0.1)
    assert point(final, [0, 0, 0])[2] == pytest.approx(-49.05, rel=0.01)
    assert abs(final['position'] + 49.05) < abs(coarse['frames'][-1]['position'] + 49.05)


def test_push_obeys_mass_inertia_stops_and_contact_assumptions():
    design = mechanism('slider')
    design['instances']['support']['at'] = [0, 0, -24]
    scene = build(design)
    falling = calculate(scene, dynamics())['frames']
    assert any('support' in f['contacts_mm'] for f in falling)
    # The resting face is 20 mm below the start, the support is 4 mm thick.
    assert min(f['position'] for f in falling) > -24
    ignored = calculate(scene, dynamics(contact='report_only'))['frames']
    assert ignored[-1]['position'] == pytest.approx(-49.05, rel=0.01)
    assert any('support' in f['contacts_mm'] for f in ignored)
    pushed = calculate(scene, dynamics(push=40, mass_kg=2, gravity_m_s2=0))
    assert pushed['frames'][-1]['position'] == pytest.approx(90)
    # I about the pivot = I about the box centre + m * r².
    turn = calculate(build(mechanism()), dynamics(push=0.14))
    assert turn['frames'][-1]['position'] == pytest.approx(math.degrees(0.5), rel=0.01)


@pytest.mark.parametrize('key', ['mass_kg', 'inertia_kg_m2', 'timestep_s', 'contact'])
def test_dynamics_needs_explicit_assumptions(key):
    options = dynamics()
    del options[key]
    with pytest.raises(ValueError, match=key):
        calculate(build(mechanism()), options)


def test_missing_or_overconstrained_anchor_is_not_simulated():
    design = mechanism()
    options = dynamics()
    assert calculate(build(design), options)['state'] == 'current'
    design['joints'].clear()
    with pytest.raises(ValueError, match='[Ss]tale'):
        calculate(build(design), options)
    design = mechanism()
    design['joints']['lock'] = dict(parent='support', child='arm', kind='fixed')
    with pytest.raises(ValueError, match='[Uu]nsupported'):
        calculate(build(design), options)
