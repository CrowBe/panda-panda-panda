# Try a moving part

Motion uses the optional Builds stack and MuJoCo 4.2.0, tested with Python 3.12.
From the repository root in a separate virtual environment:

```sh
python -m pip install -r requirements-builds.txt -r requirements-analysis.txt
python builds/editor.py --port 8765
```

Open the editor's organizer example and choose **Motion**. Without MuJoCo the
editor still works, but the motion calculation is unavailable.

1. Select `lift`, leave **Sweep** at 55 mm and choose **Run sweep**. Drag the
   preview to orbit. The red dot marks the joint anchor. Press **Play**, scrub
   the timeline or use the arrow keys. **Reset** returns to the assembled pose.
2. At rest the compartment is orange and reports 20 mm of overlap with the tray.
   These are **box contacts**, not a claim that the parts intersect. The box
   fills the socket. At 55 mm the boxes are clear.
3. Switch to **Dynamics**. Try 0.1 kg, inertia 0.00004 kg·m², gravity 9.81 m/s²,
   a 1.5 N push, 0.0005 s timestep and 0.1 s duration. These are example inputs,
   not measured properties. Choose **Report only** and **Run dynamics**. Travel
   should be about 26 mm: `½ × (1.5 / 0.1 − 9.81) × 0.1²` metres. Playback
   stretches each run to three seconds; the readout shows simulated time.
4. Change gravity to zero. The previous result expires. Run again: the slider
   should reach its 55 mm stop. Editing the design also retires old frames.
   Playback never edits the design or replaces the separate print checks.

## Solver inputs and limits

`builds.analysis.motion.calculate(scene, options)` takes a `cad_lib.features.build`
scene and one of these option objects:

```json
{"mode":"sweep","joint":"lift","target":55}
```

```json
{"mode":"dynamic","joint":"lift","mass_kg":0.1,"inertia_kg_m2":0.00004,"push":1.5,"gravity_m_s2":9.81,"contact":"report_only","timestep_s":0.0005,"duration_s":0.1}
```

Only one child moves. All other instances stay fixed. Choose a hinge or slider
whose child has no other joints. The origin and axis are in the parent frame.
Sweep travel is signed degrees for a hinge or mm for a slider, relative to
the assembled pose. Targets outside the joint limits are rejected.

Dynamics starts from rest with a constant signed torque (N·m) about the hinge
or force (N) along the slider. Positive gravity points down world Z. Supply a
positive mass and isotropic moment of inertia about the centre of the child's
bounding box. Stops absorb velocity. `report_only` shows contacts without
applying forces. `frictionless` applies MuJoCo's compliant normal response
(2 ms time constant, damping ratio 1). Initial box overlap can eject a part
even if the actual geometry fits. Each box encloses its world mesh at rest
and moves rigidly with it. Thin obstacles and fast contacts can be missed.

Use 1–10,000 whole timesteps per run. The solver compares the requested step
with a quarter-step run and returns the finer frames. `inconclusive` means
the maximum difference at sampled times exceeded 1% of peak refined travel.
Reduce the step and retry. `current` refers only to the submitted inputs;
keep the draft or revision ID with the result. A missing anchor, unsupported
mechanism or invalid input raises `ValueError`. Each frame gives travel,
simulation time (null for a sweep), a 3×4 transform of original world points
in mm, and maximum sampled overlap per contacting instance in mm. No result
certifies fit, printability, strength or safety.

## Numerical checks

With pytest installed, run `python -m pytest -p no:cacheprovider tests/test_builds_motion.py`.
The references rotate a 40 mm arm through 90° and drop a slider under
9.81 m/s². At 0.1 s the expected drop is 49.05 mm. With a requested 10 µs
step the refined path matched `½gt²` within 1% at every sampled frame.
