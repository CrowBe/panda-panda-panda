// Translate the preview only. A pose must never become an edit, measurement or export.
function exploded(instances, frames, placed) {
  return instances.map(body => {
    if (placed.has(body.id)) return body;
    const {offset_mm} = frames[body.id];
    const move = point => point.map((v,i) => v + offset_mm[i]);
    return {...body, bounds_mm:body.bounds_mm.map(move), vertices:body.vertices.map(move)};
  });
}

export function assemblyPanel({$, add, button, title, run, fetchKit, showPose, download}) {
  let kit, instances, stale = false;
  const status = $('kitStatus'), poses = $('poses'), materials = $('materials');
  const whole = $('whole'), explode = $('explode'), steps = $('steps');
  const parts = $('parts'), stock = $('stock'), cuts = $('cutList');

  function pose(index) {
    whole.setAttribute('aria-pressed', index === undefined);
    explode.setAttribute('aria-pressed', index === -1);
    steps.querySelectorAll('button').forEach((node,i) => node.setAttribute('aria-pressed', index === i));
    if (index === undefined) return showPose(null);
    const placed = new Set(kit.steps.slice(0,index+1).map(s => s.instance));
    const instance = kit.steps[index]?.instance;
    showPose({instances:exploded(instances,kit.frames,placed), instance,
      hint:instance ? `Step ${index+1} · ${title(instance)}` : 'Exploded view · Drag to orbit'});
  }
  whole.onclick = () => pose();
  explode.onclick = () => pose(-1);

  function checklist() {
    parts.replaceChildren();
    add(parts,'h2','Parts');
    for (const [name,part] of Object.entries(kit.parts)) {
      add(parts,'p',`${part.required} × ${title(name)}`);
    }
    const list = add(parts,'details');
    add(list,'summary','Count printed copies');
    const result = add(list,'p','Tick the copies you have printed for this design.');
    result.role = 'status';
    for (const {id} of instances) {
      const label = add(list,'label');
      const input = add(label,'input');
      input.type='checkbox'; input.value=id;
      label.append(`Printed ${id}`);
      input.onchange = () => {
        const missing = Array.from(list.querySelectorAll('input:not(:checked)'), el => el.value);
        result.textContent = missing.length ? `Missing: ${missing.join(', ')}` : 'All copies counted';
      };
    }
  }

  function hardware(items) {
    stock.replaceChildren();
    stock.hidden = !Object.keys(items).length;
    if (stock.hidden) return;
    add(stock,'h2','Hardware');
    for (const [key,h] of Object.entries(items)) {
      add(stock,'p',`${h.required} × ${key}`);
      add(stock,'div',`On hand: ${h.on_hand ?? '?'} · Pending: ${h.pending ?? '?'}`);
      add(stock,'div',`Missing today: ${h.missing_today ?? '?'} · Buy: ${h.buy ?? '?'}`);
      if (h.buy === null) add(stock,'p','Confirm unknown counts before buying.');
    }
    add(stock,'p','Match the hardware ID in your local inventory. Check size, length and fit separately.');
    button(stock,'Compare local inventory',() => run('Reading…',async () => {
      hardware((await fetchKit(true)).hardware);
    }),'outline');
  }

  function patterns() {
    cuts.replaceChildren();
    add(cuts,'h2','Hand build');
    if (kit.unsupported) {
      add(cuts,'p',kit.unsupported);
      add(cuts,'a','Open shelf example').href='?project=shelf';
      return;
    }
    add(cuts,'p','Tools: '+kit.tools.join(', ')+'.');
    add(cuts,'strong','Cut list · flat stock');
    for (const [key,part] of Object.entries(kit.cut_list)) {
      add(cuts,'p',`${kit.parts[key].required} × ${title(key)} · ${part.size_mm.join(' × ')} mm`);
      if (part.holes_mm.length) {
        const detail = add(cuts,'details');
        add(detail,'summary',`Drill ${part.holes_mm.length} holes`);
        add(detail,'p','From bottom left: X, Y and diameter (mm)');
        add(detail,'div',part.holes_mm.map(([x,y,d])=>`${x}, ${y} · Ø${d}`).join('\n'));
      }
    }
    const kerf = kit.kerf_mm;
    add(cuts,'p',kerf === null ? 'Measure blade kerf. Offset by half the kerf on the waste side.' :
      `Allow ${kerf} mm kerf between pieces. Place the blade centre ${kerf/2} mm outside each finished edge.`);
    add(cuts,'p','Print A4 at 100%. Check the 50 mm mark, join the tiles and trace each copy. Cut, sand and dry-fit before fastening.');
    button(cuts,'Download patterns',() => download('patterns','-patterns.pdf'),'primary');
  }

  function update() {
    run('Building…',async () => {
      const next = await fetchKit(false);
      kit = next; stale = false;
      status.textContent = `${$('status').classList.contains('dirty') ? 'Draft' : $('revision').textContent} · Select a step to see it on the model. Check fit before assembly.`;
      steps.replaceChildren();
      if (!kit.steps.length) add(steps,'p','Closed joints need a separately reviewed sequence.');
      kit.steps.forEach(({instance,action},i) => {
        const step = button(steps,`Step ${i+1} · ${title(instance)}`,() => pose(i));
        const {at,rotate} = kit.frames[instance];
        add(steps,'p',action);
        add(steps,'small',`XYZ ${at.join(', ')} mm · Rotation ${rotate.join('°, ')}°`);
        step.setAttribute('aria-controls','model');
      });
      pose(); checklist(); hardware(kit.hardware); patterns();
      poses.hidden = materials.hidden = false;
    });
  }
  $('updateKit').onclick = update;
  return {
    changed(scene) {
      instances = scene.instances;
      stale ||= !!kit;
      kit = null;
      poses.hidden = materials.hidden = true;
      status.textContent = stale ? 'Out of date · Update the steps, quantities and cut list for this design.' : '';
    },
    open() {
      if (!stale && !kit) update();
      else pose();
    },
  };
}
