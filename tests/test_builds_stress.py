"""Compare solid elasticity to independent, slender-beam references."""

import json
from pathlib import Path

import pytest

pytest.importorskip('manifold3d')
pytest.importorskip('build123d')
pytest.importorskip('pydantic', minversion='2')
pytest.importorskip('skfem')

import numpy as np
from scipy.integrate import solve_bvp

from builds.analysis.stress import calculate
from cad_lib.features import build


@pytest.fixture
def beam():
    return json.loads((Path(__file__).parents[1] / 'examples' / 'beam.json').read_text())


LOAD = dict(instance='beam', fixed_face='-X', loaded_face='+X', direction='-Z',
            force_n=0.5, modulus_mpa=2000, poisson=0.3)


def check_response(result, deflection, stress):
    json.dumps(result, allow_nan=False)
    assert result['deflection_mm'] == pytest.approx(deflection, rel=.05)
    assert result['midspan_mpa'] == pytest.approx(stress, rel=.05)
    assert result['reaction_error'] < .01
    assert result['refinement_change'] < .02
    assert 0 < result['elements'][0] < result['elements'][1]
    surface = result['surface']
    assert len(surface['faces']) == len(surface['displacement_mm']) == len(surface['axial_mpa'])
    assert min(surface['axial_mpa']) < -stress < 0 < stress < max(surface['axial_mpa'])
    assert max(surface['displacement_mm']) == pytest.approx(deflection, rel=.05)


def test_cantilever_and_depth_edit(beam):
    first = calculate(build(beam), LOAD)
    check_response(first, .8, .6)
    assert first['reaction_n'] == pytest.approx([0, 0, .5], abs=.005)
    deeper = build(beam, edits=[dict(op='set_dimension', name='thickness', value=10)])
    second = calculate(deeper, LOAD)
    check_response(second, .1, .15)
    assert second['deflection_mm'] / first['deflection_mm'] == pytest.approx(1/8, rel=.05)


def test_width_taper_against_independent_beam_bvp(beam):
    # Euler-Bernoulli boundary-value problem: displacement, slope, moment, shear.
    def derivatives(x, y):
        inertia = (10 - .04*x) * 5**3 / 12
        return np.array([y[1], y[2] / (2000 * inertia), y[3], np.zeros_like(x)])

    def boundaries(root, tip):
        return np.array([root[0], root[1], tip[2], tip[3] + .5])

    stations = np.linspace(0, 100, 21)
    reference = solve_bvp(derivatives, boundaries, stations, np.zeros((4, 21)), tol=1e-9)
    assert reference.success
    beam['parts']['bar']['features'][0]['profile'] = dict(
        type='polygon', points=[[0, -5], [100, -3], [100, 3], [0, 5]])
    result = calculate(build(beam), LOAD)
    check_response(result, reference.sol(100)[0], reference.sol(50)[2] * 6 / (8 * 5**2))


def test_world_faces_and_changed_load(beam):
    beam['instances']['beam'].update(rotate=[0, 0, 90], at=[7, -2, 11])
    result = calculate(build(beam), dict(LOAD, fixed_face='+Y', loaded_face='-Y',
                                         direction='+X', force_n=1, modulus_mpa=4000))
    check_response(result, .2, .6)
    assert result['reaction_n'] == pytest.approx([-1, 0, 0], abs=.01)


@pytest.mark.parametrize('change, message', [
    (dict(instance='removed'), 'instance'),
    (dict(fixed_face=''), 'fixed_face'),
    (dict(loaded_face='-X'), 'opposite'),
    (dict(direction='+X'), 'transverse'),
    (dict(force_n=0), 'force_n'),
    (dict(modulus_mpa=float('nan')), 'modulus_mpa'),
    (dict(poisson=.5), 'poisson'),
    (dict(force_n=10), 'small-deflection'),
])
def test_invalid_conditions_produce_no_map(beam, change, message):
    with pytest.raises(ValueError, match=message):
        calculate(build(beam), dict(LOAD, **change))


def test_bore_cannot_be_treated_as_solid_stock(beam):
    beam['parts']['bar']['features'].append(dict(id='bore', op='extrude', mode='cut',
        profile=dict(type='circle', diameter=3), height=5))
    with pytest.raises(ValueError, match='rectangular beam'):
        calculate(build(beam), LOAD)


def test_reject_underresolved_wide_beam(beam):
    beam['dimensions']['width'] = 20
    with pytest.raises(ValueError, match='refinement'):
        calculate(build(beam), dict(LOAD, poisson=.45))
