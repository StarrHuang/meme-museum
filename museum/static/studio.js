(() => {
  const root = document.querySelector('.atelier');
  const canvas = document.getElementById('studio-canvas');
  if (!root || !canvas) return;
  const ctx = canvas.getContext('2d');
  const objects = [];
  let selected = null;
  let drag = null;
  let sourceImage = null;
  const labels = JSON.parse(root.dataset.aux || '{}');
  let createdWithAi = false;
  let sourceSlug = root.dataset.selected;
  const artSrc = document.querySelector(`[data-work="${root.dataset.selected}"]`)?.dataset.imageUrl;
  const image = new Image();
  image.crossOrigin = 'anonymous';
  image.onload = () => { sourceImage = image; draw(); };
  if (artSrc) image.src = artSrc;
  const status = (message) => { document.getElementById('canvas-status').textContent = message; };
  const draw = (pulse = 0, frame = sourceImage, guides = true) => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (frame) {
      const pixelArt = Boolean(root.dataset.exportCredit);
      ctx.fillStyle = pixelArt ? '#f9edc7' : '#fff';
      ctx.fillRect(0, 0, 900, 900);
      ctx.imageSmoothingEnabled = !pixelArt;
      const scale = (pixelArt ? 715 : 900) * (1 + pulse * .006) / Math.max(frame.naturalWidth, frame.naturalHeight);
      const w = frame.naturalWidth * scale;
      const h = frame.naturalHeight * scale;
      ctx.drawImage(frame, (900-w)/2, (900-h)/2, w, h);
    }
    for (const item of objects) {
      ctx.save();
      if (item.type === 'text') {
        ctx.font = `700 ${item.size}px "DM Sans", sans-serif`;
        ctx.textBaseline = 'middle';
        ctx.lineWidth = Math.max(3, item.size * .1);
        ctx.strokeStyle = 'rgba(15,27,43,.8)';
        ctx.fillStyle = item.color || '#fff4d9';
        ctx.shadowColor = '#10202f'; ctx.shadowBlur = 8;
        ctx.strokeText(item.text, item.x, item.y);
        ctx.fillText(item.text, item.x, item.y);
        const width = ctx.measureText(item.text).width;
        if (guides && item === selected) { ctx.shadowBlur = 0; ctx.strokeStyle = '#b8f0d8'; ctx.lineWidth = 2; ctx.strokeRect(item.x - 8, item.y - item.size * .72, width + 16, item.size * 1.45); }
      } else if (item.type === 'image') {
        const w = item.w * (1 + pulse * .008); const h = item.h * (1 + pulse * .008);
        ctx.drawImage(item.image, item.x, item.y, w, h);
        if (guides && item === selected) { ctx.strokeStyle = '#b8f0d8'; ctx.lineWidth = 3; ctx.strokeRect(item.x - 2, item.y - 2, w + 4, h + 4); }
      }
      ctx.restore();
    }
    const caption = document.getElementById('caption-input').value.trim();
    if (caption) {
      ctx.save(); ctx.font = '600 34px "DM Sans", sans-serif'; ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
      ctx.fillStyle = '#17253a'; ctx.globalAlpha = .82; ctx.fillRect(38, 790, 824, 72);
      ctx.globalAlpha = 1; ctx.fillStyle = '#fff5da'; ctx.fillText(caption, 58, 844, 780); ctx.restore();
    }
    if (root.dataset.exportCredit) {
      ctx.fillStyle = '#243521';
      ctx.font = '19px sans-serif';
      ctx.fillText(root.dataset.exportCredit, 32, 886);
    }
  };
  const point = (event) => { const rect = canvas.getBoundingClientRect(); return { x: (event.clientX - rect.left) * 900 / rect.width, y: (event.clientY - rect.top) * 900 / rect.height }; };
  const hit = (p) => [...objects].reverse().find(item => item.type === 'text' ? p.x >= item.x - 8 && p.x < item.x + Math.max(80, item.text.length * item.size * .55) && p.y >= item.y - item.size && p.y < item.y + item.size / 2 : p.x >= item.x && p.x <= item.x + item.w && p.y >= item.y && p.y <= item.y + item.h);
  canvas.addEventListener('pointerdown', (event) => { const p = point(event); selected = hit(p); drag = selected ? { item: selected, dx: p.x - selected.x, dy: p.y - selected.y } : null; syncSelected(); draw(); canvas.setPointerCapture(event.pointerId); });
  canvas.addEventListener('pointermove', (event) => { if (!drag) return; const p = point(event); drag.item.x = p.x - drag.dx; drag.item.y = p.y - drag.dy; draw(); });
  canvas.addEventListener('pointerup', () => { drag = null; });
  const syncSelected = () => { const text = document.getElementById('item-text'); const size = document.getElementById('item-size'); text.disabled = !selected || selected.type !== 'text'; size.disabled = !selected; if (selected?.type === 'text') text.value = selected.text; if (selected) size.value = selected.size; };
  document.getElementById('add-text').addEventListener('click', () => { selected = { type: 'text', text: 'Your message', x: 110, y: 180 + objects.length * 62, size: 48 }; objects.push(selected); syncSelected(); draw(); });
  document.getElementById('item-text').addEventListener('input', (e) => { if (selected?.type === 'text') { selected.text = e.target.value; draw(); } });
  document.getElementById('item-size').addEventListener('input', (e) => { if (selected) { selected.size = Number(e.target.value); if (selected.type === 'image') { selected.w = selected.baseW * selected.size / 100; selected.h = selected.baseH * selected.size / 100; } draw(); } });
  document.getElementById('remove-item').addEventListener('click', () => { const i = objects.indexOf(selected); if (i >= 0) objects.splice(i, 1); selected = null; syncSelected(); draw(); });
  document.getElementById('caption-input').addEventListener('input', () => draw());
  document.getElementById('image-input').addEventListener('change', async (event) => {
    const file = event.target.files[0]; if (!file) return;
    if (!/^image\/(png|jpeg|webp)$/.test(file.type) || file.size > 5_000_000) { status(labels.image_type); event.target.value = ''; return; }
    if (!document.getElementById('source-ok').checked) { status(labels.confirm_source); event.target.value = ''; return; }
    status(labels.preflight_wait);
    try {
      const sourceData = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(new Error(labels.preflight_failed)); reader.readAsDataURL(file); });
      const response = await fetch(root.dataset.preflightUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ image: sourceData, source_permission: true }) });
      const result = await response.json();
      if (!response.ok || typeof result.image !== 'string') throw new Error(labels.preflight_failed);
      const reviewed = new Image();
      reviewed.onload = () => { if (!reviewed.width || !reviewed.height || reviewed.width > 10000 || reviewed.height > 10000 || reviewed.width * reviewed.height > 20000000) { status(labels.image_size); return; } const ratio = Math.min(1, 340 / reviewed.width, 340 / reviewed.height); const baseW = reviewed.width * ratio; const baseH = reviewed.height * ratio; selected = { type: 'image', image: reviewed, x: 280, y: 270, w: baseW, h: baseH, baseW, baseH, size: 100 }; objects.push(selected); syncSelected(); draw(); status(labels.image_added); };
      reviewed.onerror = () => status(labels.preflight_failed);
      reviewed.src = result.image;
    } catch { status(labels.preflight_failed); } finally { event.target.value = ''; }
  });
  document.getElementById('download-png').addEventListener('click', () => { draw(0,sourceImage,false); const link = document.createElement('a'); link.download = 'meme-studio-remix.png'; link.href = canvas.toDataURL('image/png'); link.click(); draw(); });
  document.getElementById('export-gif').addEventListener('click', async (event) => {
    const button = event.currentTarget; button.disabled = true; status(labels.gif_wait);
    try {
      const frames = [];
      const animation = await Promise.all(JSON.parse(root.dataset.frames || '[]').map(async url => {
        const frame = new Image();
        frame.src = url;
        await frame.decode();
        return frame;
      }));
      for (let i = 0; i < (animation.length || 6); i++) {
        draw(animation.length ? 0 : (Math.sin(i * Math.PI / 3) + 1) / 2, animation[i] || sourceImage, false);
        frames.push(canvas.toDataURL('image/png'));
      }
      const response = await fetch(root.dataset.gifUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ frames }) });
      if (!response.ok) throw new Error((await response.json()).error || 'GIF export failed.');
      const blob = await response.blob(); const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'meme-studio-remix.gif'; link.click(); URL.revokeObjectURL(link.href); status(labels.gif_saved);
    } catch (error) { status(error.message); } finally { button.disabled = false; draw(); }
  });
  const allowAi = document.getElementById('allow-ai');
  const makeAi = document.getElementById('make-ai');
  allowAi.addEventListener('change', () => { makeAi.hidden = !allowAi.checked; });
  makeAi.addEventListener('click', async () => {
    if (!document.getElementById('source-ok').checked) { status(labels.confirm_source); return; }
    if (sourceSlug === null) { status(labels.ai_restricted); return; }
    try {
      makeAi.disabled = true;
      const response = await fetch(root.dataset.aiUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ source_slug: sourceSlug, source_permission: true, allow_ai: true, prompt: document.getElementById('ai-prompt').value.trim() }) });
      const result = await response.json();
      if (!response.ok) { document.getElementById('ai-note').hidden = false; status(result.error); return; }
      const variation = new Image(); variation.onload = () => { createdWithAi = true; selected = { type: 'image', image: variation, x: 250, y: 250, w: 400, h: 400, baseW: 400, baseH: 400, size: 100 }; objects.push(selected); syncSelected(); draw(); }; variation.src = result.image;
    } catch (error) { status(error.message); } finally { makeAi.disabled = false; }
  });
  document.querySelectorAll('.submit-work, .workbench-foot a').forEach((link) => link.addEventListener('click', (event) => {
    if (!document.getElementById('source-ok').checked) { event.preventDefault(); status(labels.confirm_source); return; }
    draw(0,sourceImage,false);
    sessionStorage.setItem('museum:studio-work', JSON.stringify({
      image: canvas.toDataURL('image/png'),
      title: document.getElementById('work-title').value.trim() || `${document.getElementById('caption-input').value.trim() || root.dataset.workTitle} remix`,
      body: document.getElementById('caption-input').value.trim() || 'A community remix created in the Museum Atelier.',
      source_slug: sourceSlug,
      entry_slug: root.dataset.entrySlug,
      license: root.dataset.license,
      source_permission: true,
      source_allow_remix: root.dataset.sourceRemix === 'true',
      source_allow_ai: root.dataset.sourceAi === 'true',
      source_allow_story: root.dataset.sourceStory === 'true',
      created_with_ai: createdWithAi
    }));
  }));
  syncSelected();
})();
