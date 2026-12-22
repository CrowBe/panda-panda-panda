#!/usr/bin/env python3
"""Generate two original mesh snapshots for the offline Panda Print walkthrough.

Requires manifold3d from requirements-cad.txt. The default dimensions are
illustrative, not measurements. This does not import, approve or print anything.
"""

import argparse
import json
from pathlib import Path
import sys
import zipfile

from manifold3d import Manifold

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bambu_import
import bambu_measurements


def mesh_xml(solid, oid, name):
    mesh = solid.to_mesh()
    vertices = ''.join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in mesh.vert_properties)
    faces = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in mesh.tri_verts)
    return (f'<object id="{oid}" name="{name}" type="model"><mesh><vertices>{vertices}</vertices>'
            f'<triangles>{faces}</triangles></mesh></object>')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--measurements", type=Path, help="Ledger containing a measured puck_diameter in mm")
    args = parser.parse_args()
    diameter = 48.0
    if args.measurements:
        reading = bambu_measurements.get_measurement(args.measurements, "puck_diameter")
        diameter = reading["value_mm"]
        if reading["provisional"] or not 30 <= diameter <= 56:
            parser.error("This case needs a measured puck diameter between 30 and 56 mm")

    # Screen faces up. Leave an open cable exit at the top of the cabinet.
    radius = (diameter + 0.6) / 2
    case = Manifold.cube((100, 72, 12)).translate((-50, -36, 0))
    case -= Manifold.cylinder(7, radius, radius, 64).translate((-13, 0, 6))
    case -= Manifold.cube((6, 38, 7)).translate((-16, 0, 6))
    for y in (-14, 14):
        case -= Manifold.cylinder(3, 7.3, 7.3, 32).translate((32, y, 10))
    # A separate closed pocket for an inert 8 × 2 mm ceramic token, not the charger.
    case -= Manifold.cylinder(2.64, 4.4, 4.4, 24).translate((32, 0, 2.12))
    knob = Manifold.cylinder(6, 7, 7, 32)
    knob += Manifold.cube((2, 6, 1)).translate((-1, 0, 6))

    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    resources = mesh_xml(case, 1, "dock") + mesh_xml(knob, 2, "knob")
    build = '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 65 60 0"/>'
    for name, y in (("first", 45), ("revised", 75)):
        build += f'<item objectid="2" transform="1 0 0 0 1 0 0 0 1 135 {y} 0"/>'
        members = {
            "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
            "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="r1" Target="/3D/dock.model" '
                'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
            "3D/dock.model": '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                f'<resources>{resources}</resources><build>{build}</build></model>',
        }
        with zipfile.ZipFile(out / f"{name}.3mf", "w") as archive:
            for member, data in members.items():
                archive.writestr(zipfile.ZipInfo(member), data)

    dock, lower, upper = [i["id"] for i in bambu_import.inspect_model(out / "revised.3mf")["instances"]]
    parts = {"parts": {"dock": 1, "knob": 2}, "inserts": [
        {"name": "ceramic_token", "count": 1, "part": "dock", "pause_mm": 5},
        {"name": "puck", "count": 1, "part": "dock"},
    ]}
    pocket = {"name": "puck", "bounds_mm": [[-13-radius, -radius, 6], [-13+radius, radius, 12]]}
    if args.measurements:
        pocket.update(measurement="puck_diameter", axis="x", clearance_mm=0.5)
    settings = {
        "printer": "a1_mini", "nozzle_mm": 0.4, "material": "PLA", "color": "#FF6600", "brim_mm": 3,
        "changes": {dock: {"protected": [pocket]}},
        "poses": {dock: {}, lower: {"translate": [32, -14, 10.2]}, upper: {"translate": [32, 14, 10.2]}},
        "assembly_steps": [
            {"instance_id": dock, "title": "Route cable", "do": "Lay the unplugged cable in the open top channel.",
             "avoid": "Stop if the cable pinches or the puck sits proud."},
            {"instance_id": lower, "title": "Lower dial", "do": "Dry-fit one knob in the lower recess, pointer up."},
            {"instance_id": upper, "title": "Upper dial", "do": "Dry-fit the second knob in the upper recess."},
        ],
    }
    for name, data in (("parts", parts), ("settings", settings)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote preparation example to {out}. Verify all dimensions, pauses and assembly before use.")


if __name__ == "__main__":
    main()
