import {Renderer, bounds, camera} from './renderer.js';
import {assemblyPanel} from './assembly.js';
import {mount as motion} from './motion.js';
import {mount as stress} from './stress.js';

const $ = id => document.getElementById(id);
const all = selector => document.querySelectorAll(selector);
const title = s => s[0].toUpperCase() + s.slice(1).replaceAll('_',' ');
const mm = n => +n.toFixed(3);
const icons = {
  down:'M6 9l6 6 6-6', arrow:'M9 6l6 6-6 6', minus:'M5 12h14', plus:'M5 12h14M12 5v14',
  undo:'M8 4L3 9l5 5M3 9h11a6 6 0 010 12h-2', redo:'M16 4l5 5-5 5M21 9H10a6 6 0 000 12h2',
  history:'M3 4v6h6M3 10a9 9 0 119 11 9 9 0 01-8-5M12 7v5l3 2',
  save:'M4 3h12l5 5v13H3V3h1M7 3v6h9V3M7 21v-8h10v8', download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  select:'M4 3l6 18 3-8 8-3z', circle:'M20 14C26 2 8 0 4 9c-5 11 12 15 16 8M6 16l-2 6-2-4',
  ruler:'M2 15L15 2l7 7L9 22zM6 11l3 3m0-6 2 2m1-5 3 3',
  sketch:'M4 15L16 3l5 5L9 20l-6 1zM13 6l5 5M4 15l5 5',
  section:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M2 11l10 6 10-6',
  cube:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10', fit:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  sliders:'M3 7h4m5 0h9M3 17h9m5 0h4M7 7a2.5 2.5 0 105 0 2.5 2.5 0 10-5 0M12 17a2.5 2.5 0 105 0 2.5 2.5 0 10-5 0',
  check:'M12 2l9 4v6q-1 7-9 10-8-3-9-10V6zM8 12l3 3 5-6', chat:'M3 4h18v13H9l-6 4zM8 9h8m-8 4h4',
  lock:'M5 10h14v11H5zM8 10V7a4 4 0 018 0v3', link:'M9 15l6-6m-3-3 2-2a4 4 0 016 6l-3 3m-5 5-2 2a4 4 0 01-6-6l3-3',
};
function icon(name, node = document.createElement('i')) {
  node.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]}"/></svg>`;
  return node;
}
all('[data-icon]').forEach(node => icon(node.dataset.icon,node));
function add(parent, tag, text='', cls='') {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  parent.append(node);
  return node;
}
function button(parent,text,fn,cls) {
  const node = add(parent,'button',text,cls);
  node.onclick = fn;
  return node;
}
function renderer(id) {
  const [ground,canvas,overlay] = all(`#${id} canvas`);
  return new Renderer(canvas,ground,overlay);
}
const model = renderer('after'), before = renderer('before');
const view = camera();
const project = new URLSearchParams(location.search).get('project') || 'organizer';
let head, scene, draftId, comparison, busy, checks, selection={}, pin, sketch;
let pose;
const assembly = assemblyPanel({$,add,button,title,run,download,
  fetchKit:use_inventory => request('instructions',{...payload(),use_inventory}),
  showPose:next => {
    if (!pose && !next) return;
    pose = next;
    if (next) {
      mode('select');
      if (comparison) return compare(null);
    }
    meshes();
  },
});
let past=[], future=[], tool='select', measure=[], region=[];
const expanded = new Set();
function payload(batches=past) {
  return {
    project, base_revision:head.revision_id, request_id:draftId,
    edits:batches.flatMap(batch=>batch.edits), sources:Object.assign({},...batches.map(batch=>batch.sources)),
  };
}
export function snapshot() {
  return head && {...payload(), draft_id:draftId, scene, selection};
}

function message(text='') {
  const dialog = document.querySelector('dialog[open]');
  if (dialog) {
    dialog.querySelector('[role=alert]')?.remove();
    if (text) add(dialog,'p',text).role = 'alert';
  } else {
    $('notice').textContent = text;
    $('notice').hidden = !text;
  }
}
function conflict(text, diff, latest=false) {
  $('conflict').querySelector('p').textContent = text;
  $('conflict').querySelector('pre').textContent = diff;
  $('latest').hidden = !latest;
  $('conflict').showModal();
}
async function request(path, data) {
  const response = await fetch('/api/'+path, data === undefined ? {} : {
    method:'POST', body:data instanceof File ? data : JSON.stringify(data),
    headers:{'Content-Type':data instanceof File ? 'application/octet-stream' : 'application/json'},
  });
  if (!response.ok) throw Object.assign(new Error(response.statusText), await response.json());
  return path.startsWith('export?') ? response.blob() : response.json();
}
const read = revision => request(`project?project=${encodeURIComponent(project)}`+(revision ? `&revision=${revision}` : ''));
export function post(path) { return request(path,payload()); }

function status() {
  const dirty = past.length > 0;
  $('status').textContent = busy || (head?.read_only ? 'Read only' : dirty || !head?.revision_id ? 'Draft' : 'Saved');
  $('status').classList.toggle('dirty',dirty);
  $('save').disabled = !!busy || !dirty || head?.read_only;
  $('undo').disabled = !!busy || !dirty;
  $('redo').disabled = !!busy || !future.length;
}
async function run(label,task) {
  if (busy) return;
  message();
  busy=label; status();
  try { await task(); }
  catch (e) {
    if (e.changes) conflict(e.error, 'Latest → your draft\n'+e.changes.map(c =>
      `${c.path.join('.')}: ${JSON.stringify(c.before)} → ${JSON.stringify(c.after)}`).join('\n'), true);
    else message(e.error || e.message);
    if (scene) inspector();
  } finally { busy=null; status(); }
}
function load(saved) {
  head = scene = saved;
  past=[]; future=[]; selection={};
  $('name').textContent = title(project);
  document.title = `${title(project)} · Panda Builds`;
  $('revision').textContent = `r${saved.history.indexOf(saved.revision_id)+1}`;
  $('history').title = `Revision history · ${saved.revision_id || 'New project'}`;
  changed();
}
function changed() {
  draftId = crypto.randomUUID();
  checks=null; pin=null; measure=[]; region=[]; sketch=null;
  if (selection.instance && !scene.design.instances[selection.instance]) selection={};
  else selection = {instance:selection.instance, feature:feature()?.id};
  $('answer').textContent='';
  $('empty').hidden = !!scene.instances.length;
  $('export').disabled = !scene.instances.length || head.read_only;
  $('motion').disabled = $('stress').disabled = $('export').disabled;
  document.querySelector('[data-panel=assembly]').disabled = $('export').disabled;
  pose = null;
  assembly.changed(scene);
  $('checks').querySelector('div').replaceChildren();
  panel('design');
  inspector();
  compare(past.length && head.instances.length ? head : null);
  document.dispatchEvent(new CustomEvent('panda:change',{detail:snapshot()}));
}
async function transition(next, redo) {
  const proposal = next.length ? await request('preview',payload(next)) : head;
  scene=proposal; past=next; future=redo;
  changed();
}
function preview(edits, sources={}) {
  return run('Building…', async () => {
    if (!Array.isArray(edits) || !edits.length) throw new Error('Expected a list of edit operations.');
    await transition([...past,{edits,sources}],[]);
  });
}
$('undo').onclick = () => run('Undo…',() => transition(past.slice(0,-1),[past.at(-1),...future]));
$('redo').onclick = () => run('Redo…',() => transition([...past,future[0]], future.slice(1)));
$('save').onclick = () => run('Saving…',async () => load(await post('save')));
$('latest').onclick = () => {
  $('conflict').close();
  run('Reading…',async () => compare(await read(), 'Latest'));
};
$('project').onclick = () => $('projects').showModal();
$('history').onclick = () => {
  $('list').replaceChildren();
  head.history.forEach((revision,i) => {
    const row = add($('list'),'div','','row');
    add(row,'code',`r${i+1} · ${revision.slice(0,9)}`).title = revision;
    if (revision === head.revision_id) add(row,'small','Current');
    else {
      button(row,'Compare',() => {
        $('revisions').close();
        run('Reading…',async () => compare(await read(revision),`Revision ${i+1}`));
      });
      button(row,'Restore',() => {
        $('revisions').close();
        run('Restoring…', async () => load(await request('restore',{...payload(),revision})));
      }).disabled = !!past.length;
    }
  });
  $('revisions').showModal();
};
all('[data-close]').forEach(node => node.onclick=()=>node.closest('dialog').close());
for (const [name, mount] of Object.entries({motion, stress})) {
  const dialog = $(name+'Dialog'), container = dialog.querySelector('div');
  $(name).onclick = () => {
    dialog.showModal();
    if (!container.childElementCount) mount(container, snapshot, options => request(name,{...payload(),options}));
  };
}
all('dialog').forEach(d=>d.addEventListener('close',()=>d.querySelector('[role=alert]')?.remove()));
$('export').onclick=()=>$('downloads').showModal();
all('[data-format]').forEach(node => node.onclick=()=>{
  $('downloads').close();
  download(node.dataset.format);
});
function download(format,suffix='.'+format) {
  run('Exporting…',async () => {
    const link=document.createElement('a');
    link.href=URL.createObjectURL(await post('export?format='+format));
    link.download=project+suffix;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  });
}

function panel(id) {
  all('[data-panel]').forEach(button=>{
    const active = button.dataset.panel === id;
    button.setAttribute('aria-pressed',active);
    $(button.dataset.panel).hidden=!active;
  });
  $('askSelection').hidden = id!=='design' || !selection.instance;
  if (id==='assembly') assembly.open();
  else if (pose) {pose=null; meshes();}
  if (id==='checks' && !checks) run('Checking…',async () => {
    const box = $('checks').querySelector('div');
    box.replaceChildren();
    if (!scene.instances.length || head.read_only) return add(box,'p','Open an editable model to run checks.');
    box.textContent = 'Checking each part on the bed…';
    checks = await post('checks');
    box.replaceChildren();
    add(box,'p',`${checks.printer.toUpperCase()} · ${checks.nozzle_mm} mm · ${checks.material.toUpperCase()}. Each part lowered separately. Assembly fit and plate layout not checked.`);
    if (!checks.findings.length) add(box,'strong','No part findings');
    for (const finding of checks.findings) {
      button(box,`${finding.instance} · ${finding.severity}: ${finding.plain}`,()=>{
        select({instance:finding.instance, point:finding.where});
      }).title=finding.message;
    }
  });
}
all('[data-panel]').forEach(node=>node.onclick=()=>panel(node.dataset.panel));
function feature() {
  const part = scene.design.instances[selection.instance]?.part;
  return scene.design.parts[part]?.features.find(f=>f.id===selection.feature);
}
function selectedDimensions() {
  const f = feature();
  const refs = new Set();
  function visit(value) {
    if (typeof value === 'string' && Object.hasOwn(scene.dimensions,value)) refs.add(value);
    if (value && typeof value === 'object') Object.entries(value).forEach(([key,v])=>{
      if (!['id','type','op','mode','asset','text'].includes(key)) visit(v);
    });
  }
  visit(f);
  return Object.fromEntries(Array.from(refs, key=>[key,scene.dimensions[key]]));
}
export function select(hit={}) {
  selection = hit;
  pin=hit.point;
  if (hit.instance) {
    sketch=null;
    expanded.add(hit.instance);
  }
  if (!hit.point) region=[];
  inspector();
  meshes();
}
function inspector() {
  const {design,instances,dimensions} = scene;
  const [lo,hi] = bounds(instances);
  $('size').textContent = instances.length ? hi.map((v,i)=>mm(v-lo[i])).join(' × ')+' mm' : '';
  $('count').textContent = instances.length;
  $('tree').replaceChildren();
  for (const {id,part,color} of instances) {
    const row=add($('tree'),'div','','row');
    const open=expanded.has(id);
    const toggle=button(row,'',()=>{open ? expanded.delete(id) : expanded.add(id); inspector();});
    toggle.append(icon(open?'down':'arrow'));
    toggle.setAttribute('aria-label',title(id)+' features');
    toggle.setAttribute('aria-expanded',open);
    const pick=button(row,'',()=>select({instance:id}),'part');
    pick.style.setProperty('--swatch',color);
    pick.append(icon('cube'));
    add(pick,'span',title(id));
    pick.title=`${part} · ${design.parts[part].features.length} features`;
    pick.setAttribute('aria-pressed',selection.instance===id);
    const swatch=add(row,'input','','color');
    swatch.type='color'; swatch.value=color; swatch.disabled=head.read_only;
    swatch.setAttribute('aria-label',`${title(part)} color`);
    swatch.onchange=()=>preview([{op:'set_color',part,color:swatch.value}]);
    if (open) for (const f of design.parts[part].features) {
      const child=button($('tree'),title(f.id),()=>select({instance:id,feature:f.id}),'feature');
      child.title=f.mode || f.op;
      child.setAttribute('aria-pressed',selection.instance===id && selection.feature===f.id);
    }
  }
  const target = [selection.instance,selection.feature].filter(Boolean).map(title).join(' / ');
  $('target').textContent = sketch ? `${sketch.plane} sketch` : target || 'No geometry selected';
  $('askSelection').hidden = !target || $('design').hidden;
  $('askSelection').querySelector('span').textContent = `Ask about ${target}`;
  const refs=selectedDimensions();
  $('dims').replaceChildren();
  for (const [name,value] of Object.entries(dimensions)) {
    const spec=design.dimensions[name], derived=typeof spec==='object';
    const locked=head.read_only || design.protected?.includes(name);
    const row=add($('dims'),'label','',Object.hasOwn(refs,name)?'active':'');
    const handle=add(row,'span',title(name));
    const field=add(row,'span','','value');
    const input=add(field,'input');
    field.append('mm');
    input.type='number'; input.step='any'; input.value=value;
    input.setAttribute('aria-label',title(name));
    if (derived || locked) {
      input.disabled=true;
      handle.append(icon(derived?'link':'lock'));
      row.title=derived ? `${spec.ref} + ${spec.offset||0} mm` : 'Protected dimension';
      continue;
    }
    const update = () => {
      const n=input.valueAsNumber;
      if (!Number.isFinite(n) || busy) input.value=value;
      else if (n!==value) preview([{op:'set_dimension',name,value:n}]);
    };
    input.onchange=update;
    input.onkeydown=e=>{ if (e.key==='Enter') input.blur(); };
    handle.title='Drag horizontally to resize'; handle.className='handle';
    handle.onpointerdown=e=>{
      handle.setPointerCapture(e.pointerId);
      handle.onpointermove=move=>input.value=mm(value+Math.round(move.clientX-e.clientX)/10);
      handle.onpointerup=()=>{ handle.onpointermove=null; update(); };
      handle.onpointercancel=()=>{ handle.onpointermove=null; input.value=value; };
    };
  }
  if (!Object.keys(dimensions).length) add($('dims'),'p','No named dimensions yet.');
  $('limits').hidden=!design.constraints?.length;
  $('limits').querySelector('div').textContent=(design.constraints||[]).map(c=>`${c.left} ${c.op} ${c.right}`).join('\n');
  $('changes').hidden=!past.length;
  $('changes').querySelector('div').textContent=payload().edits.map(describe).join('\n');
}
function describe(edit) {
  if (edit?.op==='set_dimension') return `${edit.name}: ${head.dimensions[edit.name] ?? 'new'} → ${edit.value} mm`;
  return JSON.stringify(edit);
}

// Keep both models on one scale and camera, even after a resize.
function compare(other,label='Saved') {
  comparison=other;
  $('before').hidden=!other;
  $('before').querySelector('b').textContent=label;
  const badge=$('after').querySelector('b');
  badge.hidden=!other;
  badge.textContent=past.length?'Draft':'Current';
  $('compare').textContent=other?'Close comparison':'Compare with saved';
  meshes();
}
function meshes() {
  model.set(pose?.instances || scene.instances,pose || selection);
  if (comparison) before.set(comparison.instances,selection);
  draw();
}
function stroke(ctx, points, closed=false) {
  if (!points.length) return;
  ctx.beginPath();
  for (const [x,y] of points) ctx.lineTo(x,y);
  if (closed) {ctx.closePath(); ctx.fillStyle='#219b9033'; ctx.fill();}
  ctx.lineWidth=2.5; ctx.strokeStyle='#0a9188'; ctx.stroke();
  ctx.fillStyle='#095e57'; ctx.beginPath(); ctx.arc(...points[0].slice(0,2),4,0,Math.PI*2); ctx.fill();
}
function draw() {
  if (!scene) return;
  const box=bounds([...(pose?.instances || scene.instances),...(comparison?.instances||[])]);
  model.draw(view,box,pose ? null : pin);
  if (comparison) before.draw(view,box);
  const ctx=model.overlay.getContext('2d');
  stroke(ctx,region,true);
  stroke(ctx,measure.map(model.project));
  $('zoom').textContent=Math.round(view.zoom*100)+'%';
  if (view.cut!==-1) $('cutLabel').textContent=`${mm(model.limit)} mm`;
  let hint='Drag to orbit · Scroll to zoom · Click a face to edit';
  if (matchMedia('(pointer:coarse)').matches) hint='Drag to orbit · Tap a face to edit';
  if (tool==='circle') hint='Draw a loop around one feature';
  if (tool==='measure') hint=measure.length===2 ?
    `Distance: ${mm(Math.hypot(...measure[0].map((v,i)=>v-measure[1][i])))} mm` : 'Pick two points on the model';
  $('hint').textContent=pose?.hint || (scene.instances.length ? hint : '');
}
$('fallback').hidden=!!model.gl;
$('compare').onclick=()=>compare(comparison?null:head);
$('single').onclick=()=>compare(null);
function zoom(by) {
  region=[];
  view.zoom=Math.min(6,Math.max(.25,view.zoom*by));
  draw();
}
$('out').onclick=()=>zoom(1/1.2);
$('in').onclick=()=>zoom(1.2);
$('fit').onclick=()=>zoom(1/view.zoom);
$('view').onchange=()=>{
  const {yaw,pitch}=camera();
  [view.yaw,view.pitch]=[[yaw,pitch],[0,Math.PI/2],[0,0],[Math.PI/2,0]][$('view').selectedIndex];
  zoom(1/view.zoom);
};
function slice() {
  view.cut=$('slice').hidden ? -1 : $('axis').selectedIndex;
  view.fraction=+$('cut').value/100;
  draw();
}
$('section').onclick=()=>{
  $('slice').hidden=!$('slice').hidden;
  $('section').setAttribute('aria-pressed',!$('slice').hidden);
  slice();
};
$('axis').onchange=$('cut').oninput=slice;
function mode(next) {
  tool=next; measure=[]; region=[];
  all('[data-tool]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.tool===tool));
  model.canvas.style.cursor=tool==='select'?'grab':'crosshair';
  draw();
}
all('[data-tool]').forEach(b=>b.onclick=()=>{
  if (pose) panel('design');
  mode(b.dataset.tool);
});
function orbit(dx,dy) {
  view.yaw+=dx*.01;
  view.pitch=Math.min(Math.PI/2,Math.max(-Math.PI/2,view.pitch+dy*.01));
  $('view').value='Orbit';
  region=[]; draw();
}
const position=e=>[e.offsetX,e.offsetY];
let drag;
model.canvas.onpointerdown=e=>{
  if (!e.isPrimary || !scene) return;
  message();
  model.canvas.setPointerCapture(e.pointerId);
  drag={start:position(e),last:position(e)};
  region=tool==='circle'?[position(e)]:[];
};
model.canvas.onpointermove=e=>{
  if (!e.isPrimary || !drag) return;
  const p=position(e);
  if (tool==='circle') { region.push(p); draw(); }
  if (tool==='select') orbit(p[0]-drag.last[0],p[1]-drag.last[1]);
  drag.last=p;
};
model.canvas.onpointercancel=()=>{drag=null; region=[]; draw();};
model.canvas.onpointerup=e=>{
  if (!e.isPrimary || !drag) return;
  const {start}=drag; drag=null;
  if (pose) return;
  let p=position(e);
  if (tool==='select' && Math.hypot(p[0]-start[0],p[1]-start[1])>4) return;
  if (tool==='circle') p=[0,1].map(i=>{
    const values=region.map(pt=>pt[i]);
    return (Math.min(...values)+Math.max(...values))/2;
  });
  const hit=model.rasterize(p);
  if (tool==='measure') {
    if (!hit) return message('Choose a point on the model.');
    if (measure.length===2) measure=[];
    measure.push(hit.point); draw();
  } else {
    sketch=null;
    if (tool==='circle' && !hit) message('Center the loop over a visible face.');
    select(hit);
    if (hit && tool==='circle') panel('chat');
  }
};
model.canvas.onwheel=e=>{e.preventDefault(); zoom(Math.exp(-e.deltaY*.001));};
model.canvas.onkeydown=e=>{
  const delta={ArrowLeft:[-10,0],ArrowRight:[10,0],ArrowUp:[0,10],ArrowDown:[0,-10]}[e.key];
  if (delta) orbit(...delta);
  else if (['+','=','-'].includes(e.key)) zoom(e.key==='-'?1/1.2:1.2);
  else if (e.key==='Escape') {mode('select'); select();}
  else return;
  e.preventDefault();
};
document.addEventListener('keydown',e=>{
  if (e.target.matches('input,textarea') || document.querySelector('dialog[open]') || !(e.ctrlKey||e.metaKey)) return;
  const id={s:'save',z:e.shiftKey?'redo':'undo',y:'redo'}[e.key.toLowerCase()];
  if (id) {e.preventDefault(); $(id).click();}
});
new ResizeObserver(()=>{region=[]; draw();}).observe(model.canvas);

// A sketch is a profile in a principal plane. Store a named height so it
// remains adjustable after saving and reopening the new part.
const paper=$('paper');
let points=[];
function grid() {
  const ctx=paper.getContext('2d');
  ctx.clearRect(0,0,600,360);
  for (let i=0;i<=600;i+=30) {
    ctx.fillStyle=i===300?'#819c99':'#dfe4e3'; ctx.fillRect(i,0,1,360);
    ctx.fillStyle=i===180?'#819c99':'#dfe4e3'; ctx.fillRect(0,i,600,1);
  }
  stroke(ctx,points,true);
}
function pixel(e) {
  const rect=e.target.getBoundingClientRect();
  return [(e.clientX-rect.left)*e.target.width/rect.width,(e.clientY-rect.top)*e.target.height/rect.height];
}
function point(e) {
  const p=pixel(e).map(v=>Math.round(v/30)*30);
  if (points.some(([x,y])=>x===p[0] && y===p[1])) return;
  points.push(p); grid();
}
paper.onpointerdown=e=>{paper.setPointerCapture(e.pointerId); point(e);};
paper.onpointermove=e=>{if (paper.hasPointerCapture(e.pointerId)) point(e);};
$('clear').onclick=()=>{points=[]; grid();};
$('sketch').onclick=()=>{grid(); $('drawing').showModal();};
function partEdits(name,feature,height) {
  const edits=[];
  if (feature.op==='extrude') {
    feature.height=name+'_height';
    edits.push({op:'add_dimension',name:feature.height,value:height});
  }
  return [...edits,{op:'add_part',name,part:{kernel:'build123d',color:'#4B8990',features:[feature]}},
    {op:'add_instance',name,instance:{part:name}}];
}
function newName(prefix) {
  let n=1;
  while (scene.design.parts[prefix+n] || scene.design.instances[prefix+n]) n++;
  return prefix+n;
}
function drawPart(chat) {
  const spacing=+$('spacing').value, height=+$('height').value, plane=$('plane').value;
  if (points.length<3 || !(spacing>0 && height>0)) return message('Choose at least three corners and positive dimensions.');
  const coordinates=points.map(([x,y])=>[mm((x-300)*spacing/30),mm((180-y)*spacing/30)]);
  $('drawing').close();
  if (chat) {
    sketch={plane,coordinates,grid_mm:spacing,height_mm:height};
    select(); panel('chat');
  } else {
    const rotate={XY:[0,0,0],XZ:[90,0,0],YZ:[90,0,90]}[plane];
    preview(partEdits(newName('sketch'),{op:'extrude',id:'outline',profile:{type:'polygon',points:coordinates},rotate},height));
  }
}
$('extrude').onclick=()=>drawPart(false);
$('askSketch').onclick=()=>drawPart(true);
$('import').onclick=()=>$('references').showModal();
$('insert').onclick=()=>run('Reading…',async ()=>{
  const file=$('cad').files[0];
  if (!file) return message('Choose a CAD file first.');
  const format=file.name.split('.').pop().toLowerCase();
  const args=new URLSearchParams({format});
  if (!['step','stp','3mf'].includes(format)) args.set('scale',+$('scale').value);
  const ref=await request('reference?'+args,file);
  if (ref.kind==='mesh') {
    for (const instance of ref.instances) {
      instance.color='#657986';
      instance.triangle_features=[];
    }
    compare(ref,'Reference');
  } else {
    const name=newName('import'), asset=name+'.step';
    const feature=ref.kind==='solid'?{op:'step',id:'base',asset}:{op:'extrude',id:'outline',profile:ref.profile};
    const sources={};
    if (ref.kind==='solid') {
      const reader=new FileReader();
      sources[asset]=await new Promise((resolve,reject)=>{
        reader.onload=()=>resolve(reader.result.split(',')[1]);
        reader.onerror=()=>reject(reader.error);
        reader.readAsDataURL(file);
      });
    }
    const edits=partEdits(name,feature,+$('thickness').value);
    await transition([...past,{edits,sources}],[]);
  }
  $('references').close();
  message(ref.limitations.join(' · ')+(ref.kind==='mesh'?' · Shown in neutral gray.':''));
});

// The disclosure boundary lives in the browser. Neither chat text nor photo
// bytes are submitted to the server. Only the returned typed edits cross it.
function review(photo) {
  const {instance,point}=selection;
  const selected=feature();
  const {design,dimensions}=scene;
  const packet={
    base_revision:head.revision_id, draft_id:draftId, request:$('ask').value,
    unit:'mm', protected_dimensions:Object.fromEntries((design.protected||[]).map(k=>[k,dimensions[k]])),
    selection:instance ? {
      instance, part:design.instances[instance].part, feature:selection.feature,
      geometry:selected?.op==='step' ? {op:'step'} : selected,
      dimensions:selectedDimensions(), coordinates:point?.map(mm),
    } : null,
    sketch, photo,
    reply:'Return only JSON with base_revision and draft_id unchanged and either a question string for missing measurements or an edits array. Use mm. Preserve protected dimensions. Only edit the requested feature; shared dimensions affect every reference.',
    operations:'set_dimension {name,value}, add_dimension {name,value}, set_color {part,color}, add_part {name,part}, add_instance {name,instance}, add_feature {part,feature}, move_instance {name,at,rotate}, add_joint {name,joint}. Each operation uses an op field.',
    example: selected ? {op:'set_dimension',name:'dimension_name',value:25} : [
      {op:'add_dimension',name:'width',value:25},
      {op:'add_part',name:'base',part:{kernel:'build123d',color:'#458282',features:[{id:'body',op:'extrude',height:5,profile:{type:'rect',width:'width',depth:20}}]}},
      {op:'add_instance',name:'base',instance:{part:'base'}},
    ],
  };
  $('packet').value=JSON.stringify(packet,null,2);
  $('copyImage').hidden=$('cropPreview').hidden=!photo;
  $('copyImage').textContent='Copy crop'; $('copy').textContent='Copy request';
  $('sharing').showModal();
}
$('askSelection').onclick=()=>{panel('chat'); $('ask').focus();};
$('review').onclick=()=>review();
$('copy').onclick=async ()=>{
  try {
    await navigator.clipboard.writeText($('packet').value);
    $('copy').textContent='Copied';
  } catch {
    $('packet').select(); message('Clipboard unavailable. Copy the selected text manually.');
  }
};
$('apply').onclick=()=>{
  message();
  $('answer').textContent='';
  const raw=$('reply').value.trim().replace(/^```(?:json)?\s*|\s*```$/gi,'');
  if (!raw.startsWith('{') && raw.endsWith('?')) { $('answer').textContent=raw; return; }
  let proposal;
  try { proposal=JSON.parse(raw); }
  catch { return message('Paste a JSON proposal or a question.'); }
  if (!proposal || proposal.base_revision!==head.revision_id || proposal.draft_id!==draftId) {
    const diff=Array.isArray(proposal?.edits) ? proposal.edits.map(edit=>edit?.op==='set_dimension' ?
      `${edit.name}: ${scene.dimensions[edit.name]} → ${edit.value} mm` : JSON.stringify(edit)).join('\n') : raw;
    return conflict('The reply targets a different revision or draft. Review a new request before applying changes.',
      `Current draft → reply\n${diff}`);
  }
  if (typeof proposal.question==='string') { $('answer').textContent=proposal.question; return; }
  preview(proposal.edits);
};

const photoCanvas=$('photoCanvas'), crop=document.createElement('canvas');
let photo, rect, start;
$('photo').onclick=()=>{
  $('image').value=$('reference').value='';
  photoCanvas.hidden=true; rect=start=null;
  $('cropper').showModal();
};
$('image').onchange=async ()=>{
  const file=$('image').files[0];
  rect=null; photoCanvas.hidden=true;
  if (!file) return;
  try {
    const bitmap=await createImageBitmap(file);
    if ($('image').files[0]!==file || !$('cropper').open) {bitmap.close(); return;}
    photo?.close(); photo=bitmap;
    const ratio=Math.min(1,1200/Math.max(photo.width,photo.height));
    photoCanvas.width=Math.round(photo.width*ratio); photoCanvas.height=Math.round(photo.height*ratio);
    photoCanvas.getContext('2d').drawImage(photo,0,0,photoCanvas.width,photoCanvas.height);
    photoCanvas.hidden=false;
  } catch {message('Choose a PNG, JPEG or WebP image.');}
};
photoCanvas.onpointerdown=e=>{
  photoCanvas.setPointerCapture(e.pointerId);
  rect=null; start=pixel(e);
};
photoCanvas.onpointermove=e=>{
  if (!start) return;
  const [x,y]=pixel(e).map((v,i)=>Math.min([photoCanvas.width,photoCanvas.height][i],Math.max(0,v)));
  rect=[Math.min(x,start[0]),Math.min(y,start[1]),Math.abs(x-start[0]),Math.abs(y-start[1])].map(Math.round);
  const ctx=photoCanvas.getContext('2d');
  ctx.clearRect(0,0,photoCanvas.width,photoCanvas.height);
  ctx.drawImage(photo,0,0,photoCanvas.width,photoCanvas.height);
  ctx.strokeStyle='#02e1c0'; ctx.lineWidth=3; ctx.strokeRect(...rect);
};
photoCanvas.onpointerup=photoCanvas.onpointercancel=()=>{start=null;};
$('crop').onclick=()=>{
  if (!(+$('reference').value>0)) return message('Enter a measured reference width in mm to confirm scale.');
  if (!rect || !rect[2] || !rect[3]) return message('Drag to select an area first.');
  const ratio=photo.width/photoCanvas.width;
  crop.width=rect[2]; crop.height=rect[3];
  crop.getContext('2d').drawImage(photo,...rect.map(v=>v*ratio),0,0,crop.width,crop.height);
  $('cropPreview').src=crop.toDataURL('image/png');
  $('cropper').close();
  review({width_mm:+$('reference').value,width_px:crop.width,height_px:crop.height});
};
$('cropper').onclose=()=>{photo?.close(); photo=null; photoCanvas.width=0;};
$('sharing').onclose=()=>{crop.width=0; $('cropPreview').removeAttribute('src');};
$('copyImage').onclick=()=>crop.toBlob(async blob=>{
  try {
    await navigator.clipboard.write([new ClipboardItem({'image/png':blob})]);
    $('copyImage').textContent='Copied';
  } catch {message('Clipboard unavailable. Copy the reviewed image manually.');}
});

run('Opening…',async ()=>load(await read()));
