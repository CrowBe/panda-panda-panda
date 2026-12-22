"""Assembly and flat stock instructions for a built native Scene (millimetres)."""

from collections import Counter
from graphlib import CycleError, TopologicalSorter
from io import BytesIO
from math import ceil, dist, hypot

from cad_lib.features import _transform
from scripts.bambu_measurements import ISO_FASTENERS


def _shopping(required, stock):
    result = {}
    for key, count in required.items():
        matches = [p for p in stock.get('parts', []) if (p.get('catalog_id') or p['id']) == key]

        def total(status):
            quantities = [p.get('qty') for p in matches if p['status'] == status]
            if not matches or any(type(q) is not int or q < 0 for q in quantities):
                return None
            return sum(quantities)

        on_hand, pending = total('on_hand'), total('ordered')
        missing = None if on_hand is None else max(0, count - on_hand)
        buy = None if missing is None or pending is None else max(0, missing - pending)
        result[key] = dict(required=count, on_hand=on_hand, pending=pending, missing_today=missing, buy=buy)
    return result


def _panel(features, mm):
    """Only flatten one straight extrusion, optionally drilled through from Z=0."""
    base, *cuts = features
    if base['op'] != 'extrude' or base.get('repeat') or base.get('mirror'):
        return None
    profile = base['profile']
    outline = None
    if profile['type'] == 'rect' and not mm(profile.get('radius', 0)):
        w, h = mm(profile['width']), mm(profile['depth'])
    elif profile['type'] == 'polygon' and not cuts:
        points = [list(map(mm, p)) for p in profile['points']]
        xs, ys = zip(*points)
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        outline = [[x - min(xs), y - min(ys)] for x, y in points]
    else:
        return None
    thickness = mm(base['height'])
    holes = []
    for f in cuts:
        if (f['op'] != 'fastener' or f.get('kind', 'clearance') != 'clearance'
                or f.get('mirror') == 'XY' or any(f.get('rotate', [])) or any(base.get('rotate', []))
                or any(map(mm, base.get('at', []))) or mm(f['depth']) < thickness):
            return None
        diameter = ISO_FASTENERS[f['size'].upper()]['clearance_medium_mm']
        repeat = f.get('repeat') or {}
        for i in range(repeat.get('count', 1)):
            x, y, z = [mm(a) + i * mm(b) for a, b in zip(f.get('at', [0]*3), repeat.get('step', [0]*3))]
            if z or 2 * abs(x) + diameter >= w or 2 * abs(y) + diameter >= h:
                return None
            holes.append([x + w/2, y + h/2, diameter])
            if f.get('mirror'):
                if f['mirror'] == 'YZ':
                    x = -x
                else:
                    y = -y
                holes.append([x + w/2, y + h/2, diameter])
    for i, (x, y, d) in enumerate(holes):
        if any(hypot(x-u, y-v) <= (d+other)/2 for u, v, other in holes[:i]):
            return None
    return dict(size_mm=[w, h, thickness], outline_mm=outline, holes_mm=sorted(holes))


def instructions(scene, *, plates=None, workshop=None):
    """Use native IDs in plate.instance_ids; absence of evidence isn't a printed copy.

    workshop is a local bambu_context.snapshot. Return counts, not ledger entries.
    Offsets are display-only translations of the existing world-space previews.
    """
    design = scene.design
    if not scene.bodies:
        raise ValueError('Add parts before making instructions.')

    def mm(value):
        return scene.dimensions[value] if isinstance(value, str) else value

    printed = {name for plate in plates or [] for name in plate['instance_ids']}
    if printed - scene.bodies.keys():
        raise ValueError('Plate contains an unknown instance.')
    copies = Counter(scene.bodies[name].part for name in printed)
    parts, cuts, required = {}, {}, Counter()
    for part, count in Counter(b.part for b in scene.bodies.values()).items():
        parts[part] = dict(required=count, printed=copies[part] if plates is not None else None,
                           missing=count - copies[part] if plates is not None else None)
        features = design['parts'][part]['features']
        cuts[part] = _panel(features, mm)
        for f in features:
            n = count * (f.get('repeat') or {}).get('count', 1) * (2 if f.get('mirror') else 1)
            if f['op'] == 'fastener':
                kind = f.get('kind', 'clearance')
                suffix = '_' + kind if kind in ('nut', 'insert') else ''
                required[f['size'].upper() + suffix] += n
            elif f['op'] == 'magnet':
                required[f"magnets_{mm(f['diameter']):g}x{mm(f['thickness']):g}"] += n
            elif f['op'] == 'switch':
                required['mx_switch'] += n

    unsupported = ''
    invalid = [key for key, panel in cuts.items() if not panel]
    if invalid:
        unsupported = ('No flat pattern for ' + ', '.join(invalid) +
                       '. Redesign as straight panels and review the new joints separately.')
        cuts = {}
    kerf = scene.dimensions.get('kerf')
    if kerf is not None and kerf < 0:
        raise ValueError('Kerf cannot be negative.')
    tools = ['square', 'saw', 'clamps', 'sandpaper'] if cuts else []
    if any(c['holes_mm'] for c in cuts.values()):
        tools.extend(['drill', 'driver'])

    parents = {name: [] for name in scene.bodies}
    sliders = {}
    for joint in design.get('joints', {}).values():
        parents[joint['child']].append(joint['parent'])
        if joint['kind'] == 'slider':
            sliders[joint['child']] = joint
    try:
        order = list(TopologicalSorter(parents).static_order())
    except CycleError:
        order = []  # Closed mechanisms need a user-reviewed sequence.
    bounds = [b.mesh.bounds for b in scene.bodies.values()]
    lo = [min(box[0][i] for box in bounds) for i in range(3)]
    hi = [max(box[1][i] for box in bounds) for i in range(3)]
    spread = dist(lo, hi) * .35
    frames = {}
    for name, body in scene.bodies.items():
        pose = design['instances'][name]
        center = body.mesh.bounds.mean(axis=0)
        direction = [v - (a+b)/2 for v, a, b in zip(center, lo, hi)]
        if name in sliders:
            slider = sliders[name]
            sign = 1 if slider['limits'][1] > 0 else -1
            parent = design['instances'][slider['parent']]
            rotation = _transform([0]*3, parent.get('rotate', [0]*3))[:3, :3]
            direction = sign * (rotation @ slider.get('axis', [0, 0, 1]))
        scale = spread / (hypot(*direction) or 1)
        frames[name] = dict(at=list(map(mm, pose.get('at', [0]*3))), rotate=pose.get('rotate', [0]*3),
                            offset_mm=[float(v * scale) for v in direction])
    steps = []
    for name in order:
        part = scene.bodies[name].part
        action = f'Position {name} ({part}) at the highlighted location.'
        if parents[name]:
            action = f'Dry-fit {name} to {", ".join(parents[name])}.'
        elif cuts and len(scene.bodies) > 1:
            left, front, _ = scene.bodies[name].mesh.bounds[0] - lo
            action += f' Set the edges {left:g} mm from assembly left and {front:g} mm from the front.'
        if name in sliders:
            action += ' Slide along the joint axis and check free travel.'
        if cuts.get(part, {}).get('holes_mm'):
            action += (' Clamp square, transfer hole centres to the mating stock and drill pilots.'
                       ' Confirm screw length and fit before fastening.')
        steps.append(dict(instance=name, action=action))
    return dict(parts=parts, missing_instances=sorted(scene.bodies.keys() - printed) if plates is not None else None,
                hardware=_shopping(required, (workshop or {}).get('hardware', {})),
                cut_list=cuts, unsupported=unsupported, kerf_mm=kerf, tools=tools, frames=frames, steps=steps)


def patterns_pdf(scene, revision):
    """One reusable A4 template per part, tiled from the lower left at true size."""
    kit = instructions(scene)
    if kit['unsupported']:
        raise ValueError(kit['unsupported'])
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        raise ValueError('Install requirements-builds.txt to download patterns.') from exc
    buf = BytesIO()
    pdf = Canvas(buf, pagesize=A4, pageCompression=0)
    tw, th = 170, 220
    kerf = kit['kerf_mm']
    allowance = 'Measure kerf' if kerf is None else f'Blade centre {kerf/2:g} mm outside line'
    pages = 0
    for part, panel in kit['cut_list'].items():
        w, h, t = panel['size_mm']
        cols, rows = ceil(w/tw), ceil(h/th)
        pages += cols * rows
        if pages > 512:
            raise ValueError('More than 512 sheets. Split into smaller designs before printing.')
        for row in range(rows):
            for col in range(cols):
                pdf.scale(mm, mm)
                pdf.setLineWidth(.2)
                pdf.setFont('Helvetica-Bold', 4)
                pdf.drawString(20, 278, f"{part}  /  cut {kit['parts'][part]['required']}")
                pdf.setFont('Helvetica', 3.5)
                pdf.drawString(20, 271, f'{w:g} x {h:g} x {t:g} mm  |  {allowance}. Keep waste outside.')
                pdf.drawString(20, 264, f'Column {col+1}/{cols} from left, row {row+1}/{rows} from bottom.'
                                        ' Trim dashed borders and butt together.')
                pdf.drawString(20, 257, f'Panda Builds  /  {revision}')
                pdf.line(20, 20, 70, 20)
                for x in (20, 70):
                    pdf.line(x, 18, x, 22)
                pdf.drawString(75, 19, '50 mm  /  Print at 100% and measure before cutting.')
                pdf.translate(20, 30)
                pdf.setDash(2, 2)
                pdf.rect(0, 0, tw, th)
                pdf.setDash()
                clip = pdf.beginPath()
                clip.rect(-1, -1, tw+2, th+2)
                pdf.clipPath(clip, stroke=0)
                pdf.translate(-col*tw, -row*th)
                pdf.setLineWidth(.35)
                if panel['outline_mm']:
                    outline = pdf.beginPath()
                    outline.moveTo(*panel['outline_mm'][0])
                    for point in panel['outline_mm'][1:]:
                        outline.lineTo(*point)
                    outline.close()
                    pdf.drawPath(outline)
                else:
                    pdf.rect(0, 0, w, h)
                for x, y, diameter in panel['holes_mm']:
                    pdf.circle(x, y, diameter/2)
                    pdf.line(x-1, y, x+1, y)
                    pdf.line(x, y-1, x, y+1)
                    pdf.drawCentredString(x, y + diameter/2 + 2, f'{diameter:g} mm')
                pdf.showPage()
    pdf.save()
    return buf.getvalue()
