# Bambu Studio printer profiles

The P2S, A1, A1 mini, X1C, X1E, P1S, P1P, H2S, H2D, H2D Pro, H2C and X2D project templates contain settings and machine G-code
from [Bambu Studio](https://github.com/bambulab/BambuStudio), distributed
under the [GNU Affero General Public License v3](BambuStudio-LICENSE.txt).

On 2026-12-12, Jonathan Drake (@drake) contributed the H2D template.
It combines the [v02.09.02.62 profiles](https://github.com/bambulab/BambuStudio/tree/v02.09.02.62/resources/profiles/BBL)
with project defaults, eight filament slots, nozzle mappings and flush volumes.
The repository's `tools/build_printer_template.py` contains the conversion
code and instructions for regenerating the template.

On 2026-12-13, Buğra Canata (@bcanata) contributed the A1 template, generated
with the same tool from the
[v02.09.02.65 profiles](https://github.com/bambulab/BambuStudio/tree/v02.09.02.65/resources/profiles/BBL)
(as shipped in Bambu Studio 02.09.02.65 for macOS), with four filament slots.
Its `version` key keeps the project format value of the P2S reference template.

On 2026-12-18, Michael Galpert (@mgalpert) contributed the four H2C templates
(`0.2`, `0.4`, `0.6`, and `0.8` mm nozzles), generated with the same tool from
the [v02.09.02.62 profiles](https://github.com/bambulab/BambuStudio/tree/v02.09.02.62/resources/profiles/BBL)
(verified byte-for-byte identical against Bambu Studio `v02.09.02.65`), with eight
filament slots, Vortek hotend slot declarations, nozzle mappings, and flush volumes.

On 2026-12-19, templates for X1 Carbon (`x1c`), X1E (`x1e`), P1S (`p1s`), P1P
(`p1p`), A1 mini (`a1_mini`), H2S (`h2s`), and H2D Pro (`h2d_pro`) were generated
with `tools/build_printer_template.py` from the
[v02.09.02.62 profiles](https://github.com/bambulab/BambuStudio/tree/v02.09.02.62/resources/profiles/BBL)
(as shipped in Bambu Studio 02.09.02.62 for macOS).

On 2026-12-23, Ben Crow (@CrowBe) contributed the X2D (`x2d`, 0.4 mm nozzle)
template, generated with `tools/build_printer_template.py` from the
[v02.09.02.62 profiles](https://github.com/bambulab/BambuStudio/tree/v02.09.02.62/resources/profiles/BBL)
(as shipped in Bambu Studio 02.09.02.62 for macOS), with eight filament slots,
nozzle mappings, and flush volumes. On 2026-12-27, the matching X2D `0.2`,
`0.6`, and `0.8` mm nozzle templates were generated with the same tool from the
same `v02.09.02.62` profiles.
