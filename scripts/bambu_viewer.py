#!/usr/bin/env python3
"""Pure-stdlib offline local WebGL2 3D viewer for .3mf/.stl/.npz with AMS colors, cross-section slider, finding pins, and parametric rebuilds."""

from __future__ import annotations

import argparse
import ast
import base64
import http.server
import json
import math
import secrets
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_cad_preview  # noqa: E402
import bambu_printers  # noqa: E402

MAX_REBUILD_BODY_BYTES = 65536


def _pack_scene_buffers(scene: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten scene triangles into interleaved float32 positions/normals and uint8 RGB colors for WebGL2."""
    palette = scene["palette"]
    positions: List[float] = []
    normals: List[float] = []
    colors: List[int] = []

    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf

    for obj in scene["objects"]:
        for part in obj["parts"]:
            verts = part["verts"]
            faces = part["faces"]
            tri_slots = part["tri_slots"]
            for idx, (a, b, c) in enumerate(faces):
                if a >= len(verts) or b >= len(verts) or c >= len(verts):
                    continue
                v0, v1, v2 = verts[a], verts[b], verts[c]
                ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
                vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                nx, ny, nz = nx / nlen, ny / nlen, nz / nlen

                slot = tri_slots[idx] if idx < len(tri_slots) else 1
                rgb = palette.get(slot, bambu_cad_preview.DEFAULT_SLOT_RGB.get(slot, (180, 180, 180)))

                for x, y, z in (v0, v1, v2):
                    if x < min_x: min_x = x
                    if x > max_x: max_x = x
                    if y < min_y: min_y = y
                    if y > max_y: max_y = y
                    if z < min_z: min_z = z
                    if z > max_z: max_z = z
                    positions.extend((x, y, z))
                    normals.extend((nx, ny, nz))
                    colors.extend(rgb)

    if not positions:
        min_x = min_y = min_z = 0.0
        max_x = max_y = max_z = 1.0

    pos_b64 = base64.b64encode(struct.pack(f"<{len(positions)}f", *positions)).decode("ascii")
    nrm_b64 = base64.b64encode(struct.pack(f"<{len(normals)}f", *normals)).decode("ascii")
    col_b64 = base64.b64encode(bytes(colors)).decode("ascii")

    return {
        "vertex_count": len(positions) // 3,
        "triangle_count": len(positions) // 9,
        "bounds_min": [round(min_x, 3), round(min_y, 3), round(min_z, 3)],
        "bounds_max": [round(max_x, 3), round(max_y, 3), round(max_z, 3)],
        "positions_f32_b64": pos_b64,
        "normals_f32_b64": nrm_b64,
        "colors_u8_b64": col_b64,
    }


def extract_parametric_schema(script_path: Path, fn_name: str = "build") -> List[Dict[str, Any]]:
    """Inspect a Python part script's AST for keyword defaults on `fn_name` (or `@parametric` function)."""
    tree = ast.parse(script_path.read_text(encoding="utf-8"), filename=str(script_path))
    target: Optional[ast.FunctionDef] = None
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        decs = [
            d.id if isinstance(d, ast.Name) else (d.attr if isinstance(d, ast.Attribute) else "")
            for d in node.decorator_list
        ]
        if "parametric" in decs or node.name == fn_name:
            target = node
            if "parametric" in decs:
                break
    if target is None:
        return []

    args = target.args.args
    defaults = target.args.defaults
    offset = len(args) - len(defaults)
    paired: List[Tuple[ast.arg, ast.expr]] = [
        (args[offset + idx], default_node) for idx, default_node in enumerate(defaults)
    ]
    for kw_arg, kw_default in zip(target.args.kwonlyargs, target.args.kw_defaults):
        if kw_default is not None:
            paired.append((kw_arg, kw_default))

    params: List[Dict[str, Any]] = []
    for arg, default_node in paired:
        if arg.arg in ("out_path", "output", "draft"):
            continue
        try:
            default_val = ast.literal_eval(default_node)
        except Exception:
            continue

        # Detect Literal[...] choices if annotated
        choices: Optional[List[Any]] = None
        if isinstance(arg.annotation, ast.Subscript):
            base = arg.annotation.value
            base_name = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
            if base_name == "Literal":
                sl = arg.annotation.slice
                elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
                try:
                    choices = [ast.literal_eval(e) for e in elts]
                except Exception:
                    choices = None

        if choices is not None:
            params.append({"name": arg.arg, "kind": "choice", "default": default_val, "choices": choices})
        elif isinstance(default_val, bool):
            params.append({"name": arg.arg, "kind": "bool", "default": default_val})
        elif isinstance(default_val, int):
            lo = 0 if default_val >= 0 else default_val * 2
            hi = max(default_val * 3, default_val + 10)
            params.append({"name": arg.arg, "kind": "int", "default": default_val, "min": lo, "max": hi, "step": 1})
        elif isinstance(default_val, float):
            lo = min(default_val, round(default_val * 0.25, 3)) if default_val > 0 else round(default_val * 2.0, 3)
            hi = max(round(default_val * 2.5, 2), round(default_val + 20.0, 2))
            step = 0.05 if abs(default_val) < 1.0 else (0.1 if abs(default_val) <= 10.0 else 0.5)
            params.append({"name": arg.arg, "kind": "float", "default": default_val, "min": lo, "max": hi, "step": step})
        elif isinstance(default_val, str):
            params.append({"name": arg.arg, "kind": "str", "default": default_val})
    return params


def rebuild_parametric_script(
    script_path: Path,
    params: Dict[str, Any],
    out_stl: Path,
    fn_name: str = "build",
    timeout_s: int = 30,
) -> Tuple[bool, Optional[str]]:
    """Run a parametric part script in an isolated subprocess worker, writing output mesh to out_stl."""
    runner = (
        "import importlib.util, json, sys\n"
        "from pathlib import Path\n"
        "script, fn_name, params_json, out_path = sys.argv[1:5]\n"
        "script_dir = str(Path(script).resolve().parent)\n"
        "if script_dir not in sys.path:\n"
        "    sys.path.insert(0, script_dir)\n"
        "spec = importlib.util.spec_from_file_location('ppp_part', script)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "fn = getattr(mod, fn_name)\n"
        "kwargs = json.loads(params_json)\n"
        "fn(out_path=Path(out_path), **kwargs)\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", runner, str(script_path), fn_name, json.dumps(params), str(out_stl)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"Parametric rebuild timed out after {timeout_s}s"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return False, err[-1500:]
    if not out_stl.is_file():
        return False, f"Parametric rebuild succeeded but did not write {out_stl.name}"
    return True, None


_VIEWER_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Panda Panda Panda - Local 3D Viewer</title>
<style>
  :root { --bg:#12151b; --panel:#1a1f29; --border:#2b3342; --text:#e8edf5; --muted:#97a3b6; --accent:#55a6ff; --warn:#f5b742; --fail:#ff5c5c; }
  * { box-sizing:border-box; }
  html,body { margin:0; height:100%; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif; overflow:hidden; }
  .layout { display:grid; grid-template-columns:1fr 330px; height:100vh; }
  .stage { position:relative; background:radial-gradient(circle at 50% 42%, #232a36 0%, #12151b 75%); }
  canvas { width:100%; height:100%; display:block; cursor:grab; }
  canvas:active { cursor:grabbing; }
  .toolbar { position:absolute; top:12px; left:12px; display:flex; gap:6px; flex-wrap:wrap; }
  .btn { background:rgba(26,31,41,.92); color:var(--text); border:1px solid var(--border); padding:6px 10px; border-radius:6px; font-size:12px; cursor:pointer; }
  .btn:hover { border-color:var(--accent); }
  .badge { position:absolute; bottom:12px; left:12px; background:rgba(26,31,41,.86); border:1px solid var(--border); padding:6px 10px; border-radius:6px; font-size:12px; color:var(--muted); }
  .sidebar { background:var(--panel); border-left:1px solid var(--border); padding:14px; overflow-y:auto; display:flex; flex-direction:column; gap:14px; }
  h1 { font-size:15px; margin:0; letter-spacing:.02em; }
  h2 { font-size:12px; text-transform:uppercase; color:var(--muted); margin:0 0 6px; letter-spacing:.06em; }
  .card { background:#141821; border:1px solid var(--border); border-radius:8px; padding:10px; }
  .row { display:flex; align-items:center; justify-content:space-between; gap:8px; margin:6px 0; font-size:12px; }
  input[type=range] { width:100%; accent-color:var(--accent); }
  select,input[type=text] { background:#0f131a; color:var(--text); border:1px solid var(--border); border-radius:4px; padding:4px 6px; font-size:12px; }
  .finding { border-left:3px solid var(--warn); padding:6px 8px; margin:6px 0; background:#191f2b; border-radius:4px; cursor:pointer; font-size:12px; }
  .finding.fail { border-left-color:var(--fail); }
  .finding .lbl { font-size:11px; text-transform:uppercase; color:var(--warn); }
  .finding.fail .lbl { color:var(--fail); }
  .finding .txt { color:var(--text); margin-top:2px; }
  .finding .loc { color:var(--muted); font-size:11px; margin-top:2px; font-family:ui-monospace,monospace; }
  .ok { color:#5bd68f; font-size:12px; }
  .err { color:var(--fail); font-size:12px; white-space:pre-wrap; }
</style>
</head>
<body>
<div class="layout">
  <div class="stage">
    <canvas id="gl"></canvas>
    <div class="toolbar">
      <button class="btn" onclick="setView(-0.66, 0.42)">Iso</button>
      <button class="btn" onclick="setView(0, 0.15)">Front</button>
      <button class="btn" onclick="setView(3.1416, 0.15)">Rear</button>
      <button class="btn" onclick="setView(0, 1.54)">Top</button>
      <button class="btn" onclick="setView(-0.66, -0.55)">Underside</button>
      <button class="btn" onclick="resetCam()">Reset</button>
    </div>
    <div class="badge" id="meta">Loading mesh...</div>
  </div>
  <div class="sidebar">
    <div>
      <h1 id="title">Panda Panda Panda Viewer</h1>
      <div style="font-size:11px;color:var(--muted);margin-top:2px">Drag to orbit, Shift+drag to pan, scroll to zoom</div>
    </div>
    <div class="card">
      <h2>Cross-Section Cut</h2>
      <div class="row">
        <label>Axis</label>
        <select id="cutAxis" onchange="updateCutRange()">
          <option value="-1">Off</option>
          <option value="2">Z (Horizontal)</option>
          <option value="0">X (Left/Right)</option>
          <option value="1">Y (Front/Back)</option>
        </select>
      </div>
      <div class="row"><span id="cutVal">Off</span></div>
      <input type="range" id="cutSlider" min="0" max="100" step="0.1" value="100" oninput="onCutSlide()" disabled />
    </div>
    <div class="card" id="paramsCard" style="display:none">
      <h2>Parameters</h2>
      <div id="paramsList"></div>
      <div id="paramStatus" class="err"></div>
    </div>
    <div class="card">
      <h2>Printability Findings</h2>
      <div id="findingsList"><div class="ok">Loading checks...</div></div>
    </div>
  </div>
</div>
<script>
const canvas = document.getElementById('gl');
const gl = canvas.getContext('webgl2', { antialias: true });
if (!gl) { document.getElementById('meta').textContent = 'WebGL2 not available in this browser.'; }
"""

# Shared with the native project editor, without requiring its optional runtime here.
WEBGL_PROGRAM = """
function meshProgram(gl) {
const VS = `#version 300 es
in vec3 aPos; in vec3 aNrm; in vec3 aCol;
uniform mat4 uMVP;
out vec3 vPos; out vec3 vNrm; out vec3 vCol;
void main() {
  vPos = aPos; vNrm = aNrm; vCol = aCol;
  gl_Position = uMVP * vec4(aPos, 1.0);
}`;
const FS = `#version 300 es
precision highp float;
in vec3 vPos; in vec3 vNrm; in vec3 vCol;
uniform int uCutAxis; uniform float uCutVal;
uniform vec3 uPinPos; uniform int uHasPin;
uniform vec3 uEye;
out vec4 frag;
void main() {
  if (uCutAxis == 0 && vPos.x > uCutVal) discard;
  if (uCutAxis == 1 && vPos.y > uCutVal) discard;
  if (uCutAxis == 2 && vPos.z > uCutVal) discard;
  vec3 L1 = normalize(vec3(0.45, -0.60, 0.72));
  vec3 L2 = normalize(vec3(-0.55, 0.45, 0.35));
  vec3 n = normalize(vNrm);
  if (!gl_FrontFacing) n = -n;
  float diff = 0.60 + 0.57 * max(dot(n, L1), 0.0) + 0.24 * max(dot(n, L2), 0.0);
  float rim = pow(1.0 - clamp(dot(n, uEye), 0.0, 1.0), 3.0);
  float sheen = pow(max(dot(n, normalize(L1 + uEye)), 0.0), 18.0);
  vec3 base = gl_FrontFacing ? vCol : vec3(0.78, 0.48, 0.34);
  if (uHasPin == 1 && distance(vPos, uPinPos) < 2.2) {
    base = vec3(1.0, 0.25, 0.25);
    diff = 1.0;
  }
  frag = vec4(base * diff + 0.12 * rim + 0.18 * sheen, 1.0);
}`;

function compile(type, src) {
  const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
  return s;
}
const prog = gl.createProgram();
gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS));
gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS));
gl.linkProgram(prog);
return prog;
}
"""

_VIEWER_HTML += WEBGL_PROGRAM + """
const prog = meshProgram(gl);

let vao = null, vbos = [], vertCount = 0;
const CSRF_TOKEN = __PPP_CSRF_TOKEN__;
let boundsMin = [0,0,0], boundsMax = [10,10,10], center = [5,5,5], radius = 20;
let yaw = -0.66, pitch = 0.42, dist = 45, panX = 0, panY = 0;
let cutAxis = -1, cutVal = 0;
let activePin = null;

function b64ToBytes(b64) {
  const bin = atob(b64); const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function uploadMesh(data) {
  boundsMin = data.bounds_min; boundsMax = data.bounds_max;
  center = [0,1,2].map(i => 0.5 * (boundsMin[i] + boundsMax[i]));
  const dx = boundsMax[0]-boundsMin[0], dy = boundsMax[1]-boundsMin[1], dz = boundsMax[2]-boundsMin[2];
  radius = Math.max(Math.hypot(dx, dy, dz) * 0.5, 1.0);
  if (!vao) dist = radius * 2.8;

  const pos = new Float32Array(b64ToBytes(data.positions_f32_b64).buffer);
  const nrm = new Float32Array(b64ToBytes(data.normals_f32_b64).buffer);
  const col = b64ToBytes(data.colors_u8_b64);
  vertCount = data.vertex_count;

  if (vao) gl.deleteVertexArray(vao);
  vbos.forEach(b => gl.deleteBuffer(b));
  vbos = [];
  vao = gl.createVertexArray(); gl.bindVertexArray(vao);

  const bindBuf = (attr, arr, size, type, norm) => {
    const loc = gl.getAttribLocation(prog, attr);
    const buf = gl.createBuffer(); vbos.push(buf); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, type, norm, 0, 0);
  };
  bindBuf('aPos', pos, 3, gl.FLOAT, false);
  bindBuf('aNrm', nrm, 3, gl.FLOAT, false);
  bindBuf('aCol', col, 3, gl.UNSIGNED_BYTE, true);
  gl.bindVertexArray(null);

  document.getElementById('meta').textContent =
    `${dx.toFixed(1)} x ${dy.toFixed(1)} x ${dz.toFixed(1)} mm | ${data.triangle_count.toLocaleString()} triangles`;
  updateCutRange();
  draw();
}

function mat4Mul(a, b) {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++)
    o[c*4+r] = a[0*4+r]*b[c*4+0] + a[1*4+r]*b[c*4+1] + a[2*4+r]*b[c*4+2] + a[3*4+r]*b[c*4+3];
  return o;
}
function perspective(fov, aspect, near, far) {
  const f = 1 / Math.tan(fov / 2), nf = 1 / (near - far);
  return new Float32Array([f/aspect,0,0,0, 0,f,0,0, 0,0,(far+near)*nf,-1, 0,0,2*far*near*nf,0]);
}
function lookAt(eye, tgt, up) {
  const sub = (a,b) => [a[0]-b[0], a[1]-b[1], a[2]-b[2]];
  const norm = v => { const l = Math.hypot(...v)||1; return [v[0]/l, v[1]/l, v[2]/l]; };
  const cross = (a,b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
  const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const z = norm(sub(eye, tgt)), x = norm(cross(up, z)), y = cross(z, x);
  return new Float32Array([
    x[0],y[0],z[0],0, x[1],y[1],z[1],0, x[2],y[2],z[2],0,
    -dot(x,eye),-dot(y,eye),-dot(z,eye),1
  ]);
}

function draw() {
  if (!gl || !vao) return;
  const dpr = window.devicePixelRatio || 1;
  const w = Math.floor(canvas.clientWidth * dpr), h = Math.floor(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  gl.viewport(0, 0, w, h);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0, 0, 0, 0);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

  const ex = center[0] + dist * Math.cos(pitch) * Math.sin(yaw) + panX;
  const ey = center[1] - dist * Math.cos(pitch) * Math.cos(yaw) + panY;
  const ez = center[2] + dist * Math.sin(pitch);
  const tgt = [center[0] + panX, center[1] + panY, center[2]];
  const proj = perspective(0.75, w / Math.max(h, 1), Math.max(0.1, dist * 0.01), dist * 20);
  const view = lookAt([ex, ey, ez], tgt, [0, 0, 1]);
  const mvp = mat4Mul(proj, view);

  gl.useProgram(prog);
  gl.uniformMatrix4fv(gl.getUniformLocation(prog, 'uMVP'), false, mvp);
  gl.uniform3f(gl.getUniformLocation(prog, 'uEye'), (ex-tgt[0])/dist, (ey-tgt[1])/dist, (ez-tgt[2])/dist);
  gl.uniform1i(gl.getUniformLocation(prog, 'uCutAxis'), cutAxis);
  gl.uniform1f(gl.getUniformLocation(prog, 'uCutVal'), cutVal);
  gl.uniform1i(gl.getUniformLocation(prog, 'uHasPin'), activePin ? 1 : 0);
  if (activePin) gl.uniform3fv(gl.getUniformLocation(prog, 'uPinPos'), new Float32Array(activePin));
  gl.bindVertexArray(vao);
  gl.drawArrays(gl.TRIANGLES, 0, vertCount);
}

function setView(y, p) { yaw = y; pitch = p; draw(); }
function resetCam() { yaw = -0.66; pitch = 0.42; panX = 0; panY = 0; dist = radius * 2.8; draw(); }

let dragging = false, lastX = 0, lastY = 0;
canvas.addEventListener('mousedown', e => { dragging = true; lastX = e.clientX; lastY = e.clientY; });
window.addEventListener('mouseup', () => dragging = false);
window.addEventListener('mousemove', e => {
  if (!dragging) return;
  const dx = e.clientX - lastX, dy = e.clientY - lastY;
  lastX = e.clientX; lastY = e.clientY;
  if (e.shiftKey) { panX -= dx * radius * 0.004; panY += dy * radius * 0.004; }
  else { yaw += dx * 0.01; pitch = Math.max(-1.54, Math.min(1.54, pitch + dy * 0.01)); }
  draw();
});
canvas.addEventListener('wheel', e => {
  e.preventDefault(); dist = Math.max(radius * 0.5, Math.min(radius * 12, dist * (1 + e.deltaY * 0.0012))); draw();
}, { passive: false });
window.addEventListener('resize', draw);

function updateCutRange() {
  cutAxis = parseInt(document.getElementById('cutAxis').value, 10);
  const sl = document.getElementById('cutSlider');
  const lbl = document.getElementById('cutVal');
  if (cutAxis < 0) { sl.disabled = true; lbl.textContent = 'Off'; draw(); return; }
  sl.disabled = false;
  sl.min = boundsMin[cutAxis].toFixed(2);
  sl.max = boundsMax[cutAxis].toFixed(2);
  sl.value = (0.5 * (boundsMin[cutAxis] + boundsMax[cutAxis])).toFixed(2);
  onCutSlide();
}
function onCutSlide() {
  cutVal = parseFloat(document.getElementById('cutSlider').value);
  const ax = ['X','Y','Z'][cutAxis];
  document.getElementById('cutVal').textContent = `${ax} <= ${cutVal.toFixed(2)} mm`;
  draw();
}

function renderFindings(findings) {
  const el = document.getElementById('findingsList');
  el.textContent = '';
  if (!findings || !findings.length) {
    const ok = document.createElement('div'); ok.className = 'ok'; ok.textContent = 'All FDM printability checks passed.';
    el.appendChild(ok); return;
  }
  findings.forEach(f => {
    const div = document.createElement('div');
    div.className = 'finding ' + (f.severity === 'fail' ? 'fail' : '');
    const lbl = document.createElement('div'); lbl.className = 'lbl'; lbl.textContent = `${f.severity} - ${f.label}`;
    const txt = document.createElement('div'); txt.className = 'txt'; txt.textContent = String(f.plain || '');
    div.appendChild(lbl); div.appendChild(txt);
    if (Array.isArray(f.where)) {
      const loc = document.createElement('div'); loc.className = 'loc'; loc.textContent = `at (${f.where.join(', ')}) mm`;
      div.appendChild(loc);
    }
    div.onclick = () => { activePin = f.where || null; draw(); };
    el.appendChild(div);
  });
}

let paramValues = {};
function renderParams(schema) {
  if (!schema || !schema.length) return;
  document.getElementById('paramsCard').style.display = 'block';
  const box = document.getElementById('paramsList'); box.textContent = '';
  schema.forEach(p => {
    paramValues[p.name] = p.default;
    const wrap = document.createElement('div'); wrap.style.margin = '8px 0';
    const header = document.createElement('div'); header.className = 'row';
    const lbl = document.createElement('label'); lbl.textContent = String(p.name);
    const valSpan = document.createElement('span'); valSpan.textContent = String(p.default);
    header.appendChild(lbl); header.appendChild(valSpan);
    wrap.appendChild(header);
    let inp;
    if (p.kind === 'choice') {
      inp = document.createElement('select');
      p.choices.forEach((c, idx) => {
        const o = document.createElement('option');
        o.value = String(idx);
        o.textContent = String(c);
        if (c === p.default) o.selected = true;
        inp.appendChild(o);
      });
      inp.onchange = () => {
        const chosen = p.choices[Number(inp.value)];
        paramValues[p.name] = chosen;
        valSpan.textContent = String(chosen);
        triggerRebuild();
      };
    } else if (p.kind === 'bool') {
      inp = document.createElement('input'); inp.type = 'checkbox'; inp.checked = Boolean(p.default);
      inp.onchange = () => { paramValues[p.name] = inp.checked; valSpan.textContent = String(inp.checked); triggerRebuild(); };
    } else if (p.kind === 'int' || p.kind === 'float') {
      inp = document.createElement('input'); inp.type = 'range'; inp.min = p.min; inp.max = p.max; inp.step = p.step; inp.value = p.default;
      inp.oninput = () => { valSpan.textContent = inp.value; };
      inp.onchange = () => { paramValues[p.name] = p.kind === 'int' ? parseInt(inp.value, 10) : parseFloat(inp.value); triggerRebuild(); };
    } else {
      inp = document.createElement('input'); inp.type = 'text'; inp.value = p.default;
      inp.onchange = () => { paramValues[p.name] = inp.value; valSpan.textContent = inp.value; triggerRebuild(); };
    }
    wrap.appendChild(inp); box.appendChild(wrap);
  });
}

async function triggerRebuild() {
  const st = document.getElementById('paramStatus'); st.textContent = 'Rebuilding...';
  const res = await fetch('/api/rebuild', {
    method: 'POST',
    headers: {'Content-Type':'application/json', 'X-PPP-Token': CSRF_TOKEN},
    body: JSON.stringify(paramValues)
  });
  const data = await res.json();
  if (!res.ok) { st.textContent = data.error || 'Rebuild failed'; return; }
  st.textContent = '';
  uploadMesh(data.mesh);
  renderFindings(data.findings);
}

async function init() {
  const res = await fetch('/api/scene');
  const data = await res.json();
  document.getElementById('title').textContent = data.title || 'Panda Panda Panda Viewer';
  uploadMesh(data.mesh);
  renderFindings(data.findings);
  renderParams(data.params);
}
init();
</script>
</body>
</html>
"""


class _ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


def _receipt_inspect_kwargs(
    rcpt: Dict[str, Any],
    *,
    material: Optional[str],
    printer: Optional[str],
    nozzle_mm: Optional[float],
) -> Dict[str, Any]:
    """Build inspect_cad kwargs from a saved receipt while applying explicit target overrides."""
    kwargs: Dict[str, Any] = {}
    if isinstance(rcpt.get("profile"), str) and rcpt["profile"].strip():
        kwargs["profile"] = rcpt["profile"].strip()

    effective_material = (
        material.strip().lower()
        if isinstance(material, str) and material.strip()
        else str(rcpt.get("material") or "pla").strip().lower()
    )
    kwargs["material"] = effective_material

    effective_printer = printer if printer is not None else rcpt.get("printer")
    if effective_printer is not None:
        kwargs["printer"] = str(effective_printer)

    rcpt_nozzle: Optional[float] = None
    if rcpt.get("nozzle_mm") is not None:
        try:
            rcpt_nozzle = float(rcpt["nozzle_mm"])
        except (TypeError, ValueError):
            rcpt_nozzle = None
    effective_nozzle = float(nozzle_mm) if nozzle_mm is not None else rcpt_nozzle
    if effective_nozzle is not None:
        kwargs["nozzle_mm"] = effective_nozzle

    if rcpt.get("min_wall_mm") is not None:
        try:
            rcpt_min_wall = float(rcpt["min_wall_mm"])
            is_custom_min_wall = rcpt_nozzle is None or abs(rcpt_min_wall - round(2.5 * rcpt_nozzle, 3)) > 1e-6
            if nozzle_mm is None or is_custom_min_wall:
                kwargs["min_wall_mm"] = rcpt_min_wall
        except (TypeError, ValueError):
            pass

    if rcpt.get("overhang_limit_deg") is not None:
        try:
            kwargs["overhang_limit_deg"] = float(rcpt["overhang_limit_deg"])
        except (TypeError, ValueError):
            pass

    hw_specs = rcpt.get("hardware_specs")
    if isinstance(hw_specs, list):
        hw_ids = [str(item["id"]).strip() for item in hw_specs if isinstance(item, dict) and item.get("id")]
        if hw_ids:
            kwargs["hardware"] = hw_ids

    # Acceptance belongs only to the exact saved mesh and target, never to a rebuild.
    return kwargs


def build_viewer_state(
    model_path: Optional[Path],
    findings_path: Optional[Path] = None,
    script_path: Optional[Path] = None,
    fn_name: str = "build",
    material: Optional[str] = None,
    printer: Optional[str] = None,
    nozzle_mm: Optional[float] = None,
) -> Dict[str, Any]:
    """Load scene + printability findings + optional parametric schema into server state."""
    tmp_dir: Optional[tempfile.TemporaryDirectory] = None
    params_schema: List[Dict[str, Any]] = []
    effective_material = (material or "pla").strip().lower()
    effective_printer = printer
    effective_nozzle = nozzle_mm
    inspect_defaults: Dict[str, Any] = {}

    try:
        if script_path is not None:
            params_schema = extract_parametric_schema(script_path, fn_name=fn_name)
            if model_path is None:
                tmp_dir = tempfile.TemporaryDirectory(prefix="ppp_viewer_")
                model_path = Path(tmp_dir.name) / f"{script_path.stem}.stl"
                ok, err = rebuild_parametric_script(script_path, {}, model_path, fn_name=fn_name)
                if not ok:
                    raise RuntimeError(f"Initial build of {script_path.name} failed: {err}")

        if model_path is None:
            raise ValueError("Provide either --input MODEL or --script PART.py")

        scene = bambu_cad_preview._load_scene(model_path)
        mesh_buf = _pack_scene_buffers(scene)

        use_saved_receipt = False
        loaded_rcpt: Optional[Dict[str, Any]] = None
        if findings_path is not None and findings_path.is_file():
            loaded_rcpt = json.loads(findings_path.read_text(encoding="utf-8"))
            printer_ok = True
            if printer is not None:
                want_printer = bambu_printers.get_printer(printer).key
                printer_ok = str(loaded_rcpt.get("printer") or "").strip().lower() == want_printer
            nozzle_ok = True
            if nozzle_mm is not None:
                try:
                    nozzle_ok = abs(float(loaded_rcpt.get("nozzle_mm")) - float(nozzle_mm)) < 1e-6
                except (TypeError, ValueError):
                    nozzle_ok = False
            material_ok = True
            if material is not None:
                rcpt_mat = loaded_rcpt.get("material")
                material_ok = rcpt_mat is not None and str(rcpt_mat).strip().lower() == material.strip().lower()
            inspect_defaults = _receipt_inspect_kwargs(
                loaded_rcpt,
                material=material,
                printer=printer,
                nozzle_mm=nozzle_mm,
            )
            effective_material = str(inspect_defaults.get("material") or effective_material)
            effective_printer = inspect_defaults.get("printer")
            effective_nozzle = inspect_defaults.get("nozzle_mm")
            if (printer_ok and nozzle_ok and material_ok
                    and loaded_rcpt.get("input_sha256") == bambu_cad_preview.sha256_file(model_path)):
                findings = loaded_rcpt.get("findings") or []
                use_saved_receipt = True

        if not use_saved_receipt:
            with tempfile.TemporaryDirectory(prefix="ppp_inspect_") as td:
                inspect_kwargs: Dict[str, Any] = dict(inspect_defaults)
                inspect_kwargs.update(
                    {
                        "render_png": False,
                        "receipt_path": Path(td) / "receipt.json",
                        "material": effective_material,
                        "printer": effective_printer,
                    }
                )
                if effective_nozzle is not None:
                    inspect_kwargs["nozzle_mm"] = effective_nozzle
                rcpt = bambu_cad_preview.inspect_cad(model_path, **inspect_kwargs)
                findings = rcpt.get("findings") or []
    except Exception:
        if tmp_dir is not None:
            tmp_dir.cleanup()
        raise

    return {
        "title": model_path.name,
        "model_path": model_path,
        "script_path": script_path,
        "fn_name": fn_name,
        "material": effective_material,
        "printer": effective_printer,
        "nozzle_mm": effective_nozzle,
        "_inspect_defaults": inspect_defaults,
        "params": params_schema,
        "mesh": mesh_buf,
        "findings": findings,
        "csrf_token": secrets.token_urlsafe(16),
        "_tmp_dir": tmp_dir,
        "_lock": threading.Lock(),
    }


def make_viewer_server(state: Dict[str, Any], host: str = "127.0.0.1", port: int = 0) -> _ReusableTCPServer:
    """Create a localhost-only HTTP server serving the offline WebGL2 workbench."""
    csrf_token = str(state.setdefault("csrf_token", secrets.token_urlsafe(16)))
    rendered_html = _VIEWER_HTML.replace("__PPP_CSRF_TOKEN__", json.dumps(csrf_token)).encode("utf-8")
    allowed_param_names = {p["name"] for p in (state.get("params") or [])}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _valid_local_host(self) -> bool:
            raw_host = (self.headers.get("Host") or "").strip().lower()
            hostname = raw_host.split(":", 1)[0]
            return hostname in ("127.0.0.1", "localhost", "")

        def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if not self._valid_local_host():
                self._send_json(403, {"error": "Forbidden host header"})
                return
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(rendered_html)))
                self.end_headers()
                self.wfile.write(rendered_html)
                return
            if self.path == "/api/scene":
                with state["_lock"]:
                    payload = {
                        "title": state["title"],
                        "mesh": state["mesh"],
                        "findings": state["findings"],
                        "params": state["params"],
                    }
                self._send_json(200, payload)
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._valid_local_host():
                self._send_json(403, {"error": "Forbidden host header"})
                return
            if self.headers.get("Origin") not in (None, "http://" + self.headers.get("Host", "")):
                self._send_json(403, {"error": "Forbidden origin"})
                return
            if self.path != "/api/rebuild":
                self._send_json(404, {"error": "not found"})
                return
            if state["script_path"] is None:
                self._send_json(400, {"error": "Viewer was not launched with --script"})
                return
            if (self.headers.get("X-PPP-Token") or "").strip() != csrf_token:
                self._send_json(403, {"error": "Missing or invalid X-PPP-Token"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length header"})
                return
            if length < 0 or length > MAX_REBUILD_BODY_BYTES:
                self._send_json(413, {"error": f"Request body exceeds {MAX_REBUILD_BODY_BYTES} byte limit"})
                return
            body = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
            try:
                raw_params = json.loads(body)
            except json.JSONDecodeError as exc:
                self._send_json(400, {"error": f"Invalid JSON: {exc}"})
                return
            if not isinstance(raw_params, dict):
                self._send_json(400, {"error": "Parameters payload must be a JSON object"})
                return
            unknown = [k for k in raw_params if k not in allowed_param_names]
            if unknown:
                self._send_json(400, {"error": f"Unknown parameter(s): {', '.join(sorted(unknown))}"})
                return
            params = {k: raw_params[k] for k in raw_params if k in allowed_param_names}
            with state["_lock"]:
                with tempfile.TemporaryDirectory(prefix="ppp_rebuild_") as td:
                    out_stl = Path(td) / f"{state['script_path'].stem}.stl"
                    ok, err = rebuild_parametric_script(
                        state["script_path"], params, out_stl, fn_name=state["fn_name"]
                    )
                    if not ok:
                        code = 504 if (err and "timed out" in err.lower()) else 400
                        self._send_json(code, {"error": err})
                        return
                    scene = bambu_cad_preview._load_scene(out_stl)
                    mesh_buf = _pack_scene_buffers(scene)
                    inspect_kwargs: Dict[str, Any] = dict(state.get("_inspect_defaults") or {})
                    inspect_kwargs.update(
                        {
                            "render_png": False,
                            "receipt_path": Path(td) / "receipt.json",
                            "material": state["material"],
                            "printer": state.get("printer"),
                        }
                    )
                    if state.get("nozzle_mm") is not None:
                        inspect_kwargs["nozzle_mm"] = state["nozzle_mm"]
                    rcpt = bambu_cad_preview.inspect_cad(out_stl, **inspect_kwargs)
                    state["mesh"] = mesh_buf
                    state["findings"] = rcpt.get("findings") or []
                    self._send_json(200, {"mesh": mesh_buf, "findings": state["findings"]})

    return _ReusableTCPServer((host, port), Handler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Offline localhost WebGL2 3D viewer for .3mf/.stl/.npz and parametric scripts.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_srv = sub.add_parser("serve", help="Serve an interactive offline 3D viewer on 127.0.0.1.")
    p_srv.add_argument("--input", default=None, help="Path to .3mf, .stl, or .npz model.")
    p_srv.add_argument("--findings", default=None, help="Optional cad-preview-receipt.json with precomputed findings.")
    p_srv.add_argument("--script", default=None, help="Optional parametric Python part script exposing build(out_path=..., ...).")
    p_srv.add_argument("--fn", default="build", help="Function name in --script (default build).")
    p_srv.add_argument(
        "--material",
        choices=tuple(bambu_cad_preview.MATERIAL_SHRINK_FACTOR.keys()),
        default=None,
    )
    p_srv.add_argument("--printer", default=None, help="Target Bambu printer key (e.g. p2s, x1c, p1s, a1_mini, h2d).")
    p_srv.add_argument("--nozzle", type=float, default=None, help="Target nozzle diameter in mm (e.g. 0.2, 0.4, 0.6, 0.8).")
    p_srv.add_argument("--port", type=int, default=0, help="Localhost port (default 0 for auto-pick).")
    p_srv.add_argument("--open", action="store_true", help="Open default browser automatically.")

    args = parser.parse_args(argv)
    if args.command == "serve":
        try:
            state = build_viewer_state(
                model_path=Path(args.input) if args.input else None,
                findings_path=Path(args.findings) if args.findings else None,
                script_path=Path(args.script) if args.script else None,
                fn_name=args.fn,
                material=args.material,
                printer=args.printer,
                nozzle_mm=args.nozzle,
            )
            server = make_viewer_server(state, host="127.0.0.1", port=args.port)
            actual_port = server.server_address[1]
            url = f"http://127.0.0.1:{actual_port}/"
            print(json.dumps({"url": url, "title": state["title"], "findings": len(state["findings"])}, indent=2), flush=True)
            if args.open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
                if state.get("_tmp_dir") is not None:
                    state["_tmp_dir"].cleanup()
            return 0
        except Exception as exc:
            print(json.dumps({"error": str(exc)}, indent=2))
            return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
