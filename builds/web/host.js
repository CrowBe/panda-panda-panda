// Bundled with renderer.js. Project calls go through the host, never a token in the frame.
document.body.insertAdjacentHTML('afterbegin', `
<style>
body { margin: 12px; font: 15px/1.5 system-ui; color: #173334; background: #fff; overflow-wrap: anywhere }
header,nav { display: flex; align-items: center; flex-wrap: wrap; gap: 8px }
header strong { margin-right: auto }
button, input { max-width: 100%; box-sizing: border-box; border: 1px solid #758988; border-radius: 6px;
  min-height: 42px; font: inherit; padding: 6px 12px; background: white; color: inherit }
button, summary { cursor: pointer } a { color: #125850 }
#scene { position: relative; height: 250px; background: #f3f7f6; border-radius: 8px; margin: 10px 0 }
#scene canvas { position: absolute; width: 100%; height: 100% }
#sketch { max-width: 100%; max-height: 220px }
details { margin-top: 12px } pre { white-space: pre-wrap; max-height: 11rem; overflow: auto }
</style>
<header><strong>Panda Builds</strong><a id="open" hidden target="_blank" rel="noreferrer">Open revision</a></header>
<div id="revision"></div><p role="status" id="status">Waiting for the host. If views are off, open the revision link in chat.</p>
<div hidden id="scene"><canvas id="floor"></canvas><canvas id="model" aria-label="3D preview"></canvas><canvas id="overlay"></canvas></div>
<nav><button id="rotate" hidden>Rotate</button><button id="zoom" hidden>Zoom</button><button id="refresh" hidden>Refresh latest</button></nav>
<div id="dimensions"></div>
<details hidden id="import"><summary>Inspect a reference</summary>
<p>Send one model to Panda for inspection, not a save. For files over 2 MiB use the local editor.</p>
<input type="file" id="file" aria-label="Model" accept=".stl,.3mf,.obj,.svg,.dxf,.step">
<label>mm per unit (except STEP and 3MF) <input id="scale" type="number" step="any" min="0"></label>
<button id="inspect">Send to Panda</button><pre id="report"></pre></details>
<details hidden id="photo"><summary>Share a sketch with ChatGPT</summary>
<p>Choose a reviewed PNG or JPEG for ChatGPT, not the Panda project. Remove private metadata first and give a measured scale in chat.</p>
<button id="library" hidden>Choose from ChatGPT</button>
<input hidden id="image" type="file" aria-label="Sketch" accept="image/png,image/jpeg">
<canvas id="sketch" hidden></canvas>
<button hidden disabled id="upload">Upload preview to ChatGPT</button><p id="shared"></p></details>`);

const $ = id => document.getElementById(id);
const status = message => { $('status').textContent = message; };
const pending = new Map();
let sequence = 0, revision, renderer, box, capabilities, hostOrigin;
const view = camera();
const draw = () => { if (box) renderer.draw(view, box); };
$('rotate').onclick = () => { view.yaw += Math.PI / 4; draw(); };
$('zoom').onclick = () => { view.zoom = view.zoom === 1 ? 1.5 : 1; draw(); };

function send(message) {
  parent.postMessage({jsonrpc: '2.0', ...message}, hostOrigin || '*');
}

function request(method, params) {
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    const timer = setTimeout(() => { pending.delete(id); reject(Error('Host unavailable.')); }, 15000);
    pending.set(id, response => {
      clearTimeout(timer);
      pending.delete(id);
      if (response.error || response.result?.isError) reject(Error('Host declined.'));
      else resolve(response.result);
    });
    send({id, method, params});
  });
}

async function call(name, args) {
  if (capabilities?.serverTools) return request('tools/call', {name, arguments: args});
  const result = await window.openai.callTool(name, args);
  if (result.isError) throw Error('Tool failed.');
  return result;
}

function output(result) {
  return result.structuredContent ?? JSON.parse(result.content[0].text);
}

async function load(data) {
  revision = data;
  box = null;
  $('scene').hidden = $('rotate').hidden = $('zoom').hidden = true;
  $('open').hidden = $('refresh').hidden = $('import').hidden = true;
  $('revision').textContent = $('dimensions').textContent = $('report').textContent = '';
  if (!data?.revision_id || !data?.project_id) {
    status(data?.next || 'Revision unavailable. Check access with the project owner.');
    return;
  }
  const {project_id: project, revision_id: id} = data;
  $('revision').textContent = `${project} · ${data.pinned ? 'Pinned' : 'Revision'} ${id}`;
  if (data.revision_url?.startsWith('https://')) {
    $('open').href = data.revision_url;
    $('open').hidden = false;
  }
  const canCall = capabilities?.serverTools || typeof window.openai?.callTool === 'function';
  $('refresh').hidden = !canCall || data.pinned;
  $('import').hidden = !canCall;
  $('dimensions').textContent = Object.entries(data.design?.dimensions || {})
    .filter(([,v]) => typeof v === 'number').map(([k,v]) => `${k}: ${v} mm`).join(' · ');
  if (!data.assets?.['preview.json'] || !canCall) {
    status(data.limitation || 'No inline geometry. Open the revision or use the local editor.');
    return;
  }
  status('Opening saved geometry…');
  try {
    const pieces = [];
    let offset = 0;
    do {
      const response = await call('read_preview', {project, revision: id, offset});
      if (revision !== data) return;
      const info = output(response);
      if (info.project_id !== project || info.revision_id !== id || !response._meta?.data) throw Error();
      pieces.push(Uint8Array.fromBase64 ? Uint8Array.fromBase64(response._meta.data) :
        Uint8Array.from(atob(response._meta.data), c => c.charCodeAt(0)));
      offset = info.next_offset;
    } while (offset);
    const bytes = await new Blob(pieces).arrayBuffer();
    const sha = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    if (revision !== data) return;
    if (Array.from(sha, v => v.toString(16).padStart(2, '0')).join('') !== data.assets['preview.json']) throw Error();
    const {instances} = JSON.parse(new TextDecoder().decode(bytes));
    if (!instances.length) { status('Blank design.'); return; }
    renderer ??= new Renderer($('model'), $('floor'), $('overlay'));
    renderer.set(instances);
    box = bounds(instances);
    $('scene').hidden = $('rotate').hidden = $('zoom').hidden = false;
    draw();
    status(instances.map(i => `${i.id}: ${i.dimensions_mm.map(v => +v.toFixed(2)).join(' × ')} mm`).join(' · '));
  } catch {
    if (revision !== data) return;
    box = null;
    $('scene').hidden = $('rotate').hidden = $('zoom').hidden = true;
    status('Preview unavailable. Open the revision and check project access.');
  }
}

$('refresh').onclick = async () => {
  const current = revision;
  try {
    const result = await call('read_project', {project: current.project_id});
    if (current === revision) await load(output(result));
  } catch {
    if (current === revision) status('Showing the previous revision. Check your access and reconnect.');
  }
};
$('open').onclick = async event => {
  if (!capabilities?.openLinks && !window.openai?.openExternal) return;
  event.preventDefault();
  const url = $('open').href;
  try {
    if (capabilities?.openLinks) await request('ui/open-link', {url});
    else await window.openai.openExternal({href: url, redirectUrl: false});
  } catch { status('Open the revision link in chat and sign in.'); }
};

$('inspect').onclick = async () => {
  const file = $('file').files[0], current = revision;
  const report = text => { if (current === revision) $('report').textContent = text; };
  if (!file?.size || file.size > 2 * 1024**2) return report('Choose a model up to 2 MiB.');
  const format = file.name.split('.').pop().toLowerCase();
  const args = {project: current.project_id, base_revision: current.revision_id, format, request_id: crypto.randomUUID()};
  if (!['step', '3mf'].includes(format)) {
    args.mm_per_unit = $('scale').valueAsNumber;
    if (!(args.mm_per_unit > 0)) return report('Enter a measured scale in mm per unit.');
  }
  $('inspect').disabled = true;
  try {
    const reader = new FileReader();
    args.data = await new Promise((resolve, reject) => {
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    if (revision !== current) return;
    const job = output(await call('import_reference', args));
    report(`Inspection ${job.state}. Check job_status in chat with job_id ${job.job_id}. No design saved.`);
  } catch { report('Cannot inspect here. Check access or choose the file in the local editor.'); }
  finally { $('inspect').disabled = false; }
};

function chatgpt() {
  const api = window.openai;
  if (!api) return;
  const select = typeof api.selectFiles === 'function', upload = typeof api.uploadFile === 'function';
  $('photo').hidden = !(select || upload) || typeof api.setWidgetState !== 'function';
  $('library').hidden = !select;
  $('image').hidden = $('upload').hidden = !upload;
  if (api.toolOutput && !capabilities) load(api.toolOutput);
}

// Upload only the displayed pixels, not the original file, its name or camera metadata.
$('image').onchange = async () => {
  const file = $('image').files[0], canvas = $('sketch');
  canvas.hidden = $('upload').disabled = true;
  $('shared').textContent = '';
  if (!file) return;
  try {
    if (!['image/png', 'image/jpeg'].includes(file.type)) throw Error();
    const bitmap = await createImageBitmap(file);
    if ($('image').files[0] !== file) return;
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    canvas.hidden = $('upload').disabled = false;
  } catch { $('shared').textContent = 'Choose a readable PNG or JPEG.'; }
};

async function shareSketch(library) {
  const api = window.openai;
  try {
    let selected;
    if (library) {
      selected = (await api.selectFiles())[0];
      if (!selected) return;
      if (!['image/png', 'image/jpeg'].includes(selected.mimeType)) throw Error();
    } else {
      const blob = await new Promise(resolve => $('sketch').toBlob(resolve));
      if (!blob) throw Error();
      selected = await api.uploadFile(new File([blob], 'sketch.png', {type: 'image/png'}));
    }
    if (!selected.fileId) throw Error();
    await api.setWidgetState({imageIds: [selected.fileId]});
    $('shared').textContent = 'Sketch selected for ChatGPT. Provide the scale in chat.';
  } catch { $('shared').textContent = 'Sketch unavailable. Attach a reviewed image in chat instead.'; }
}
$('library').onclick = () => shareSketch(true);
$('upload').onclick = () => shareSketch(false);
window.addEventListener('openai:set_globals', chatgpt);
window.addEventListener('message', ({source, origin, data}) => {
  if (source !== parent || data?.jsonrpc !== '2.0' || (hostOrigin && hostOrigin !== origin)) return;
  if (data.method === 'ping' || data.method === 'ui/resource-teardown') send({id: data.id, result: {}});
  else if (data.method === 'ui/notifications/tool-result' && capabilities) {
    try { load(output(data.params)); } catch { load(null); }
  } else if (pending.has(data.id) && !data.method) {
    if (origin !== 'null') hostOrigin = origin;
    pending.get(data.id)(data);
  }
});
chatgpt();
if (parent !== window) {
  const protocolVersion = '2026-01-26';
  try {
    const hello = await request('ui/initialize', {protocolVersion, appInfo: {name: 'Panda Builds', version: '1.0.0'},
      appCapabilities: {availableDisplayModes: ['inline']}});
    if (hello.protocolVersion !== protocolVersion) throw Error();
    capabilities = hello.hostCapabilities || {};
    send({method: 'ui/notifications/initialized', params: {}});
    new ResizeObserver(() => {
      draw();
      send({method: 'ui/notifications/size-changed', params: {height: document.body.offsetHeight + 24}});
    }).observe(document.body);
  } catch { if (!revision) status('Host view unavailable. Open the revision link in chat.'); }
}
