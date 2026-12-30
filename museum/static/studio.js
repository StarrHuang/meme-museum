(() => {
  const root = document.querySelector('.atelier');
  const canvas = document.getElementById('studio-canvas');
  if (!root || !canvas) return;
  const ctx = canvas.getContext('2d');
  const objects = [];
  const labels = JSON.parse(root.dataset.aux || '{}');
  const ui = JSON.parse(root.dataset.ui || '{}');
  const assistUi = JSON.parse(root.dataset.assistUi || '{}');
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
  const panel = root.querySelector('.instant-remix');
  const caption = document.getElementById('caption-input');
  const feedback = document.getElementById('output-state');
  const share = document.getElementById('send-file');
  const museumMark = document.getElementById('museum-mark');
  const png = document.getElementById('download-png');
  const gif = document.getElementById('export-gif');
  const suggestions = [...panel.querySelectorAll('[data-reply]')];
  const copyPng = document.getElementById('copy-png');
  const copyCaption = document.getElementById('copy-caption');
  let latestGif = null;
  let revision = 0;
  let ready = false;
  const hasShare = typeof navigator.share === 'function' && typeof navigator.canShare === 'function' && typeof File === 'function';
  const artSrc = document.querySelector(`[data-work="${root.dataset.selected}"]`)?.dataset.imageUrl;
  const image = new Image();
  image.crossOrigin = 'anonymous';
  image.onload = async () => {
    sourceImage = image;
    poses.forEach((pose, index) => { if (!pose) poses[index] = captureSnapshot(); });
    draw();
    renderLayers();
    await restoreDraft(false);
    ready = true;
    png.disabled = gif.disabled = copyPng.disabled = false;
    share.hidden = !hasShare;
    resetOutput();
  };
  if (artSrc) image.src = artSrc;

  const status = (message) => { document.getElementById('canvas-status').textContent = message; };
  /** 只记录公开作品名及动作。不把配字、图片和图层发给统计接口。 */
  function note(action) {
    document.dispatchEvent(new CustomEvent('museum:cite',{detail:{action,id:'works/'+root.dataset.selected}}));
  }
  /** 同一作品从公开同款链接进入、成功导出才计入回流创作。 */
  function emitExport() {
    document.dispatchEvent(new CustomEvent('museum:export', { detail: root.dataset.selected }));
    const args = new URL(location.href).searchParams;
    if (args.get('via')==='remix' && args.get('work')===root.dataset.selected) note('remix_export');
    note(museumMark.checked ? 'export_marked' : 'export_plain');
  }
  const projectKey = ['museum','studio',root.dataset.lang,root.dataset.entrySlug,root.dataset.selected,panel.dataset.example].filter(Boolean).join(':');
  const cloneLayer = (item) => ({ ...item, src: item.type === 'image' ? (item.image?.src || item.src || '') : undefined, image: undefined });
  const captureSnapshot = () => ({
    objects: objects.map(cloneLayer),
    caption: document.getElementById('caption-input').value,
    title: document.getElementById('work-title').value,
    selectedId: selected?.id || null
  });
  const setPose = () => { poses[currentFrame] = captureSnapshot(); updateTimeline(); resetOutput(); scheduleSave(); };
  const displayName = (item, index) => item.type === 'text' ? (item.text || ui.text_layer).slice(0, 36) : `${ui.image_layer} ${index + 1}`;

  function draw(pulse = 0, frame = sourceImage, guides = true, layers = objects, captionValue = document.getElementById('caption-input').value.trim()) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (frame) {
      const pixelArt = root.dataset.frames !== '[]';
      ctx.fillStyle = pixelArt ? '#f9edc7' : '#fff';
      ctx.fillRect(0, 0, 900, 900);
      ctx.imageSmoothingEnabled = !pixelArt;
      const scale = (pixelArt ? 670 : 900) * (1 + pulse * .006) / Math.max(frame.naturalWidth || frame.width, frame.naturalHeight || frame.height);
      const w = frame.naturalWidth * scale;
      const h = frame.naturalHeight * scale;
      ctx.drawImage(frame, (900-w)/2, ((pixelArt ? 780 : 900)-h)/2, w, h);
    }
    for (const item of layers) {
      if (item.visible === false) continue;
      ctx.save();
      if (item.type === 'text') {
        ctx.font = `700 ${item.size}px "DM Sans", sans-serif`;
        ctx.textBaseline = 'middle';
        ctx.textAlign = item.align || 'left';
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
      ctx.save();
      ctx.font = '650 43px "Helvetica Neue", "PingFang SC", sans-serif';
      ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      ctx.fillStyle = '#172334'; ctx.globalAlpha = .9; ctx.fillRect(28, 750, 844, 73);
      ctx.globalAlpha = 1; ctx.fillStyle = '#fff5da'; ctx.fillText(captionValue, 48, 788, 802); ctx.restore();
    }
    // 原作者与网站分区。关闭右侧网站标记不会移除作者、改编说明或许可。
    ctx.save();
    ctx.textBaseline = 'middle';
    if (root.dataset.exportCredit) {
      const parts = root.dataset.exportCredit.split(' · ');
      const below = parts.splice(-2).join(' · ');
      ctx.fillStyle = '#faf9f4'; ctx.fillRect(28, 829, 486, 63);
      ctx.textAlign = 'left'; ctx.fillStyle = '#16201b';
      ctx.font = '600 26px "Helvetica Neue", sans-serif';
      ctx.fillText(parts.join(' · '), 41, 847, 456);
      ctx.font = '24px "Helvetica Neue", sans-serif';
      ctx.fillText(below, 41, 876, 456);
    }
    if (museumMark.checked) {
      ctx.fillStyle = '#161d1a'; ctx.fillRect(530, 829, 342, 63);
      ctx.font = 'bold 34px Georgia, "Times New Roman", serif';
      ctx.letterSpacing = '-.7px'; ctx.textAlign = 'center';
      ctx.fillStyle = '#d5fa61'; ctx.fillText('Meme Museum', 701, 849, 318);
      ctx.font = '500 24px "Helvetica Neue", sans-serif';
      ctx.letterSpacing = '0px'; ctx.fillStyle = '#fff';
      ctx.fillText(root.dataset.creditUrl, 701, 878, 318);
    }
    ctx.restore();
  }

  function point(event) {
    const rect = canvas.getBoundingClientRect();
    return { x: (event.clientX - rect.left) * 900 / rect.width, y: (event.clientY - rect.top) * 900 / rect.height };
  }

  function hit(p) {
    return [...objects].reverse().find(item => item.visible !== false && (item.type === 'text'
      ? (() => { ctx.font = `700 ${item.size}px "DM Sans", sans-serif`; const width = Math.max(80, ctx.measureText(item.text || '').width); const left = item.align === 'center' ? item.x - width / 2 : item.x; return p.x >= left - 8 && p.x < left + width + 8 && p.y >= item.y - item.size && p.y < item.y + item.size / 2; })()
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
    syncSelected(); draw(); resetOutput();
  }

  /** 保存帧的引用和当前编辑位置。帧内容变动时替换对象，历史不重复解码图片。 */
  function checkpoint() {
    const frames=poses.slice();
    frames[currentFrame]=captureSnapshot();
    return {frames, currentFrame, all:document.getElementById('apply-to-all').checked};
  }

  /** 撤销和重做覆盖所有帧的配字，同时恢复用户停留的关键帧。 */
  async function resumeCheckpoint(state) {
    currentFrame=state.currentFrame;
    poses.splice(0, poses.length, ...state.frames);
    document.getElementById('apply-to-all').checked=state.all;
    await applySnapshot(poses[currentFrame]);
    setPose();
  }

  function recordHistory() {
    history.push(checkpoint());
    if (history.length > 40) history.shift();
    future = [];
    document.getElementById('undo-action').disabled = false;
    document.getElementById('redo-action').disabled = true;
  }

  async function undo() {
    if (!history.length) return;
    future.push(checkpoint());
    await resumeCheckpoint(history.pop());
    document.getElementById('undo-action').disabled = !history.length;
    document.getElementById('redo-action').disabled = false;
  }

  async function redo() {
    if (!future.length) return;
    history.push(checkpoint());
    await resumeCheckpoint(future.pop());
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
  document.getElementById('add-text').addEventListener('click', () => {
    root.querySelector('.more-tools').open = true;
    addText();
    document.getElementById('item-text').focus();
  });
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
  /** 只有明确勾选时统一写入各帧。 */
  function writeCaption() {
    if(document.getElementById('apply-to-all').checked) {
      poses.forEach((pose,i)=>{if(pose)poses[i]={...pose,caption:caption.value}});
    }
    draw(); setPose();
  }
  caption.addEventListener('beforeinput',event=>{
    if(!event.isComposing && !event.inputType?.startsWith('history'))recordHistory();
  });
  caption.addEventListener('compositionstart',recordHistory);
  caption.addEventListener('input',writeCaption);
  document.getElementById('apply-to-all').addEventListener('change',event=>{
    if(event.target.checked){recordHistory();history.at(-1).all=false;writeCaption()}
  });
  for (const choice of suggestions) choice.addEventListener('click', () => {
    recordHistory(); caption.value=choice.textContent; writeCaption();
  });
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

  /** 编辑发生后丢弃上一个 GIF，避免分享旧画面。 */
  function resetOutput() {
    revision++;
    copyCaption.disabled = !caption.value.trim();
    latestGif = null;
    share.querySelector('span').textContent='PNG';
    feedback.textContent='';
    for (const choice of suggestions) choice.setAttribute('aria-pressed', String(choice.textContent===caption.value));
  }

  /** 只分享授权模板和可公开例句编号，私人配字和本地项目留在设备上。 */
  function templateLink() {
    const url = new URL(location.pathname, location.origin);
    url.searchParams.set('work',root.dataset.selected);
    url.searchParams.set('via','remix');
    const preset=suggestions.find(button=>button.textContent===caption.value);
    if(preset)url.searchParams.set('reply',preset.dataset.reply);
    return url.href;
  }
  /** 只复制现成的公开地址或原作者署名。设备拒绝剪贴板权限时允许手动复制。 */
  async function copyPublic(value, action) {
    try{await navigator.clipboard.writeText(value);feedback.textContent=panel.dataset.copied;if(action)note(action)}
    catch{window.prompt(root.dataset.workTitle,value)}
  }
  museumMark.addEventListener('change', () => { resetOutput(); draw(); });
  document.getElementById('copy-template').addEventListener('click',()=>copyPublic(templateLink(),'remix_copy'));
  copyCaption.addEventListener('click',()=>{
    if (caption.value.trim()) copyPublic(caption.value.trim(),'caption_copy');
  });
  document.getElementById('copy-credit')?.addEventListener('click',()=>{
    const source=root.querySelector('.atelier-links a.source-link').href;
    copyPublic([root.dataset.exportCredit,source].join('\n'));
  });

  /** 画布快照去掉选中框，保留作品署名。使用 Blob 避免多存一份大字符串。 */
  function still() {
    draw(0,sourceImage,false);
    try{return new Promise((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(new Error(labels.image_size)),'image/png'))}
    finally{draw()}
  }
  // 在点击回调中直接交给系统剪贴板，以保留移动浏览器的用户手势。
  copyPng.addEventListener('click',async () => {
    if (!ready) return;
    const imageData = still();
    const started = revision;
    try {
      await navigator.clipboard.write([new ClipboardItem({'image/png':imageData})]);
      if (started !== revision) return;
      feedback.textContent=panel.dataset.copied;
      note('image_copy'); emitExport();
    } catch {
      if (started !== revision) return;
      try {
        downloadBlob(await imageData,'meme-studio-remix.png');
        feedback.textContent=copyPng.dataset.saved; emitExport();
      } catch { feedback.textContent=labels.image_size; }
    }
  });
  png.addEventListener('click',async () => {
    if(!ready)return;
    try{
      const file=await still();
      resetOutput();
      downloadBlob(file,'meme-studio-remix.png');
      emitExport();
    }catch(error){feedback.textContent=error.message}
  });
  share.addEventListener('click',async () => {
    if(!ready || share.disabled)return;
    share.disabled=true;
    const type=latestGif?'gif':'png';
    const name='meme-studio-remix.'+type;
    let blob;
    try{
      const link=templateLink();
      blob=latestGif||await still();
      const files=[new File([blob],name,{type:blob.type})];
      if(!navigator.canShare({files}))throw new Error();
      const text=[root.dataset.exportCredit||root.dataset.workTitle,'via Meme Museum',link].join('\n');
      await navigator.share({files,title:root.dataset.workTitle,text});
      note('share'); emitExport();
    }catch(error){
      if(error.name!=='AbortError'){
        if(blob){downloadBlob(blob,name);emitExport();feedback.textContent=panel.dataset.fallback}
        else feedback.textContent=error.message;
      }
    }finally{share.disabled=false}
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
    const started=revision;
    png.disabled=share.disabled=true;
    feedback.textContent=labels.gif_wait;
    try {
      const sourceFrames = JSON.parse(root.dataset.frames || '[]');
      const animation = await Promise.all(sourceFrames.map(async (url) => { const frame = new Image(); frame.src = url; await frame.decode(); return frame; }));
      const frames = [];
      for (let index = 0; index < 6; index += 1) {
        const pose = poses[index] || captureSnapshot();
        const layers = await hydrateItems(pose.objects);
        const frame = animation[index % animation.length] || sourceImage;
        draw(animation.length ? 0 : (Math.sin(index * Math.PI / 3) + 1) / 2, frame, false, layers, pose.caption || '');
        if (started !== revision) {feedback.textContent=panel.dataset.retry;status(feedback.textContent);return}
        frames.push(canvas.toDataURL('image/png'));
      }
      const response = await fetch(root.dataset.gifUrl, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }, body: JSON.stringify({ frames }) });
      if (!response.ok) throw new Error((await response.json()).error || 'GIF export failed.');
      const output = await response.blob();
      if(started!==revision){feedback.textContent=panel.dataset.retry;status(feedback.textContent);return}
      if(output.type!=='image/gif')throw new Error('GIF export failed.');
      latestGif=output;
      share.querySelector('span').textContent='GIF';
      downloadBlob(output,'meme-studio-remix.gif'); emitExport(); status(labels.gif_saved);
      feedback.textContent=labels.gif_saved;
    } catch (error) { feedback.textContent=error.message; status(error.message); }
    finally { button.disabled = png.disabled = share.disabled = false; draw(); }
  });

  const allowAi = document.getElementById('allow-ai');
  const makeAi = document.getElementById('make-ai');
  const assistPanel = document.getElementById('ai-assist');
  const assistRun = document.getElementById('assist-run');
  const assistStatus = document.getElementById('assist-status');
  let assistModelPromise = null;
  let assistResult = null;
  let aiAuthorized = false;

  async function authorizeLocalAssist() {
    if (!document.getElementById('source-ok').checked || !allowAi.checked || root.dataset.aiAllowed !== 'true') return false;
    const response = await fetch(root.dataset.assistUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf },
      body: JSON.stringify({ source_slug: sourceSlug, source_permission: true, allow_ai: true, consent: true })
    });
    const result = await response.json();
    if (!response.ok || result.allowed !== true || result.engine !== 'browser-local-tfidf-v1') throw new Error(result.error || assistUi.denied);
    return true;
  }

  async function loadAssistModel() {
    if (!assistModelPromise) assistModelPromise = fetch(root.dataset.assistModelUrl, { credentials: 'same-origin', cache: 'force-cache' }).then(async response => {
      if (!response.ok) throw new Error(assistUi.no_match);
      const model = await response.json();
      if (model.version !== 1 || !Array.isArray(model.intents)) throw new Error(assistUi.no_match);
      return model;
    });
    return assistModelPromise;
  }

  function assistTokens(value) {
    const tokens = [];
    const normalized = value.normalize('NFKC').toLocaleLowerCase();
    for (const part of normalized.match(/[\p{L}\p{N}]+/gu) || []) {
      if (/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u.test(part)) {
        const chars = Array.from(part);
        chars.forEach(char => tokens.push(`c:${char}`));
        for (let index = 0; index < chars.length - 1; index += 1) tokens.push(`b:${chars[index]}${chars[index + 1]}`);
      } else if (part.length > 1) tokens.push(`w:${part}`);
    }
    return tokens;
  }

  function vectorize(tokens, idf) {
    const counts = new Map();
    tokens.forEach(token => counts.set(token, (counts.get(token) || 0) + 1));
    const vector = new Map();
    counts.forEach((count, token) => { if (idf.has(token)) vector.set(token, (1 + Math.log(count)) * idf.get(token)); });
    return vector;
  }

  function cosine(left, right) {
    let dot = 0; let leftNorm = 0; let rightNorm = 0;
    left.forEach((value, token) => { leftNorm += value * value; if (right.has(token)) dot += value * right.get(token); });
    right.forEach(value => { rightNorm += value * value; });
    return leftNorm && rightNorm ? dot / Math.sqrt(leftNorm * rightNorm) : 0;
  }

  function classifyAssist(model, prompt) {
    const lang = root.dataset.lang;
    const docs = model.intents.flatMap(intent => (intent.examples[lang] || intent.examples.en || []).map(example => ({ intent, tokens: assistTokens(example) })));
    const documentFrequency = new Map();
    docs.forEach(doc => new Set(doc.tokens).forEach(token => documentFrequency.set(token, (documentFrequency.get(token) || 0) + 1)));
    const idf = new Map([...documentFrequency].map(([token, frequency]) => [token, Math.log((docs.length + 1) / (frequency + 1)) + 1]));
    const query = vectorize(assistTokens(prompt), idf);
    const scores = new Map();
    docs.forEach(doc => {
      const score = cosine(query, vectorize(doc.tokens, idf));
      scores.set(doc.intent.id, Math.max(scores.get(doc.intent.id) || 0, score));
    });
    const ranked = model.intents.map(intent => ({ intent, score: scores.get(intent.id) || 0 })).sort((a, b) => b.score - a.score);
    if (!ranked.length || ranked[0].score < 0.08) return null;
    const total = ranked.reduce((sum, row) => sum + row.score, 0);
    return { intent: ranked[0].intent, confidence: total ? ranked[0].score / total : 0 };
  }

  function setAssistStatus(message, isError = false) {
    assistStatus.textContent = message;
    assistStatus.className = isError ? 'assist-status-error' : 'assist-status-ok';
  }

  allowAi.addEventListener('change', async () => {
    makeAi.hidden = !allowAi.checked || root.dataset.aiConfigured !== 'true';
    assistPanel.hidden = true;
    aiAuthorized = false;
    if (!allowAi.checked) return;
    if (!document.getElementById('source-ok').checked) {
      allowAi.checked = false;
      status(labels.confirm_source);
      return;
    }
    setAssistStatus(assistUi.checking);
    try {
      aiAuthorized = await authorizeLocalAssist();
      assistPanel.hidden = false;
      setAssistStatus(assistUi.ready);
    } catch (error) {
      allowAi.checked = false;
      makeAi.hidden = true;
      setAssistStatus(error.message || assistUi.denied, true);
    }
  });

  document.getElementById('source-ok').addEventListener('change', () => {
    if (!document.getElementById('source-ok').checked) {
      allowAi.checked = false;
      aiAuthorized = false;
      assistPanel.hidden = true;
      makeAi.hidden = true;
    }
  });

  assistRun.addEventListener('click', async () => {
    const prompt = document.getElementById('assist-prompt').value.trim();
    const results = document.getElementById('assist-results');
    if (!prompt) { setAssistStatus(assistUi.no_match, true); return; }
    if (prompt.length > 180 || /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/u.test(prompt)) { setAssistStatus(assistUi.blocked, true); return; }
    if (!aiAuthorized || !allowAi.checked || !document.getElementById('source-ok').checked) { setAssistStatus(assistUi.denied, true); return; }
    assistRun.disabled = true;
    try {
      const model = await loadAssistModel();
      const blockedTerms = Object.values(model.blocked_terms || {}).flat();
    const normalizedPrompt = prompt.normalize('NFKC').toLocaleLowerCase();
    if (blockedTerms.some(term => normalizedPrompt.includes(term.toLocaleLowerCase()))) { results.hidden = true; setAssistStatus(assistUi.blocked, true); return; }


      // This authorization request contains only the work slug and consent flags; the prompt remains in this browser.
      await authorizeLocalAssist();
      const match = classifyAssist(model, prompt);
      if (!match) { results.hidden = true; setAssistStatus(assistUi.no_match, true); return; }
      const captions = match.intent.captions[root.dataset.lang] || match.intent.captions.en || [];
      const options = document.getElementById('assist-options');
      options.replaceChildren();
      captions.forEach((caption, index) => {
        const label = document.createElement('label'); label.className = 'assist-option';
        const radio = document.createElement('input'); radio.type = 'radio'; radio.name = 'assist-caption-choice'; radio.value = String(index); radio.checked = index === 0;
        const text = document.createElement('span'); text.textContent = caption;
        label.append(radio, text); options.append(label);
      });
      assistResult = { ...match, captions, layout: match.intent.layout };
      document.getElementById('assist-confidence').textContent = `${Math.round(match.confidence * 100)}%`;
      document.getElementById('assist-layout-name').textContent = match.intent.layout.y < 300 ? assistUi.layout_top : assistUi.layout_lower;
      results.hidden = false;
      setAssistStatus(assistUi.ready);
    } catch (error) {
      results.hidden = true;
      setAssistStatus(error.message || assistUi.no_match, true);
    } finally { assistRun.disabled = false; }
  });

  document.getElementById('assist-apply').addEventListener('click', () => {
    if (!assistResult || !aiAuthorized || !allowAi.checked) return;
    const selectedChoice = document.querySelector('input[name="assist-caption-choice"]:checked');
    const caption = assistResult.captions[Number(selectedChoice?.value) || 0];
    if (!caption) return;
    recordHistory();
    let layer = objects.find(item => item.aiSuggested === true);
    if (!layer) {
      layer = { id: crypto.randomUUID(), type: 'text', text: caption, x: 450, y: 730, size: 48, align: 'center', aiSuggested: true, visible: true };
      objects.push(layer);
    }
    layer.text = caption;
    layer.x = assistResult.layout.x;
    layer.y = assistResult.layout.y;
    layer.size = assistResult.layout.size;
    layer.align = assistResult.layout.align || 'center';
    layer.visible = true;
    selected = layer;
    createdWithAi = true;
    syncSelected(); draw(); setPose();
    status(assistUi.apply);
  });

  document.getElementById('assist-clear').addEventListener('click', () => {
    document.getElementById('assist-prompt').value = '';
    document.getElementById('assist-results').hidden = true;
    assistResult = null;
    setAssistStatus(assistUi.ready);
  });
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
