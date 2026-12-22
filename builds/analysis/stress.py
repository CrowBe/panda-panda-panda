"""Small-strain 3D elasticity for a single cantilever. Units: mm, N, MPa."""

from dataclasses import dataclass
import math
from typing import Literal

import numpy as np
import skfem
from pydantic import BaseModel, ConfigDict, Field
from scipy.integrate import quad
from skfem import Basis, ElementTetP2, ElementVector, FacetBasis, LinearForm, MeshTet, condense, solve
from skfem.helpers import sym_grad
from skfem.models.elasticity import lame_parameters, linear_elasticity, linear_stress


Face = Literal['-X', '+X', '-Y', '+Y', '-Z', '+Z']


class Load(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)

    instance: str
    fixed_face: Face
    loaded_face: Face
    direction: Face
    force_n: float = Field(gt=0)
    modulus_mpa: float = Field(gt=0)
    poisson: float = Field(ge=0, le=.45)


@dataclass
class Beam:
    length: float
    root: float
    tip: float
    depth: float
    axes: list[int]
    span_sign: int


def _geometry(body, load):
    # Work from the selected instance in world coordinates, never just its AABB.
    span = 'XYZ'.index(load.fixed_face[1])
    bend = 'XYZ'.index(load.direction[1])
    if load.fixed_face == load.loaded_face or load.fixed_face[1] != load.loaded_face[1]:
        raise ValueError('Clamp and load must be on opposite end faces.')
    if span == bend:
        raise ValueError('Force must be transverse to the span.')
    axes = [span, 3 - span - bend, bend]
    sign = 1 if load.loaded_face[0] == '+' else -1
    mesh = body.mesh
    unsupported = 'Use a single axis-aligned rectangular beam or symmetric linear width taper.'
    if (len(mesh.vertices) != 8 or len(mesh.faces) != 12 or not mesh.is_volume
            or not mesh.is_convex or mesh.body_count != 1):
        raise ValueError(unsupported)
    x, y, z = (mesh.vertices - mesh.bounds.mean(axis=0))[:, axes].T
    length, depth = np.ptp(x), np.ptp(z)
    tol = length * 1e-8
    widths = []
    for end in (-sign, sign):
        at_end = np.abs(x - end*length/2) <= tol
        if at_end.sum() != 4:
            raise ValueError(unsupported)
        width = np.ptp(y[at_end])
        for side in (-1, 1):
            for edge in (-1, 1):
                if not np.any(at_end & (np.abs(y - side*width/2) <= tol) & (np.abs(z - edge*depth/2) <= tol)):
                    raise ValueError(unsupported)
        widths.append(width)
    if not (min(widths) >= .5*max(widths) and length/30 <= min(*widths, depth)
            and max(*widths, depth) <= length/5):
        raise ValueError('Use a slender beam: width and depth 1/30 to 1/5 of span, taper at most 2:1.')
    return Beam(length, *widths, depth, axes, sign)


def _solve(beam, load, n):
    # Split a structured grid into tetrahedra, mapping each section to its
    # actual width. Local x starts at the clamp; y and z are centred.
    length, depth = beam.length, beam.depth
    mesh = MeshTet.init_tensor(np.linspace(0, length, 6*n + 1), np.linspace(-.5, .5, n + 1),
                               np.linspace(-depth/2, depth/2, n + 1)).oriented()
    points = mesh.p.copy()
    points[1] *= beam.root + (beam.tip - beam.root) * points[0] / length
    mesh = MeshTet(points, mesh.t)
    element = ElementVector(ElementTetP2())
    basis = Basis(mesh, element, intorder=2)
    volume = length * depth * (beam.root + beam.tip) / 2
    if not mesh.is_valid() or not np.all(mesh.orientation() == 1) or not math.isclose(basis.dx.sum(), volume):
        raise ValueError('Invalid volume mesh.')
    fixed = basis.get_dofs(lambda p: p[0] == 0).all()
    loaded = mesh.facets_satisfying(lambda p: np.isclose(p[0], length, atol=0))
    tip = FacetBasis(mesh, element, facets=loaded, intorder=2)
    if not fixed.size or not math.isclose(tip.dx.sum(), beam.tip * depth):
        raise ValueError('Could not resolve the end faces.')
    force = load.force_n if load.direction[0] == '+' else -load.force_n
    rhs = LinearForm(lambda v, w: v[2]).assemble(tip) * (force / tip.dx.sum())
    lame = lame_parameters(load.modulus_mpa, load.poisson)
    stiffness = linear_elasticity(*lame).assemble(basis)
    u = solve(*condense(stiffness, rhs, D=fixed))
    residual = stiffness @ u - rhs
    reaction = np.bincount(fixed % 3, weights=residual[fixed], minlength=3)
    error = np.linalg.norm(reaction + [0, 0, force]) / load.force_n
    if not error < .01:
        raise ValueError('Unstable solution: clamp reactions do not balance the applied force.')
    reaction[0] *= beam.span_sign
    surface = FacetBasis(mesh, element, intorder=2)
    field = surface.interpolate(u)
    displacement = np.linalg.norm(field.mean(axis=-1), axis=0)
    axial = linear_stress(*lame)(sym_grad(field))[0, 0].mean(axis=-1)
    faces = mesh.facets[:, surface.find].T
    centres = mesh.p[:, faces].mean(axis=2)
    # Area-average the two surface strips straddling midspan, not clamp peaks.
    outer = ((np.abs(centres[0] - length/2) < length / (6*n)) &
             np.isclose(np.abs(centres[2]), depth/2, atol=0))
    stress = np.average(np.abs(axial[outer]), weights=surface.dx[outer].sum(axis=1))
    deflection = (rhs @ u) / load.force_n
    if not (0 < deflection <= .05*length and stress > 0 and np.isfinite(axial).all()
            and np.isfinite(displacement).all()):
        raise ValueError('Outside the small-deflection model. Check force and modulus.')
    return dict(deflection_mm=float(deflection), midspan_mpa=float(stress),
                reaction_n=reaction[np.argsort(beam.axes)].tolist(), reaction_error=float(error),
                elements=mesh.nelements,
                surface=dict(vertices_mm=mesh.p.T.tolist(), faces=faces.tolist(),
                             displacement_mm=displacement.tolist(), axial_mpa=axial.tolist()))


def calculate(scene, options: dict) -> dict:
    """Estimate a selected instance in isolation; never return an unchecked map."""
    load = Load.model_validate(options)
    if load.instance not in scene.bodies:
        raise ValueError('Select a current solid instance.')
    beam = _geometry(scene.bodies[load.instance], load)
    coarse = _solve(beam, load, 2)
    fine = _solve(beam, load, 4)
    change = max(abs(coarse[k] - fine[k]) / fine[k] for k in ('deflection_mm', 'midspan_mpa'))
    if not change < .02:
        raise ValueError('Mesh refinement changed deflection or midspan stress by 2% or more.')
    # Independent Euler–Bernoulli checks for this geometry. Virtual work gives
    # the displacement integral with t = x / span and I(t) = width(t) h³ / 12.
    integral, _ = quad(lambda t: (1-t)**2 / (beam.root + (beam.tip-beam.root)*t), 0, 1)
    tip = 12 * load.force_n * (beam.length/beam.depth)**3 * integral / load.modulus_mpa
    stress = 6 * load.force_n * beam.length / ((beam.root + beam.tip) * beam.depth**2)
    if not (abs(fine['deflection_mm'] - tip) <= .05*tip and abs(fine['midspan_mpa'] - stress) <= .05*stress):
        raise ValueError('Response differs from slender-beam theory by more than 5%.')
    return dict(fine, elements=[coarse['elements'], fine['elements']], refinement_change=change,
                options=load.model_dump(), solver=f'scikit-fem {skfem.__version__}',
                assumptions='Estimate only, not measured or safety certified. Uniform isotropic solid, '
                            'rigid clamp and uniform end traction. No layer, infill, joint or impact effects.')
