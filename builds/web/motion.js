import {Renderer, bounds, camera} from './renderer.js';

// Apply the solver pose to the original world mesh, never to the previous frame.
function transform(frame, [x,y,z]) {
  return frame.transform_mm.map(([a,b,c,t]) => a*x + b*y + c*z + t);
}

function frameBounds(frame, box) {
  const corners = Array.from({length:8}, (_,i) =>
    transform(frame, [box[i&1][0], box[i>>1&1][1], box[i>>2][2]]));
  return [Math.min,Math.max].map(fn => [0,1,2].map(i => fn(...corners.map(p => p[i]))));
}

export function mount(container, snapshot, calculate) {
  container.innerHTML = `
    <style>
      #motionDialog .motion-grid {display:grid;grid-template-columns:minmax(230px,1fr) minmax(0,2fr);gap:22px;overflow-wrap:anywhere}
      #motionDialog .motion-grid p {margin:6px 0 12px}
      #motionDialog .motion-grid select, #motionDialog .motion-grid input {margin:3px 0 10px;width:100%}
      #motionDialog .motion-grid fieldset {margin:0;padding:0;border:0;min-width:0}
      #motionDialog .motion-pair {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
      #motionDialog .pane {height:clamp(195px,34vh,340px);background:#eff3f1;border-radius:10px}
      #motionDialog .pane canvas {margin:0;border:0;cursor:grab}
      #motionDialog .pane canvas:nth-child(2) {pointer-events:auto}
      #motionDialog output {font-variant-numeric:tabular-nums;font-weight:600;display:block;margin-top:10px}
      #motionDialog .motion-grid [data-warning] {color:#9a441e}
      #motionDialog .motion-grid button {min-height:40px}
      #motionDialog .motion-grid .primary {width:100%}
      @media(max-width:700px) {
        #motionDialog .motion-grid {grid-template-columns:minmax(0,1fr);gap:12px}
      }
    </style>
    <div class="motion-grid">
      <form>
        <label>Joint<select name="joint" required></select></label>
        <p class="limits"></p>
        <label>Mode<select name="mode"><option value="sweep">Sweep</option><option value="dynamic">Dynamics</option></select></label>
        <label class="travel">Travel (<span></span>)<input name="target" type="number" step="any" required></label>
        <fieldset disabled hidden>
          <div class="motion-pair">
            <label>Mass (kg)<input name="mass_kg" type="number" min="0" step="any" required></label>
            <label>Inertia (kg·m²)<input name="inertia_kg_m2" type="number" min="0" step="any" required></label>
          </div>
          <div class="motion-pair">
            <label>Gravity ↓ (m/s²)<input name="gravity_m_s2" type="number" step="any" required value="9.81"></label>
            <label>Push (<span></span>)<input name="push" type="number" step="any" required value="0"></label>
          </div>
          <div class="motion-pair">
            <label>Timestep (s)<input name="timestep_s" type="number" min="0" step="any" required value="0.0005"></label>
            <label>Duration (s)<input name="duration_s" type="number" min="0" step="any" required value="0.1"></label>
          </div>
          <label>Box contact<select name="contact"><option value="report_only">Report only · no response</option>
            <option value="frictionless">Frictionless response</option></select></label>
          <p>Starts at rest. Use inertia about the box centre and a constant push along the joint.</p>
        </fieldset>
        <button class="primary">Run sweep</button>
      </form>
      <div>
        <div class="pane"><canvas></canvas><canvas aria-label="Motion preview"></canvas><canvas></canvas></div>
        <output></output>
        <div class="row">
          <button class="outline" type="button" disabled>Play</button>
          <input type="range" min="0" value="0" aria-label="Motion frame" disabled>
          <button type="button" disabled>Reset</button>
        </div>
        <p class="contacts"></p>
        <p class="run-status" role="status"></p>
        <small>Drag to orbit. Only the child moves. Contact boxes fill holes and recesses; sampled frames can miss collisions. This does not check printability or safety.</small>
      </div>
    </div>`;
  const find = selector => container.querySelector(selector);
  const form = find('form'), fields = form.elements, run = find('.primary');
  const [play, reset] = container.querySelectorAll('.row button');
  const scrub = find('[type=range]'), status = find('.run-status');
  const [floor,canvas,overlay] = container.querySelectorAll('canvas');
  const renderer = new Renderer(canvas,floor,overlay), view = camera();
  let scene, result, box, animation, generation = 0;

  function draw() {
    if (!scene || !canvas.clientWidth) return;
    const frame = result?.frames[scrub.valueAsNumber];
    let instances = scene.instances;
    if (frame) {
      const hits = Object.entries(frame.contacts_mm);
      instances = instances.map(body => body.id !== result.child ? body : {...body,
        color:hits.length ? '#DF643A' : '#189689', bounds_mm:frameBounds(frame,body.bounds_mm),
        vertices:body.vertices.map(p => transform(frame,p))});
      const time = frame.time_s === null ? '' : ` · ${frame.time_s.toFixed(4)} s`;
      find('output').textContent = `${result.child} · ${frame.position.toFixed(2)} ${result.unit}${time}`;
      find('.contacts').toggleAttribute('data-warning', !!hits.length);
      find('.contacts').textContent = hits.length ? 'Box overlap · ' +
        hits.map(([id,mm]) => `${id}: ${mm.toFixed(2)} mm`).join(', ') : 'No box contact at this frame';
    }
    renderer.set(instances);
    renderer.draw(view,box,result?.anchor_mm);
  }
  new ResizeObserver(draw).observe(canvas);
  canvas.onpointerdown = e => {
    canvas.setPointerCapture(e.pointerId);
    const {yaw,pitch} = view;
    canvas.onpointermove = move => {
      view.yaw = yaw + (move.clientX-e.clientX)*.01;
      view.pitch = Math.max(-1.57,Math.min(1.57,pitch + (move.clientY-e.clientY)*.01));
      renderer.draw(view,box,result?.anchor_mm);
    };
  };
  canvas.onlostpointercapture = () => canvas.onpointermove = null;

  function pause() {
    cancelAnimationFrame(animation);
    animation = null;
    play.textContent = 'Play';
  }
  container.closest('dialog').addEventListener('close',pause);
  play.onclick = () => {
    if (animation) return pause();
    play.textContent = 'Pause';
    const end = Number(scrub.max), start = scrub.valueAsNumber === end ? 0 : scrub.valueAsNumber;
    const since = performance.now();
    function tick(now) {
      const next = Math.min(end,start + Math.floor(end*Math.max(0,now-since)/3000));
      if (next !== scrub.valueAsNumber) {
        scrub.value = next;
        draw();
      }
      if (next === end) pause();
      else animation = requestAnimationFrame(tick);
    }
    animation = requestAnimationFrame(tick);
  };
  scrub.oninput = () => { pause(); draw(); };
  reset.onclick = () => { scrub.value = 0; scrub.oninput(); };

  function clear(message) {
    generation++;
    pause();
    result = null;
    run.disabled = !fields.joint.value;
    play.disabled = reset.disabled = scrub.disabled = true;
    scrub.value = 0;
    find('output').textContent = find('.contacts').textContent = '';
    status.textContent = message;
    status.removeAttribute('data-warning');
    box = bounds(scene.instances);
    draw();
  }

  function jointChanged() {
    const joint = scene.design.joints?.[fields.joint.value];
    if (!joint) {
      find('.limits').textContent = 'No moving joint. Add a hinge or slider to this design.';
      return;
    }
    const hinge = joint.kind === 'hinge', unit = hinge ? 'deg' : 'mm';
    const [lo,hi] = joint.limits;
    find('.limits').textContent = `${joint.parent} → ${joint.child} · ${lo} to ${hi} ${unit}`;
    find('.travel span').textContent = unit;
    find('fieldset span').textContent = hinge ? 'N·m' : 'N';
    Object.assign(fields.target, {min:lo,max:hi,value:hi || lo});
  }
  function changed() {
    scene = snapshot()?.scene;
    if (!scene) return;
    const previous = fields.joint.value;
    fields.joint.replaceChildren();
    for (const [name,joint] of Object.entries(scene.design.joints || {})) {
      if (joint.kind !== 'fixed') fields.joint.add(new Option(`${name} · ${joint.kind}`, name, false, name === previous));
    }
    jointChanged();
    clear(result || status.textContent ? 'Out of date · Run again for this design.' : '');
  }
  document.addEventListener('panda:change',changed);
  changed();

  form.oninput = event => {
    if (event.target === fields.joint) jointChanged();
    const dynamic = fields.mode.value === 'dynamic';
    find('fieldset').disabled = find('fieldset').hidden = !dynamic;
    fields.target.disabled = find('.travel').hidden = dynamic;
    run.textContent = dynamic ? 'Run dynamics' : 'Run sweep';
    if (result || status.textContent) clear('Out of date · Run again with these settings.');
  };
  form.onsubmit = async event => {
    event.preventDefault();
    clear('Calculating…');
    const ticket = generation;
    const {base_revision, draft_id, edits} = snapshot();
    const revision = edits.length || !base_revision ? `Draft ${draft_id.slice(0,8)}` : `Revision ${base_revision.slice(0,8)}`;
    run.disabled = true;
    const options = Object.fromEntries(new FormData(form));
    for (const key of Object.keys(options)) {
      if (fields[key].type === 'number') options[key] = Number(options[key]);
    }
    try {
      const next = await calculate(options);
      if (ticket !== generation) return;
      const child = scene.instances.find(body => body.id === next.child);
      const sweep = next.frames.map(frame => ({bounds_mm:frameBounds(frame,child.bounds_mm)}));
      box = bounds([...scene.instances,...sweep]);
      result = next;
      scrub.max = result.frames.length-1;
      play.disabled = reset.disabled = scrub.disabled = false;
      const count = result.frames.filter(frame => Object.keys(frame.contacts_mm).length).length;
      const conv = result.convergence;
      const detail = conv ? ` · Step refinement changed travel by up to ${conv.max_delta.toPrecision(3)} ${result.unit}` : '';
      const warning = result.state === 'inconclusive';
      status.toggleAttribute('data-warning',warning);
      status.textContent = `${warning ? 'Inconclusive · Reduce the timestep. ' : ''}${revision} · ${result.solver}${detail} · Box contacts in ${count}/${result.frames.length} frames · 3 s replay`;
      draw();
    } catch (err) {
      if (ticket !== generation) return;
      clear(err.error || err.message);
      status.setAttribute('data-warning','');
    } finally {
      if (ticket === generation) run.disabled = false;
    }
  };
}
