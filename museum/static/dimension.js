(() => {
  const canvas = document.getElementById('moth-viewer');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const zoomSlider = document.getElementById('zoom-control');
  const autoRotate = document.getElementById('auto-rotate');
  const palette = { wing: '#67cbb4', wingLight: '#b7f3d9', wingDark: '#378da0', body: '#d9c9a9', face: '#263750', scarf: '#f1a264', gold: '#f4d271', glow: '#b7f6df', outline: '#16283d' };
  let yaw = -.12;
  let pitch = -.08;
  let zoom = 1;
  let drag = null;
  let animation = 0;
  const center = { x: canvas.width / 2, y: canvas.height * .53 };

  function rotate(point) {
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cx = Math.cos(pitch), sx = Math.sin(pitch);
    const x = point.x * cy + point.z * sy;
    const z1 = -point.x * sy + point.z * cy;
    const y = point.y * cx - z1 * sx;
    return { x, y, z: point.y * sx + z1 * cx };
  }

  function project(point) {
    const p = rotate(point);
    const perspective = 5.2 / Math.max(2.2, 5.2 - p.z);
    const scale = 178 * zoom * perspective;
    return { x: center.x + p.x * scale, y: center.y - p.y * scale, z: p.z };
  }

  function tint(hex, amount) {
    const value = Number.parseInt(hex.slice(1), 16);
    const channels = [value >> 16, value >> 8 & 255, value & 255].map(channel => Math.max(0, Math.min(255, Math.round(channel * amount))));
    return `rgb(${channels[0]} ${channels[1]} ${channels[2]})`;
  }

  function normalFor(a, b, c) {
    const ab = [b.x-a.x, b.y-a.y, b.z-a.z], ac = [c.x-a.x, c.y-a.y, c.z-a.z];
    const n = [ab[1]*ac[2]-ab[2]*ac[1], ab[2]*ac[0]-ab[0]*ac[2], ab[0]*ac[1]-ab[1]*ac[0]];
    const length = Math.hypot(...n) || 1;
    return n.map(value => value / length);
  }

  function addSphere(faces, cx, cy, cz, rx, ry, rz, color, rings = 12, slices = 20) {
    for (let row = 0; row < rings; row += 1) {
      const v0 = -Math.PI / 2 + Math.PI * row / rings;
      const v1 = -Math.PI / 2 + Math.PI * (row + 1) / rings;
      for (let col = 0; col < slices; col += 1) {
        const u0 = Math.PI * 2 * col / slices;
        const u1 = Math.PI * 2 * (col + 1) / slices;
        const at = (v, u) => ({ x: cx + rx * Math.cos(v) * Math.cos(u), y: cy + ry * Math.sin(v), z: cz + rz * Math.cos(v) * Math.sin(u) });
        const a = at(v0, u0), b = at(v0, u1), c = at(v1, u1), d = at(v1, u0);
        faces.push({ points: [a, b, c], color }, { points: [a, c, d], color });
      }
    }
  }

  function addWing(faces, lines, sign) {
    const contour = [[.22,.48],[.62,.88],[1.20,.91],[1.45,.52],[1.20,.16],[.92,-.05],[1.12,-.54],[.78,-.69],[.38,-.32]]
      .map(([x,y]) => ({ x: sign * x, y, z: -.12 }));
    const centerPoint = { x: sign * .72, y: .08, z: -.095 };
    contour.forEach((point, index) => faces.push({ points: [centerPoint, point, contour[(index + 1) % contour.length]], color: palette.wing }));
    const back = contour.map(point => ({ ...point, z: point.z - .1 }));
    back.forEach((point, index) => faces.push({ points: [point, back[(index + 1) % back.length], contour[index]], color: palette.wingDark }));
    lines.push({ points: [contour[0], contour[1], contour[2], contour[3], contour[4], contour[5], contour[6], contour[7], contour[8], contour[0]], color: palette.outline, width: 5 });
    lines.push({ points: [{x:sign*.31,y:.25,z:-.04},{x:sign*.86,y:.56,z:-.03},{x:sign*1.24,y:.63,z:-.03}], color: palette.wingLight, width: 3 });
    lines.push({ points: [{x:sign*.32,y:-.03,z:-.04},{x:sign*.79,y:-.18,z:-.03},{x:sign*1.01,y:-.49,z:-.03}], color: palette.wingLight, width: 3 });
  }

  function addCurve(lines, points, color, width) {
    const segments = [];
    for (let index = 0; index < points.length - 1; index += 1) {
      const a = project(points[index]), b = project(points[index + 1]);
      segments.push({ a, b });
    }
    lines.push({ projected: segments, color, width });
  }

  function buildModel() {
    const faces = [], lines = [];
    addWing(faces, lines, -1); addWing(faces, lines, 1);
    addSphere(faces, 0, -.08, .12, .36, .84, .34, palette.body, 18, 24);
    addSphere(faces, 0, .45, .34, .31, .29, .17, palette.face, 14, 22);
    addSphere(faces, -.105, .45, .5, .045, .08, .035, palette.glow, 10, 14);
    addSphere(faces, .105, .45, .5, .045, .08, .035, palette.glow, 10, 14);
    addSphere(faces, 0, .29, .49, .06, .035, .025, palette.gold, 8, 12);
    addSphere(faces, 0, .07, .39, .39, .15, .31, palette.scarf, 12, 24);
    addSphere(faces, 0, -.26, .39, .13, .13, .08, palette.gold, 10, 16);
    addSphere(faces, -.94, .43, -.04, .12, .12, .055, palette.gold, 10, 16);
    addSphere(faces, .94, .43, -.04, .12, .12, .055, palette.gold, 10, 16);
    addCurve(lines, [{x:-.15,y:.68,z:.06},{x:-.28,y:.9,z:.06},{x:-.54,y:1.14,z:.02},{x:-.77,y:1.12,z:.02}], palette.gold, 5);
    addCurve(lines, [{x:.15,y:.68,z:.06},{x:.28,y:.9,z:.06},{x:.54,y:1.14,z:.02},{x:.77,y:1.12,z:.02}], palette.gold, 5);
    addSphere(faces, -.78, 1.12, .02, .07, .07, .07, palette.glow, 10, 14);
    addSphere(faces, .78, 1.12, .02, .07, .07, .07, palette.glow, 10, 14);
    addCurve(lines, [{x:-.16,y:-.77,z:.04},{x:-.17,y:-1.04,z:.08}], palette.body, 9);
    addCurve(lines, [{x:.16,y:-.77,z:.04},{x:.17,y:-1.04,z:.08}], palette.body, 9);
    addCurve(lines, [{x:-.17,y:-1.04,z:.08},{x:-.31,y:-1.05,z:.1}], palette.scarf, 8);
    addCurve(lines, [{x:.17,y:-1.04,z:.08},{x:.31,y:-1.05,z:.1}], palette.scarf, 8);
    return { faces, lines };
  }

  function paint() {
    const width = canvas.width, height = canvas.height;
    const gradient = ctx.createLinearGradient(0, 0, 0, height);
    gradient.addColorStop(0, '#f5f4ed'); gradient.addColorStop(1, '#e7eadd');
    ctx.fillStyle = gradient; ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = '#d5dacd'; ctx.lineWidth = 1;
    for (let x = 70; x < width; x += 70) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, height); ctx.stroke(); }
    for (let y = 70; y < height; y += 70) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke(); }
    ctx.save(); ctx.globalAlpha = .25; ctx.fillStyle = '#8d967f'; ctx.beginPath(); ctx.ellipse(center.x, center.y + 205 * zoom, 210 * zoom, 20 * zoom, 0, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    const model = buildModel();
    const triangles = model.faces.map(face => {
      const worldNormal = normalFor(...face.points);
      const light = Math.max(.62, .88 + worldNormal[0] * -.15 + worldNormal[1] * .25 + worldNormal[2] * .28);
      const points = face.points.map(project);
      return { points, z: points.reduce((total, point) => total + point.z, 0) / 3, color: tint(face.color, light) };
    }).sort((a, b) => a.z - b.z);
    for (const face of triangles) {
      ctx.beginPath(); ctx.moveTo(face.points[0].x, face.points[0].y); ctx.lineTo(face.points[1].x, face.points[1].y); ctx.lineTo(face.points[2].x, face.points[2].y); ctx.closePath();
      ctx.fillStyle = face.color; ctx.fill();
    }
    for (const line of model.lines) {
      if (line.projected) {
        ctx.beginPath(); line.projected.forEach((segment, index) => { if (!index) ctx.moveTo(segment.a.x, segment.a.y); ctx.lineTo(segment.b.x, segment.b.y); });
      } else {
        const points = line.points.map(project); ctx.beginPath(); points.forEach((point, index) => { if (!index) ctx.moveTo(point.x, point.y); else ctx.lineTo(point.x, point.y); });
      }
      ctx.strokeStyle = line.color; ctx.lineWidth = line.width; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.stroke();
    }
    ctx.fillStyle = '#3f4a39'; ctx.font = '500 14px "DM Mono", monospace'; ctx.fillText('SIGNAL MOTH  /  STUDY 01', 32, 36);
  }

  canvas.addEventListener('pointerdown', event => { drag = { x: event.clientX, y: event.clientY, yaw, pitch }; canvas.setPointerCapture(event.pointerId); });
  canvas.addEventListener('pointermove', event => {
    if (!drag) return;
    yaw = drag.yaw + (event.clientX - drag.x) * .009;
    pitch = Math.max(-.9, Math.min(.9, drag.pitch + (event.clientY - drag.y) * .008)); paint();
  });
  canvas.addEventListener('pointerup', () => { drag = null; });
  canvas.addEventListener('pointercancel', () => { drag = null; });
  canvas.addEventListener('wheel', event => { event.preventDefault(); zoom = Math.max(.75, Math.min(1.4, zoom + (event.deltaY < 0 ? .04 : -.04))); zoomSlider.value = String(Math.round(zoom * 100)); paint(); }, { passive: false });
  canvas.addEventListener('keydown', event => {
    if (event.key === 'ArrowLeft') yaw -= .12;
    else if (event.key === 'ArrowRight') yaw += .12;
    else if (event.key === 'ArrowUp') pitch = Math.min(.9, pitch + .1);
    else if (event.key === 'ArrowDown') pitch = Math.max(-.9, pitch - .1);
    else return;
    event.preventDefault(); paint();
  });
  document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => {
    yaw = button.dataset.view === 'side' ? Math.PI / 2 : button.dataset.view === 'back' ? Math.PI : -.12;
    pitch = -.08; paint();
  }));
  document.getElementById('reset-view').addEventListener('click', () => { yaw = -.12; pitch = -.08; zoom = 1; zoomSlider.value = '100'; paint(); });
  zoomSlider.addEventListener('input', event => { zoom = Number(event.target.value) / 100; paint(); });
  autoRotate.addEventListener('change', () => {
    cancelAnimationFrame(animation);
    if (!autoRotate.checked) return;
    const tick = () => { if (!autoRotate.checked) return; yaw += .004; paint(); animation = requestAnimationFrame(tick); };
    animation = requestAnimationFrame(tick);
  });
  paint();
})();
