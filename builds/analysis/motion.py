"""Single-joint MuJoCo previews. CAD poses are absolute; only the child moves."""

import math
from typing import Annotated, Literal, Union

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from cad_lib.features import Graph, Name, _transform


class Sweep(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)
    mode: Literal['sweep']
    joint: Name
    target: float = Field(description='Travel from rest in mm (slider) or degrees (hinge).')


class Dynamic(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)
    mode: Literal['dynamic']
    joint: Name
    mass_kg: float = Field(gt=0)
    inertia_kg_m2: float = Field(gt=0, description='Isotropic moment about the box centre.')
    timestep_s: float = Field(gt=0)
    duration_s: float = Field(gt=0)
    gravity_m_s2: float = Field(description='Positive toward world −Z.')
    push: float = Field(description='Constant signed force in N (slider) or torque in N·m (hinge).')
    contact: Literal['frictionless', 'report_only']


Options = Annotated[Union[Sweep, Dynamic], Field(discriminator='mode')]


def _model(mj, scene, joint, anchor, axis, run):
    spec = mj.MjSpec()
    # Vertices are already in world coordinates. Start the child frame at identity
    # so its solver transform can be applied directly to the preview vertices.
    moving = spec.worldbody.add_body()
    if isinstance(run, Dynamic):
        spec.option.gravity = [0, 0, -run.gravity_m_s2]
        moving.explicitinertial = True
        moving.mass = run.mass_kg
        moving.ipos = scene.bodies[joint.child].mesh.bounds.mean(axis=0) / 1000
        moving.inertia = [run.inertia_kg_m2] * 3
    kind = mj.mjtJoint.mjJNT_HINGE if joint.kind == 'hinge' else mj.mjtJoint.mjJNT_SLIDE
    moving.add_joint(type=kind, axis=axis, pos=anchor / 1000)
    for name, body in scene.bodies.items():
        parent = moving if name == joint.child else spec.worldbody
        # The default 20 ms response permits a falling part to pass through a
        # thin support. Use a 2 ms time constant and critical damping instead.
        parent.add_geom(name=name, type=mj.mjtGeom.mjGEOM_BOX, condim=1, solref=[0.002, 1],
                        pos=body.mesh.bounds.mean(axis=0) / 1000, size=body.mesh.extents / 2000)
    return spec.compile()


def _frame(mj, model, data, child, scale, time_s=None):
    # Recompute contacts at the plotted pose, not the pre-integration state.
    model.opt.disableflags = 0
    mj.mj_forward(model, data)
    contacts = {}
    for contact in data.contact:
        for geom in contact.geom:
            name = model.geom(geom).name
            if name != child:
                contacts[name] = max(contacts.get(name, 0), float(-1000 * contact.dist))
    transform = np.column_stack((data.xmat[1].reshape(3, 3), data.xpos[1] * 1000))
    return dict(position=float(data.qpos[0] / scale), time_s=time_s,
                transform_mm=transform.tolist(), contacts_mm=contacts)


def _simulate(mj, model, joint, scale, run, refinement):
    ratio = run.duration_s / run.timestep_s
    if not 1 <= ratio <= 10000 or not math.isclose(ratio, round(ratio)):
        raise ValueError('Duration must be 1 to 10000 whole timesteps.')
    steps = round(ratio)
    stride = math.ceil(steps / 200)
    model.opt.timestep = run.timestep_s / refinement
    data = mj.MjData(model)
    data.qfrc_applied[0] = run.push
    lo, hi = (v * scale for v in joint.limits)
    frames = []
    for i in range(steps + 1):
        if i % stride == 0 or i == steps:
            frames.append(_frame(mj, model, data, joint.child, scale, i * run.timestep_s))
        if i == steps:
            break
        if run.contact == 'report_only':
            model.opt.disableflags = mj.mjtDisableBit.mjDSBL_CONSTRAINT
        for _ in range(refinement):
            mj.mj_step(model, data)
            if data.warning.number.any() or not math.isfinite(data.qpos[0]):
                raise ValueError('Inconclusive motion: check inputs and reduce the timestep.')
            # Ideal inelastic end stops, rather than allowing soft limit penetration.
            if not lo <= data.qpos[0] <= hi:
                data.qpos[0] = max(lo, min(hi, data.qpos[0]))
                data.qvel[0] = 0
    return frames


def calculate(scene, options: dict) -> dict:
    """Return sampled motion for this scene only. Callers bind it to the draft/revision."""
    run = TypeAdapter(Options).validate_python(options)
    graph = Graph.model_validate(scene.design)
    joint = graph.joints.get(run.joint)
    if joint is None:
        raise ValueError('Stale motion: joint anchor no longer exists.')
    if joint.kind == 'fixed' or any(joint.child in (j.parent, j.child)
                                    for name, j in graph.joints.items() if name != run.joint):
        raise ValueError('Unsupported joint: choose a hinge or slider with an independently moving child.')
    if isinstance(run, Sweep) and not joint.limits[0] <= run.target <= joint.limits[1]:
        raise ValueError(f'Target outside joint limits {joint.limits}.')
    try:
        import mujoco as mj
    except (ImportError, OSError) as exc:
        raise ValueError('Motion unavailable. Install MuJoCo from requirements-analysis.txt.') from exc

    parent = graph.instances[joint.parent]
    at = [scene.dimensions.get(x, x) for x in parent.at]
    pose = _transform(at, parent.rotate)
    anchor = pose[:3, :3] @ joint.origin + pose[:3, 3]
    axis = pose[:3, :3] @ joint.axis
    unit, scale = ('deg', math.pi / 180) if joint.kind == 'hinge' else ('mm', 0.001)
    model = _model(mj, scene, joint, anchor, axis, run)
    result = dict(state='current', solver=f'MuJoCo {mj.__version__}', options=run.model_dump(),
                  child=joint.child, parent=joint.parent, anchor_mm=anchor.tolist(), axis=axis.tolist(),
                  unit=unit, limits=joint.limits, convergence=None, assumptions=[
                      'Only the child moves. Contact boxes enclose the rest meshes and fill concavities.',
                      'Sampled overlaps can miss collisions. This is not a printability or safety check.'])
    if isinstance(run, Sweep):
        data = mj.MjData(model)
        result['frames'] = []
        for position in np.linspace(0, run.target, 101):
            data.qpos[0] = position * scale
            result['frames'].append(_frame(mj, model, data, joint.child, scale))
    else:
        coarse = _simulate(mj, model, joint, scale, run, 1)
        # Keep identical sample times while reducing Euler integration error,
        # including the first small displacements from rest.
        refinement = 4
        fine = _simulate(mj, model, joint, scale, run, refinement)
        delta = max(abs(a['position'] - b['position']) for a, b in zip(coarse, fine))
        tolerance = 0.01 * max(abs(f['position']) for f in fine)
        result['convergence'] = dict(max_delta=delta, tolerance=tolerance, refined_step_s=run.timestep_s / refinement)
        if delta > tolerance:
            result['state'] = 'inconclusive'
        result['frames'] = fine
        result['assumptions'].append('From rest, constant push, isotropic inertia at box centre, inelastic stops.')
    return result
