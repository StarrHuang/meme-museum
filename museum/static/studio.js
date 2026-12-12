(() => {
  const root = document.querySelector('.atelier');
  const canvas = document.getElementById('studio-canvas');
  if (!root || !canvas) return;
  const ctx = canvas.getContext('2d');
  const objects = [];
  const labels = JSON.parse(root.dataset.aux || '{}');
  const ui = JSON.parse(root.dataset.ui || '{}');
  const poses = Array.from({ length: 6 }, () => null);
  let selected = null;
  let drag = null;
  let sourceImage = null;
  let createdWithAi = false;
  let currentFrame = 0;
  let history = [];
  let future = [];
  let saveTimer = null;
  let databasePromise = null;
  let sourceSlug = root.dataset.selected;
  const artSrc = document.querySelector(`[data-work="${root.dataset.selected}"]`)?.dataset.imageUrl;
  const image = new Image();
  image.crossOrigin = 'anonymous';
  image.onload = () => {
    sourceImage = image;
    poses.forEach((pose, index) => { if (!pose) poses[index] = captureSnapshot(); });
    draw();
    renderLayers();
    restoreDraft(false);
  };
  if (artSrc) image.src = artSrc;

  const status = (message) => { document.getElementById('canvas-status').textContent = message; };
  const emitExport = () => document.dispatchEvent(new CustomEvent('museum:export', { detail: root.dataset.selected }));
  const projectKey = `museum:studio:${root.dataset.lang}:${root.dataset.entrySlug}:${root.dataset.selected}`;
  const cloneLayer = (item) => ({ ...item, src: item.type === 'image' ? (item.image?.src || item.src || '') : undefined, image: undefined });
  const captureSnapshot = () => ({
    objects: objects.map(cloneLayer),
    caption: document.getElementById('caption-input').value,
    title: document.getElementById('work-title').value,
    selectedId: selected?.id || null
  });
  const setPose = () => { poses[currentFrame] = captureSnapshot(); updateTimeline(); scheduleSave(); };
  const displayName = (item, index) => item.type === 'text' ? (item.text || ui.text_layer).slice(0, 36) : `${ui.image_layer} ${index + 1}`;

  function draw(pulse = 0, frame = sourceImage, guides = true, layers = objects, captionValue = document.getElementById('caption-input').value.trim()) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (frame) {
      const pixelArt = Boolean(root.dataset.exportCredit);
      ctx.fillStyle = pixelArt ? '#f9edc7' : '#fff';
      ctx.fillRect(0, 0, 900, 900);
      ctx.imageSmoothingEnabled = !pixelArt;
      const scale = (pixelArt ? 715 : 900) * (1 + pulse * .006) / Math.max(frame.naturalWidth || frame.width, frame.naturalHeight || frame.height);
      const w = frame.naturalWidth * scale;
      const h = frame.naturalHeight * scale;
      ctx.drawImage(frame, (900-w)/2, (900-h)/2, w, h);
    }
    for (const item of layers) {
      if (item.visible === false) continue;
      ctx.save();
      if (item.type === 'text') {
        ctx.font = `700 ${item.size}px "DM Sans", sans-serif`;
        ctx.textBaseline = 'middle';
        ctx.lineWidth = Math.max(3, item.size * .1);
        ctx.strokeStyle = 'rgba(15,27,43,.82)';
        ctx.fillStyle = item.color || '#fff4d9';
        ctx.shadowColor = '#10202f'; ctx.shadowBlur = 8;
        ctx.strokeText(item.text || '', item.x, item.y);
        ctx.fillText(item.text || '', item.x, item.y);
        const width = ctx.measureText(item.text || '').width;
        if (guides && item === selected) { ctx.shadowBlur = 0; ctx.strokeStyle = '#d7f164'; ctx.lineWidth = 2; ctx.strokeRect(item.x - 8, item.y - item.size * .72, width + 16, item.size * 1.45); }
      } else if (item.type === 'image' && item.image?.complete) {
        const w = item.w * (1 + pulse * .008); const h = item.h * (1 + pulse * .008);
        ctx.drawImage(item.image, item.x, item.y, w, h);
        if (guides && item === selected) { ctx.strokeStyle = '#d7f164'; ctx.lineWidth = 3; ctx.strokeRect(item.x - 2, item.y - 2, w + 4, h + 4); }
      }
      ctx.restore();
    }
    if (captionValue) {
      ctx.save(); ctx.font = '600 34px "DM Sans", sans-serif'; ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
      ctx.fillStyle = '#172334'; ctx.globalAlpha = .84; ctx.fillRect(38, 790, 824, 72);
      ctx.globalAlpha = 1; ctx.fillStyle = '#fff5da'; ctx.fillText(captionValue, 58, 844, 780); ctx.restore();
    }
    if (root.dataset.exportCredit) { ctx.fillStyle = '#243521'; ctx.font = '19px sans-serif'; ctx.fillText(root.dataset.exportCredit, 32, 886); }
  }

  function point(event) {
    const rect = canvas.getBoundingClientRect();
    return { x: (event.clientX - rect.left) * 900 / rect.width, y: (event.clientY - rect.top) * 900 / rect.height };
  }

  function hit(p) {
    return [...objects].reverse().find(item => item.visible !== false && (item.type === 'text'
      ? p.x >= item.x - 8 && p.x < item.x + Math.max(80, (item.text || '').length * item.size * .55) && p.y >= item.y - item.size && p.y < item.y + item.size / 2
      : p.x >= item.x && p.x <= item.x + item.w && p.y >= item.y && p.y <= item.y + item.h));
  }

  function syncSelected() {
    const text = document.getElementById('item-text');
    const size = document.getElementById('item-size');
    text.disabled = !selected || selected.type !== 'text';
    size.disabled = !selected;
    text.value = selected?.type === 'text' ? selected.text : '';
    if (selected) size.value = selected.size;
    renderLayers();
  }

  function renderLayers() {
    const list = document.getElementById('layer-list');
    list.replaceChildren();
    if (!objects.length) {
      const empty = document.createElement('li'); empty.className = 'layer-empty'; empty.textContent = ui.empty_layer || 'No layers yet'; list.append(empty); return;
    }
    [...objects].map((item, index) => ({ item, index })).reverse().forEach(({ item, index }) => {
      const row = document.createElement('li'); row.className = `layer-row${item === selected ? ' selected' : ''}${item.visible === false ? ' hidden-layer' : ''}`;
      const visibility = document.createElement('button'); visibility.type = 'button'; visibility.className = 'layer-select'; visibility.textContent = `${item.type === 'text' ? 'T' : '▧'}  ${displayName(item, index)}`; visibility.setAttribute('aria-label', displayName(item, index));
      visibility.addEventListener('click', () => { selected = item; syncSelected(); draw(); });
      row.append(visibility); list.append(row);
    });
  }

  function updateTimeline() {
    const track = document.getElementById('timeline-track');
    track.replaceChildren();
    poses.forEach((pose, index) => {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'frame-tab'; button.setAttribute('role', 'tab');
      button.setAttribute('aria-selected', index === currentFrame ? 'true' : 'false');
      const number = document.createElement('strong'); number.textContent = String(index + 1).padStart(2, '0');
      const label = document.createElement('span'); label.textContent = pose ? '●' : '○';
      button.append(number, label);
      button.addEventListener('click', async () => {
        setPose(); currentFrame = index;
        if (poses[index]) await applySnapshot(poses[index]);
        updateTimeline(); document.getElementById('frame-status').textContent = `${index + 1} / 6`;
      });
      track.append(button);
    });
    document.getElementById('frame-status').textContent = `${currentFrame + 1} / 6`;
  }

  async function hydrateItems(rows) {
    const restored = [];
    for (const row of rows || []) {
      if (row.type !== 'image') { restored.push({ ...row }); continue; }
      if (typeof row.src !== 'string' || !/^(data:image\/(png|jpeg|webp);base64,|\/memes\/)/.test(row.src)) continue;
      const restoredImage = new Image(); restoredImage.crossOrigin = 'anonymous';
      await new Promise((resolve) => { restoredImage.onload = resolve; restoredImage.onerror = resolve; restoredImage.src = row.src; });
      if (restoredImage.naturalWidth) restored.push({ ...row, image: restoredImage });
    }
    return restored;
  }

  async function applySnapshot(snapshot) {
    const loaded = await hydrateItems(snapshot.objects);
    objects.splice(0, objects.length, ...loaded);
    document.getElementById('caption-input').value = snapshot.caption || '';
    document.getElementById('work-title').value = snapshot.title || '';
    selected = objects.find(item => item.id === snapshot.selectedId) || objects.at(-1) || null;
    syncSelected(); draw();
  }

  function recordHistory() {
    history.push(captureSnapshot());
    if (history.length > 40) history.shift();
    future = [];
    document.getElementById('undo-action').disabled = false;
    document.getElementById('redo-action').disabled = true;
  }

  async function undo() {
    if (!history.length) return;
    future.push(captureSnapshot());
    await applySnapshot(history.pop()); setPose();
    document.getElementById('undo-action').disabled = !history.length;
    document.getElementById('redo-action').disabled = false;
  }

  async function redo() {
    if (!future.length) return;
    history.push(captureSnapshot());
    await applySnapshot(future.pop()); setPose();
    document.getElementById('undo-action').disabled = !history.length;
    document.getElementById('redo-action').disabled = !future.length;
  }

  function scheduleSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => persistDraft(false), 700);
  }

  function openDatabase() {
    if (!('indexedDB' in window)) return Promise.resolve(null);
    if (!databasePromise) databasePromise = new Promise((resolve) => {
      const request = indexedDB.open('museum-studio', 1);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains('projects')) request.result.createObjectStore('projects'); };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => resolve(null);
    });
    return databasePromise;
  }

  async function persistDraft(showMessage) {
    const project = { version: 1, savedAt: new Date().toISOString(), source: root.dataset.selected, entry: root.dataset.entrySlug, currentFrame, poses: poses.map(pose => pose || captureSnapshot()), createdWithAi, consent: document.getElementById('source-ok').checked };
    const database = await openDatabase();
    try {
      if (database) await new Promise((resolve, reject) => { const transaction = database.transaction('projects', 'readwrite'); transaction.objectStore('projects').put(project, projectKey); transaction.oncomplete = resolve; transaction.onerror = () => reject(transaction.error); });
      else localStorage.setItem(projectKey, JSON.stringify(project));
      if (showMessage) document.getElementById('save-status').textContent = `${ui.save} · ${new Date().toLocaleTimeString()}`;
    } catch {
      document.getElementById('save-status').textContent = ui.save_error;
    }
  }

  async function readDraft() {
    const database = await openDatabase();
    if (database) return await new Promise((resolve) => { const request = database.transaction('projects').objectStore('projects').get(projectKey); request.onsuccess = () => resolve(request.result || null); request.onerror = () => resolve(null); });
    try { return JSON.parse(localStorage.getItem(projectKey) || 'null'); } catch { return null; }
  }

  async function applyProject(project, showMessage = true) {
    if (!project || project.version !== 1 || project.source !== root.dataset.selected || project.entry !== root.dataset.entrySlug || !Array.isArray(project.poses)) throw new Error(ui.source_mismatch);
    for (let index = 0; index < poses.length; index += 1) poses[index] = project.poses[index] || captureSnapshot();
    currentFrame = Math.max(0, Math.min(5, Number(project.currentFrame) || 0));
    createdWithAi = project.createdWithAi === true;
    document.getElementById('source-ok').checked = project.consent === true;
    await applySnapshot(poses[currentFrame]); updateTimeline();
    if (showMessage) document.getElementById('save-status').textContent = ui.restore;
  }

  async function restoreDraft(showMessage = true) {
    try {
      const project = await readDraft();
      if (project) await applyProject(project, showMessage);
      else if (showMessage) document.getElementById('save-status').textContent = ui.no_project;
    } catch (error) { document.getElementById('save-status').textContent = error.message; }
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = filename; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function addText() {
    recordHistory();
    selected = { id: crypto.randomUUID(), type: 'text', text: ui.default_text, x: 110, y: 180 + objects.length * 62, size: 48, visible: true };
    objects.push(selected); syncSelected(); draw(); setPose();
  }

  canvas.addEventListener('pointerdown', (event) => {
    const p = point(event); selected = hit(p);
    if (selected) { recordHistory(); drag = { item: selected, dx: p.x - selected.x, dy: p.y - selected.y }; }
    syncSelected(); draw(); canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove', (event) => { if (!drag) return; const p = point(event); drag.item.x = p.x - drag.dx; drag.item.y = p.y - drag.dy; draw(); });
  canvas.addEventListener('pointerup', () => { if (drag) setPose(); drag = null; });
  canvas.addEventListener('pointercancel', () => { if (drag) setPose(); drag = null; });
  document.getElementById('add-text').addEventListener('click', addText);
  document.getElementById('item-text').addEventListener('input', (event) => { if (selected?.type === 'text') { selected.text = event.target.value; draw(); setPose(); } });
  document.getElementById('item-text').addEventListener('focus', recordHistory);
  document.getElementById('item-size').addEventListener('pointerdown', recordHistory);
  document.getElementById('item-size').addEventListener('input', (event) => {
    if (!selected) return;
    selected.size = Number(event.target.value);
    if (selected.type === 'image') { selected.w = selected.baseW * selected.size / 100; selected.h = selected.baseH * selected.size / 100; }
    draw(); setPose();
  });
  document.getElementById('remove-item').addEventListener('click', () => {
    const index = objects.indexOf(selected); if (index < 0) return; recordHistory(); objects.splice(index, 1); selected = null; syncSelected(); draw(); setPose();
  });
  document.getElementById('move-layer-up').addEventListener('click', () => {
    const index = objects.indexOf(selected); if (index < 0 || index === objects.length - 1) return; recordHistory(); [objects[index], objects[index + 1]] = [objects[index + 1], objects[index]]; syncSelected(); draw(); setPose();
  });
  document.getElementById('move-layer-down').addEventListener('click', () => {
    const index = objects.indexOf(selected); if (index <= 0) return; recordHistory(); [objects[index], objects[index - 1]] = [objects[index - 1], objects[index]]; syncSelected(); draw(); setPose();
  });
  document.getElementById('toggle-layer').addEventListener('click', () => { if (!selected) return; recordHistory(); selected.visible = selected.visible === false; syncSelected(); draw(); setPose(); });
  document.getElementById('caption-input').addEventListener('input', () => { draw(); setPose(); });
  document.getElementById('work-title').addEventListener('input', setPose);
  document.getElementById('save-pose').addEventListener('click', () => { setPose(); status(ui.keyframe); });
  document.getElementById('undo-action').addEventListener('click', undo);
  document.getElementById('redo-action').addEventListener('click', redo);
  document.addEventListener('keydown', (event) => {
    const editingField = ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName);
    if (!editingField && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); event.shiftKey ? redo() : undo(); }
    if (!editingField && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'y') { event.preventDefault(); redo(); }
    if (selected && ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key) && !['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) {
      event.preventDefault(); recordHistory(); selected.x += event.key === 'ArrowRight' ? 2 : event.key === 'ArrowLeft' ? -2 : 0; selected.y += event.key === 'ArrowDown' ? 2 : event.key === 'ArrowUp' ? -2 : 0; draw(); setPose();
    }
  });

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
      const reviewed = new Image(); reviewed.onload = () => {
        if (!reviewed.width || !reviewed.height || reviewed.width > 10000 || reviewed.height > 10000 || reviewed.width * reviewed.height > 20000000) { status(labels.image_size); return; }
        recordHistory(); const ratio = Math.min(1, 340 / reviewed.width, 340 / reviewed.height); const baseW = reviewed.width * ratio; const baseH = reviewed.height * ratio;
        selected = { id: crypto.randomUUID(), type: 'image', image: reviewed, src: result.image, x: 280, y: 270, w: baseW, h: baseH, baseW, baseH, size: 100, visible: true };
        objects.push(selected); syncSelected(); draw(); setPose(); status(labels.image_added);
      };
      reviewed.onerror = () => status(labels.preflight_failed); reviewed.src = result.image;
    } catch { status(labels.preflight_failed); } finally { event.target.value = ''; }
  });

  document.getElementById('download-png').addEventListener('click', () => {
    draw(0, sourceImage, false); const link = document.createElement('a'); link.download = 'meme-studio-remix.png'; link.href = canvas.toDataURL('image/png'); link.click(); emitExport(); draw();
  });
  document.getElementById('save-project').addEventListener('click', () => persistDraft(true));
  document.getElementById('restore-project').addEventListener('click', () => restoreDraft(true));
  document.getElementById('download-project').addEventListener('click', () => {
    const project = { version: 1, savedAt: new Date().toISOString(), source: root.dataset.selected, entry: root.dataset.entrySlug, currentFrame, poses: poses.map(pose => pose || captureSnapshot()), createdWithAi, consent: document.getElementById('source-ok').checked };
    downloadBlob(new Blob([JSON.stringify(project)], { type: 'application/json' }), 'meme-studio-project.json');
  });
  document.getElementById('project-input').addEventListener('change', async (event) => {
    const file = event.target.files[0]; if (!file) return;
    try { if (file.size > 15_000_000) throw new Error(ui.project_size); await applyProject(JSON.parse(await file.text())); scheduleSave(); }
    catch (error) { document.getElementById('save-status').textContent = error.message || labels.image_type; }
    finally { event.target.value = ''; }
  });

  document.getElementById('export-gif').addEventListener('click', async (event) => {
    const button = event.currentTarget; button.disabled = true; status(labels.gif_wait);
    try {
      const sourceFrames = JSON.parse(root.dataset.frames || '[]');
      const animation = await Promise.all(sourceFrames.map(async (url) => { const frame = new Image(); frame.src = url; await frame.decode(); return frame; }));
      const frames = [];
      for (let index = 0; index < 6; index += 1) {
        const pose = poses[index] || captureSnapshot();
        const layers = await hydrateItems(pose.objects);
        const frame = animation[index % animation.length] || sourceImage;
        draw(animation.length ? 0 : (Math.sin(index * Math.PI / 3) + 1) / 2, frame, false, layers, pose.caption || '');
        frames.push(canvas.toDataURL('image/png'));
      }
      const response = await fetch(root.dataset.gifUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ frames }) });
      if (!response.ok) throw new Error((await response.json()).error || 'GIF export failed.');
      downloadBlob(await response.blob(), 'meme-studio-remix.gif'); emitExport(); status(labels.gif_saved);
    } catch (error) { status(error.message); }
    finally { button.disabled = false; draw(); }
  });

  const allowAi = document.getElementById('allow-ai');
  const makeAi = document.getElementById('make-ai');
  allowAi.addEventListener('change', () => { makeAi.hidden = !allowAi.checked; });
  makeAi.addEventListener('click', async () => {
    if (!document.getElementById('source-ok').checked) { status(labels.confirm_source); return; }
    if (!root.dataset.aiAllowed || root.dataset.aiAllowed !== 'true') { status(labels.ai_restricted); return; }
    try {
      makeAi.disabled = true;
      const response = await fetch(root.dataset.aiUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ source_slug: sourceSlug, source_permission: true, allow_ai: allowAi.checked, prompt: document.getElementById('ai-prompt').value.trim() }) });
      const result = await response.json();
      if (!response.ok) { document.getElementById('ai-note').hidden = false; status(result.error); return; }
      const variation = new Image(); variation.onload = () => { recordHistory(); createdWithAi = true; selected = { id: crypto.randomUUID(), type: 'image', image: variation, src: result.image, x: 250, y: 250, w: 400, h: 400, baseW: 400, baseH: 400, size: 100, visible: true }; objects.push(selected); syncSelected(); draw(); setPose(); };
      variation.src = result.image;
    } catch (error) { status(error.message); } finally { makeAi.disabled = false; }
  });

  document.querySelectorAll('.submit-work, .submit-link').forEach((link) => link.addEventListener('click', (event) => {
    if (!document.getElementById('source-ok').checked) { event.preventDefault(); status(labels.confirm_source); return; }
    draw(0, sourceImage, false);
    sessionStorage.setItem('museum:studio-work', JSON.stringify({
      image: canvas.toDataURL('image/png'),
      title: document.getElementById('work-title').value.trim() || `${document.getElementById('caption-input').value.trim() || root.dataset.workTitle} remix`,
      body: document.getElementById('caption-input').value.trim() || 'A community remix created in the Museum Atelier.',
      source_slug: sourceSlug, entry_slug: root.dataset.entrySlug, license: root.dataset.license,
      source_permission: true, source_allow_remix: root.dataset.sourceRemix === 'true',
      source_allow_ai: root.dataset.sourceAi === 'true', source_allow_story: root.dataset.sourceStory === 'true', created_with_ai: createdWithAi
    }));
  }));

  document.getElementById('undo-action').disabled = true;
  document.getElementById('redo-action').disabled = true;
  syncSelected(); updateTimeline();
})();
