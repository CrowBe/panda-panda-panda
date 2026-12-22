# Compare cantilever revisions

Open `/?project=beam`, choose **Stress**, then **Estimate**. The example fixes the
−X end of a 100 × 10 × 5 mm beam and distributes 0.5 N downwards (−Z) across
the +X end. The initial Young’s modulus (2,000 MPa) and Poisson ratio (0.30)
are illustrative, not properties measured on a print.

Switch between signed **Axial stress** (negative means compression) and
**Displacement** (magnitude). Tap a triangle or focus the map and press the
left and right arrow keys to inspect both quantities. Colors rescale for each
solve. Compare numbers, not colors. Close the dialog, change **Thickness** to
10 mm and estimate again with the same load. The deflection should fall to
about one eighth. Changing the design or any input retires the previous map.

**These estimates are not load ratings or safety certification.** The model
assumes a homogeneous isotropic solid, linear elasticity, small displacements,
a rigid clamp and a static load. It isolates one instance, ignoring assembly
forces, joints, impact, layer orientation, infill, creep and material failure.
Printed stiffness depends on the process; see [NIST’s study of effective
Young’s modulus](https://www.nist.gov/publications/estimations-effective-youngs-modulus-specimens-prepared-fused-filament-fabrication).

## Supported inputs

Use a world-axis-aligned rectangular beam, optionally tapering linearly and
symmetrically in width, with constant depth along the force direction. Each
end width and the depth must be between 1/30 and 1/5 of the span. The wider
end can be at most twice as wide as the narrower one. The selected solid must
have exactly eight corners and twelve boundary triangles. Holes, fillets,
disconnected parts, arbitrary meshes and non-aligned rotations are unsupported.
The solver does not replace unsupported geometry with its bounding box.

With the optional CAD and analysis dependencies available, run from the repository root:

```python
import json
from pathlib import Path
from builds.analysis.stress import calculate
from cad_lib.features import build

design = json.loads(Path('examples/beam.json').read_text())
options = dict(instance='beam', fixed_face='-X', loaded_face='+X', direction='-Z',
               force_n=0.5, modulus_mpa=2000, poisson=0.3)
result = calculate(build(design), options)
print(result['deflection_mm'], result['midspan_mpa'], result['reaction_n'])
```

Faces and direction use signed world axes (`-X`, `+X`, `-Y`, `+Y`, `-Z`, `+Z`).
Select opposite ends, a transverse direction, positive total force and modulus,
and Poisson ratio from 0 to 0.45. Invalid or unresolved cases raise `ValueError`.
The result includes the inputs, assumptions, world XYZ clamp reactions in N,
element counts and fractional `reaction_error` and `refinement_change`.
`surface.faces` indexes undeformed `surface.vertices_mm` in local coordinates
(distance from clamp, centered width, centered depth). Each face has a mean
axial stress in `axial_mpa` and a mean displacement vector’s magnitude in
`displacement_mm` at the same index.

## Numerical checks

[scikit-fem linear elasticity](https://scikit-fem.readthedocs.io/en/latest/listofexamples.html#example-11-three-dimensional-linear-elasticity)
uses quadratic displacements on 288 then 2,304 tetrahedra. The structured mesh
follows the actual section widths. Each solve checks connectivity, positive
orientation, volume, loaded area and reaction balance (error below 1% of the
force). The tip value is the mean displacement in the load direction over the
loaded end. The stress value averages absolute axial stress by area on the two
outer fibers in strips straddling midspan. Neither the maximum at the clamp
nor individual map triangles are convergence benchmarks.

Both reported values must change by less than 2% of the fine result and agree
within 5% with Euler–Bernoulli theory. Tip deflection above 5% of span is
rejected. For width `b(x)`, depth `h`, span `L` and total force `F`, integrate
`F (L − x)² / (E I(x))` along the span with `I(x) = b(x) h³ / 12` for the
reference deflection. Use `6 F (L/2) / (b(L/2) h²)` for the midspan stress.

Run `python -m pytest -p no:cacheprovider -q tests/test_builds_stress.py`.
Observed on Python 3.12.14 with scikit-fem 12.0.2, SciPy 1.18.1 and NumPy 2.5.5:

| Section (mm) | Tip, solid / reference (mm) | Midspan, solid / reference (MPa) | Refinement change |
| --- | --- | --- | --- |
| 10 × 5 | 0.79367 / 0.80000 | 0.60000 / 0.60000 | 0.722% |
| 10 × 10 | 0.09984 / 0.10000 | 0.15000 / 0.15000 | 0.580% |
| Width 10 → 6, depth 5 | 0.89070 / 0.89615 | 0.75009 / 0.75000 | 0.644% |

For the taper the test also solves an independent one-dimensional beam
boundary-value problem using [SciPy collocation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_bvp.html).
It fixes displacement and slope at the root and prescribes moment and shear at
the tip. This checks the global response, not local three-dimensional stresses
or measured performance.
