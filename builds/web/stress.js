// Fields are per surface triangle, on the undeformed beam in its local frame.
const format = value => value.toPrecision(3);

function showMap(panel, {surface, options}, stress) {
  const svg = panel.querySelector('svg'), probe = panel.querySelector('output');
  const {vertices_mm: points, faces, displacement_mm, axial_mpa} = surface;
  const length = Math.max(...points.map(p => p[0])), top = Math.max(...points.map(p => p[2]));
  const values = stress ? axial_mpa : displacement_mm;
  const peak = Math.max(...values.map(Math.abs)), unit = stress ? 'MPa' : 'mm';
  const colors = stress ? ['#2455a1','#f7f6e8','#ba391a'] : ['#17376c','#008d91','#ffbb34'];
  panel.querySelector('.scale').style.background = `linear-gradient(to right,${colors.join(',')})`;
  panel.querySelector('.low').textContent = stress ? `−${format(peak)} MPa` : '0 mm';
  panel.querySelector('.high').textContent = `${format(peak)} ${unit}`;
  panel.querySelector('.ends').textContent = `Clamp ${options.fixed_face} → ${format(length)} mm → Load ${options.loaded_face}`;
  svg.setAttribute('aria-label', stress ? 'Axial stress (MPa), negative is compression' : 'Displacement magnitude (mm)');
  const half = top + Math.max(...points.map(p => p[1]))/2 + length*.02;
  svg.setAttribute('viewBox', `${-.065*length} ${-half} ${1.13*length} ${2*half}`);
  svg.replaceChildren();
  // The supported shapes are convex. Only the top, near side and tip face us.
  const visible = [];
  faces.forEach((indices, i) => {
    const triangle = indices.map(k => points[k]);
    const end = triangle.every(p => p[0] === triangle[0][0]);
    const horizontal = triangle.every(p => p[2] === triangle[0][2]);
    if (end && triangle[0][0] !== length) return;
    if (horizontal && triangle[0][2] !== top) return;
    if (!end && !horizontal && triangle[0][1] > 0) return;
    const t = stress ? (1 + values[i]/peak)/2 : values[i]/peak;
    const j = t < .5 ? 0 : 1;
    const color = `color-mix(in srgb,${colors[j]},${colors[j+1]} ${(2*t-j)*100}%)`;
    const polygon = document.createElementNS(svg.namespaceURI, 'polygon');
    polygon.setAttribute('points', triangle.map(([x,y,z]) => `${x+.45*y},${-z-.5*y}`).join(' '));
    polygon.setAttribute('fill', color);
    polygon.setAttribute('stroke', color);
    svg.append(polygon);
    visible.push({polygon, i, x:triangle.reduce((sum,p) => sum+p[0],0)/3});
  });
  visible.sort((a,b) => a.x-b.x);
  let active = -1;
  function inspect(index) {
    visible[active]?.polygon.classList.remove('picked');
    active = index;
    const {polygon, i, x} = visible[index];
    polygon.classList.add('picked');
    probe.textContent = `${format(x)} mm from clamp · ${format(axial_mpa[i])} MPa · ${format(displacement_mm[i])} mm`;
  }
  visible.forEach(({polygon}, i) => {
    polygon.onpointerenter = polygon.onclick = () => inspect(i);
  });
  svg.onkeydown = event => {
    if (!['ArrowRight','ArrowLeft'].includes(event.key)) return;
    event.preventDefault();
    inspect(Math.max(0, Math.min(visible.length-1, active + (event.key === 'ArrowRight' ? 1 : -1))));
  };
  probe.textContent = 'Tap a triangle or use ← → on the map.';
}

export function mount(container, snapshot, calculate) {
  container.classList.add('stress-panel');
  container.innerHTML = `
    <style>
      .stress-panel {font-variant-numeric:tabular-nums; overflow-wrap:anywhere}
      .stress-panel a {color:var(--accent); white-space:nowrap}
      .stress-panel form {display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; align-items:end}
      .stress-panel :is(select,input) {margin:4px 0 0; height:39px}
      .stress-panel [role=status] {color:#8a4519}
      .stress-panel .summary {font-size:16px; margin-top:14px; font-weight:600}
      .stress-panel .limits {margin:6px 0 12px}
      .stress-panel .plot {background:#f2f6f6; border-radius:12px; padding:12px; text-align:center; font-size:12px}
      .stress-panel [aria-pressed=true] {background:white; box-shadow:var(--shadow); color:var(--accent)}
      .stress-panel svg {display:block; width:100%; max-height:168px; margin:6px 0; cursor:crosshair}
      .stress-panel polygon {vector-effect:non-scaling-stroke; stroke-width:.7}
      .stress-panel .picked {stroke:#191f24; stroke-width:2}
      .stress-panel .scale {height:9px; flex:1; border-radius:3px}
      .stress-panel output {display:block; margin-top:8px}
      @media(max-width:650px) {
        .stress-panel form {grid-template-columns:repeat(2,minmax(0,1fr))}
        .stress-panel .plot {padding:8px}
      }
    </style>
    <p>Rectangular beam or symmetric width taper. Select end faces and force in world axes.
      <a href="?project=beam" target="_blank" rel="noopener">Open beam example</a></p>
    <form>
      <label>Solid instance<select name="instance" required></select></label>
      <label>Clamped face<select name="fixed_face"></select></label>
      <label>Loaded face<select name="loaded_face"></select></label>
      <label>Force direction<select name="direction"></select></label>
      <label>Force (N)<input name="force_n" type="number" min="0" step="any" value="0.5" required></label>
      <label>Modulus (MPa)<input name="modulus_mpa" type="number" min="0" step="any" value="2000" required></label>
      <label>Poisson ratio<input name="poisson" type="number" min="0" max="0.45" step="any" value="0.3" required></label>
      <button class="primary">Estimate</button>
    </form>
    <p role="status"></p>
    <div class="result" hidden>
      <div class="summary"></div>
      <p class="limits"></p>
      <div class="plot">
        <button type="button">Axial stress</button>
        <button type="button">Displacement</button>
        <svg role="img" tabindex="0"></svg>
        <div class="ends"></div>
        <div class="row"><span class="low"></span><span class="scale"></span><span class="high"></span></div>
        <output></output>
      </div>
      <p class="quality"></p>
    </div>`;
  const find = selector => container.querySelector(selector);
  const form = find('form'), select = form.elements.instance;
  const status = find('[role=status]'), result = find('.result'), submit = find('.primary');
  const [axial, displacement] = container.querySelectorAll('.plot button');
  for (const [name, value] of Object.entries({fixed_face:'-X', loaded_face:'+X', direction:'-Z'})) {
    for (const face of ['-X','+X','-Y','+Y','-Z','+Z']) form.elements[name].add(new Option(face,face));
    form.elements[name].value = value;
  }
  let generation = 0;
  function invalidate() {
    generation++;
    if (!result.hidden || submit.disabled || status.textContent) status.textContent = 'Out of date. Estimate again for these inputs.';
    result.hidden = true;
    find('svg').replaceChildren();
  }
  function refresh() {
    invalidate();
    const state = snapshot(), selected = select.value || state?.selection?.instance;
    select.replaceChildren();
    for (const {id} of state?.scene?.instances || []) select.add(new Option(id,id));
    if (selected) select.value = selected;
  }
  refresh();
  document.addEventListener('panda:change', refresh);
  form.oninput = invalidate;
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    invalidate();
    const current = generation;
    const options = Object.fromEntries(new FormData(form));
    for (const input of form.querySelectorAll('input')) options[input.name] = input.valueAsNumber;
    submit.disabled = true;
    status.textContent = 'Solving and refining…';
    try {
      const data = await calculate(options);
      if (generation !== current) return;
      const switchMap = stress => {
        axial.setAttribute('aria-pressed', stress);
        displacement.setAttribute('aria-pressed', !stress);
        showMap(result, data, stress);
      };
      axial.onclick = () => switchMap(true);
      displacement.onclick = () => switchMap(false);
      switchMap(true);
      find('.summary').textContent = `Tip deflection ${format(data.deflection_mm)} mm · Midspan outer fiber ${format(data.midspan_mpa)} MPa`;
      find('.quality').textContent = `${data.elements.join(' → ')} tetrahedra · Refinement change ${format(100*data.refinement_change)}% · Reaction error ${format(100*data.reaction_error)}%`;
      find('.limits').textContent = data.assumptions + ' Clamp-edge peaks are mesh sensitive.';
      status.textContent = '';
      result.hidden = false;
    } catch (e) {
      if (generation === current) status.textContent = e.error || e.message;
    } finally {
      submit.disabled = false;
    }
  };
}
