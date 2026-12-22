// The editor serves this module with the legacy viewer's meshProgram shader.
// Orthographic projection is shared by the GPU, static views and picking.
const axes = [0, 1, 2];
const dot = (a,b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
const minus = (a,b) => a.map((v,i) => v-b[i]);
function normal(a,b,c) {
  const [x,y,z] = minus(b,a), [u,v,w] = minus(c,a);
  const n = [y*w-z*v, z*u-x*w, x*v-y*u];
  const length = Math.hypot(...n) || 1;
  return n.map(t => t/length);
}

export function bounds(instances) {
  if (!instances.length) return [[-60,-40,0],[60,40,0]];
  return [Math.min,Math.max].map((fn,k) => axes.map(i => fn(...instances.map(b => b.bounds_mm[k][i]))));
}

export function camera() {
  return {yaw: .53, pitch: .65, zoom: 1, cut: -1, fraction: .5};
}

export class Renderer {
  constructor(canvas, floor, overlay) {
    this.canvas = canvas;
    this.floor = floor;
    this.overlay = overlay;
    const gl = this.gl = canvas.getContext('webgl2', {antialias:true, alpha:true});
    if (!gl) return;
    this.program = meshProgram(gl);
    gl.useProgram(this.program);
    gl.enable(gl.DEPTH_TEST);
    this.buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    ['aPos','aNrm','aCol'].forEach((name,i) => {
      const index = gl.getAttribLocation(this.program, name);
      gl.enableVertexAttribArray(index);
      gl.vertexAttribPointer(index, 3, gl.FLOAT, false, 36, i*12);
    });
  }

  set(instances, selected = {}) {
    this.instances = instances;
    this.selection = selected;
    if (!this.gl) return;
    const count = this.count = instances.reduce((n,b) => n+b.faces.length*3,0);
    const data = new Float32Array(count*9);
    let offset = 0;
    for (const body of instances) {
      const rgb = body.color.slice(1).match(/../g).map(h => parseInt(h,16)/255);
      const [lo,hi] = body.bounds_mm;
      body.faces.forEach((face,i) => {
        const points = face.map(j => body.vertices[j]);
        const n = normal(...points);
        const chosen = selected.instance === body.id && (!selected.feature || selected.feature === body.triangle_features[i]);
        const color = chosen ? [.24,.73,.78] : rgb;
        for (const p of points) {
          const light = .75 + .3 * (p[2]-lo[2])/(hi[2]-lo[2] || 1);
          data.set(p, offset);
          data.set(n, offset+3);
          for (let k=0; k<3; k++) data[offset+6+k] = color[k]*light;
          offset += 9;
        }
      });
    }
    this.gl.bufferData(this.gl.ARRAY_BUFFER, data, this.gl.STATIC_DRAW);
  }

  draw(view, box, pin) {
    const {yaw,pitch,zoom,cut,fraction} = view;
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    if (!w || !h || !this.instances) return;
    const dpr = this.gl ? Math.min(devicePixelRatio, 2) : 1;
    for (const c of [this.floor,this.canvas,this.overlay]) {
      if (c.width !== Math.round(w*dpr)) c.width = Math.round(w*dpr);
      if (c.height !== Math.round(h*dpr)) c.height = Math.round(h*dpr);
    }
    const [lo,hi] = box, size = minus(hi,lo);
    const center = lo.map((v,i) => v + size[i]/2);
    const s = Math.sin(yaw), c = Math.cos(yaw), a = Math.sin(pitch), b = Math.cos(pitch);
    const right = [c,s,0], up = [-s*a,c*a,b], eye = [s*b,-c*b,a];
    const extent = vec => dot(size,vec.map(Math.abs)) || 1;
    const scale = zoom*Math.min(.84*w/extent(right), .68*h/extent(up));
    this.project = p => {
      const d = minus(p,center);
      return [w/2+scale*dot(right,d),h/2-scale*dot(up,d),dot(eye,d)];
    };
    this.cut = cut;
    this.limit = cut === -1 ? 0 : lo[cut]+size[cut]*fraction;
    this.ground(lo,hi,w,h,dpr,scale,right,up);
    const ctx = this.overlay.getContext('2d');
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,w,h);
    const gl = this.gl;
    if (gl) {
      const m = new Float32Array(16);
      const factors = [2*scale/w,2*scale/h,-1/(Math.hypot(...size)||1)];
      [right,up,eye].forEach((axis,i) => {
        for (let j=0;j<3;j++) m[j*4+i] = axis[j]*factors[i];
        m[12+i] = -dot(axis,center)*factors[i];
      });
      m[15] = 1;
      const uniform = name => gl.getUniformLocation(this.program,name);
      gl.uniformMatrix4fv(uniform('uMVP'),false,m);
      gl.uniform3fv(uniform('uEye'),eye);
      gl.uniform1i(uniform('uCutAxis'),cut);
      gl.uniform1f(uniform('uCutVal'),this.limit);
      gl.viewport(0,0,this.canvas.width,this.canvas.height);
      gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      gl.drawArrays(gl.TRIANGLES,0,this.count);
    } else this.rasterize();
    if (pin) {
      const [x,y] = this.project(pin);
      ctx.fillStyle = '#e34c30'; ctx.strokeStyle = '#fff'; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.arc(x,y,7,0,Math.PI*2); ctx.fill(); ctx.stroke();
    }
  }

  ground(lo,hi,w,h,dpr,scale,right,up) {
    const ctx = this.floor.getContext('2d');
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,w,h);
    const [x,y] = this.project([lo[0],lo[1],lo[2]]);
    ctx.save();
    ctx.transform(right[0],-up[0],right[1],-up[1],x,y);
    const width = scale*(hi[0]-lo[0]), depth = scale*(hi[1]-lo[1]);
    // Project a soft contact shadow under each body's footprint.
    for (const body of this.instances) {
      const [a,b] = body.bounds_mm;
      const r = scale*Math.min(b[0]-a[0],b[1]-a[1])*.13;
      ctx.filter = `blur(${Math.min(26, r*.55)*dpr}px)`;
      ctx.fillStyle = 'rgba(27,49,48,.30)';
      ctx.beginPath();
      ctx.roundRect((a[0]-lo[0])*scale+width*.01,(a[1]-lo[1])*scale-depth*.018,
        (b[0]-a[0])*scale,(b[1]-a[1])*scale,r);
      ctx.fill();
    }
    ctx.restore();
    if (w<430) return;
    ctx.lineWidth = 2; ctx.font = 'bold 11px system-ui'; ctx.textAlign = 'center';
    axes.forEach(i => {
      ctx.strokeStyle = ctx.fillStyle = ['#c35343','#438066','#457aba'][i];
      const x=58, y=h-46, dx=right[i], dy=-up[i];
      ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x+26*dx,y+26*dy); ctx.stroke();
      ctx.fillText('XYZ'[i],x+36*dx,y+36*dy+4);
    });
  }

  // Evaluate only the pointer pixel for picking, or all covered pixels for
  // the static Canvas fallback. In both cases the closest triangle wins.
  rasterize(pointer) {
    const {width,height} = this.canvas;
    const ctx = pointer ? null : this.canvas.getContext('2d');
    const image = ctx?.createImageData(width,height);
    const z = new Float32Array(pointer ? 1 : width*height).fill(-Infinity);
    let hit;
    for (const body of this.instances) {
      const projected = body.vertices.map(this.project);
      const base = body.color.slice(1).match(/../g).map(h => parseInt(h,16));
      body.faces.forEach(([i,j,k],index) => {
        const [ax,ay,az] = projected[i], [bx,by,bz] = projected[j], [cx,cy,cz] = projected[k];
        const area = (by-cy)*(ax-cx)+(cx-bx)*(ay-cy);
        if (!area) return;
        const x0 = pointer ? pointer[0] : Math.max(0,Math.ceil(Math.min(ax,bx,cx)));
        const x1 = pointer ? x0 : Math.min(width-1,Math.max(ax,bx,cx));
        const y0 = pointer ? pointer[1] : Math.max(0,Math.ceil(Math.min(ay,by,cy)));
        const y1 = pointer ? y0 : Math.min(height-1,Math.max(ay,by,cy));
        const feature = body.triangle_features[index];
        const a = body.vertices[i], b = body.vertices[j], c = body.vertices[k];
        const component = (d,u,v) => a[d]*u+b[d]*v+c[d]*(1-u-v);
        const selected = this.selection.instance === body.id && (!this.selection.feature || this.selection.feature === feature);
        const rgb = selected ? [64,186,197] : base;
        const light = pointer ? 1 : .7+.6*dot(normal(a,b,c),[.35,-.45,.76]);
        for (let y=y0;y<=y1;y++) for (let x=x0;x<=x1;x++) {
          const u = ((by-cy)*(x-cx)+(cx-bx)*(y-cy))/area;
          const v = ((cy-ay)*(x-cx)+(ax-cx)*(y-cy))/area;
          if (u<0 || v<0 || u+v>1 || (this.cut>=0 && component(this.cut,u,v)>this.limit)) continue;
          const depth = u*az+v*bz+(1-u-v)*cz, p = pointer ? 0 : y*width+x;
          if (depth<=z[p]) continue;
          z[p] = depth;
          if (pointer) hit = {instance:body.id, feature, point:axes.map(d=>component(d,u,v))};
          else {
            for (let d=0;d<3;d++) image.data[4*p+d] = rgb[d]*light;
            image.data[4*p+3] = 255;
          }
        }
      });
    }
    if (image) ctx.putImageData(image,0,0);
    return hit;
  }
}
