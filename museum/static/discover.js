/** 仅用永久 ID 在本机保存收藏。查询图片只经过浏览器画布。 */
(() => {
  const root = document.body, labels = root.dataset, key = 'museum:saved:1', prefix='/memes/'+labels.app+'/'
  const all = (sel) => document.querySelectorAll(sel)
  /** 存储被禁用时仍允许当次收藏。 */
  function read(k, fallback) {try {return JSON.parse(localStorage.getItem(k)) ?? fallback} catch {return fallback}}
  function persist(k,value) {try {localStorage.setItem(k,JSON.stringify(value))} catch {return false} return true}
  const favorites=new Set(read(key,[]))
  /** 在用户同意后只上报有效动作与作品标识。 */
  function count(action,id) {
    if(!read('museum:opt-in',false)||navigator.doNotTrack==='1'||navigator.globalPrivacyControl)return
    fetch(prefix+'activity/', {method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content},body:JSON.stringify({action,id,optIn:true})}).catch(()=>{})
  }
  const consent=document.querySelector('[data-consent]')
  if(consent){consent.checked=read('museum:opt-in',false);consent.onchange=()=>persist('museum:opt-in',consent.checked)}
  /** 收藏状态同步到作品、个人收藏和搜索结果。 */
  function refresh(){
    all('[data-save]').forEach(b=>b.setAttribute('aria-pressed',String(favorites.has(b.dataset.save))))
    const shelf=document.querySelector('[data-personal]')
    if(shelf){
      shelf.hidden=false
      shelf.querySelectorAll('[data-item]').forEach(card=>card.hidden=!favorites.has(card.dataset.item))
      document.querySelector('[data-empty]').hidden=!!shelf.querySelector('[data-item]:not([hidden])')
    }
  }
  let timer
  /** 用非阻断提示反馈复制或加载错误。 */
  function toast(message){
    const el=document.querySelector('.toast')
    el.textContent=message;el.hidden=false
    clearTimeout(timer); timer=setTimeout(()=>{el.hidden=true},2800)
  }
  document.addEventListener('click',async event=>{
    const b=event.target.closest('button[data-save],button[data-share],button[data-post-share]')
    if(!b)return
    if(b.dataset.save){
      const id=b.dataset.save
      if(favorites.has(id))favorites.delete(id)
      else {favorites.add(id);count('save',id)}
      persist(key,[...favorites]); refresh()
    }else{
      const anchor=b.dataset.postShare
      const url=(document.querySelector('link[rel=canonical]')?.href||location.origin+location.pathname)+(anchor?'#'+encodeURIComponent(anchor):'')
      const name=anchor && document.getElementById(anchor)?.querySelector('h3')?.textContent
      const packet=document.getElementById('press-packet')
      const quote=packet && JSON.parse(packet.textContent).quote
      try{
        if(navigator.share){
          const credit=b.dataset.postCredit
          const text=credit?[name,credit,'via Meme Museum'].filter(Boolean).join('\n'):quote
          await navigator.share({url,title:name||document.title,...(text?{text}:{})})
          if(b.dataset.share)count('share',b.dataset.share)
          return
        }
      }catch(error){if(error.name==='AbortError')return}
      const copy=quote?quote+'\n'+url:url
      try{
        await navigator.clipboard.writeText(copy)
        if(quote && b.dataset.share)count('cite_copy',b.dataset.share)
        toast(labels.copied)
      }catch{window.prompt(name||document.title,copy)}
    }
  })
  refresh()
  all('[data-jump]').forEach(s=>s.onchange=()=>location.assign(s.value))
  all('.global a').forEach(a=>{if(a.pathname===location.pathname || a.pathname!==prefix &&location.pathname.startsWith(a.pathname))a.setAttribute('aria-current','page')})
  const linked = location.pathname.slice(prefix.length).replace(/\/$/,'')
  if(/^(wiki|works)\/[^/]+$/.test(linked)){
    try {
      const last=sessionStorage.getItem('mm:last')
      if(last&&last!==linked&&document.referrer.startsWith(location.origin+prefix))count('discover',linked)
      sessionStorage.setItem('mm:last',linked)
    }catch{}
  }
  document.addEventListener('museum:cite', e=>count(e.detail.action,e.detail.id))
  const via=new URL(location.href).searchParams.get('via')
  const editor=document.querySelector('.atelier[data-selected]')
  if (editor && via==='remix' && new URL(location.href).searchParams.get('work')===editor.dataset.selected) {
    count('visit_remix','works/'+editor.dataset.selected)
  }
  if(document.getElementById('press-packet') && ['card','x','embed'].includes(via)) count('visit_'+via,linked)
  document.addEventListener('museum:export',e=>count('export','works/'+e.detail))
  /** 保持浏览器端 RGB 采样和服务端白底标准网格一致。 */
  async function sample(file){
    if(!['image/jpeg','image/png','image/webp'].includes(file.type)||file.size>8388608)throw Error()
    const image=new Image(),url=URL.createObjectURL(file)
    try{
      image.src=url;await image.decode()
      if(image.naturalWidth*image.naturalHeight>24000000)throw Error()
      const canvas=document.createElement('canvas'); canvas.width=canvas.height=12
      const ctx=canvas.getContext('2d',{willReadFrequently:true})
      ctx.fillStyle='#fff';ctx.fillRect(0,0,12,12)
      ctx.imageSmoothingQuality='high';ctx.drawImage(image,0,0,12,12)
      const vector=ctx.getImageData(0,0,12,12).data.filter((_,i)=>i%4!==3)
      canvas.width=canvas.height=160
      const scale=160/Math.max(image.naturalWidth,image.naturalHeight)
      const w=Math.max(1,Math.round(image.naturalWidth*scale)),h=Math.max(1,Math.round(image.naturalHeight*scale))
      ctx.fillStyle='#fff';ctx.fillRect(0,0,160,160)
      ctx.imageSmoothingQuality='high';ctx.drawImage(image,Math.floor((160-w)/2),Math.floor((160-h)/2),w,h)
      return {vector,pixels:ctx.getImageData(0,0,160,160).data}
    }finally{image.removeAttribute('src');URL.revokeObjectURL(url)}
  }
  /** 只在用户选图时启动一个临时线程，传递缩略像素的所有权。弱网或旧浏览器沿用颜色检索。 */
  function localFeature(pixels){
    return new Promise(resolve=>{
      if(!window.Worker || !window.isSecureContext) return resolve(null)
      let worker, timer
      /** 所有退出路径都释放线程和模型。 */
      function finish(value){
        clearTimeout(timer)
        worker?.terminate()
        resolve(value instanceof Float32Array && value.length===288 ? value : null)
      }
      try{
        worker=new Worker('/memes/static/visual/encoder.js?v=1')
        timer=setTimeout(()=>finish(null),3500)
        worker.onmessage=event=>finish(event.data)
        worker.onerror=()=>finish(null)
        worker.postMessage(pixels,[pixels.buffer])
      }catch{finish(null)}
    })
  }
  /** 比较颜色、水平边缘和垂直轮廓。只给出视觉近邻，不作身份认定。 */
  function distance(query,encoded){
    const data=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));let d=0
    for(let i=0;i<data.length;i++){
      const delta=data[i]-query[i]
      d+=Math.abs(delta)
      if(i%36>=3)d+=.48*Math.abs(delta-data[i-3]+query[i-3])
      if(i>=36)d+=.48*Math.abs(delta-data[i-36]+query[i-36])
    }
    return d
  }
  /** 在同一张图上结合外观方向与颜色布局，避免把不同图的最小值拼在一起。 */
  function comparePicture(vector,picture,query,feature){
    const rgb=distance(vector,picture)/(432*112)
    if(!rgb||!query||feature?.length!==384)return rgb
    const bytes=atob(feature)
    let dot=0,squared=0
    for(let i=0;i<288;i++){
      const byte=bytes.charCodeAt(i),value=byte>127 ? byte-256 : byte
      dot+=value*query[i];squared+=value*value
    }
    return squared ? .3*rgb+.7*Math.max(0,1-dot/Math.sqrt(squared)) : rgb
  }
  /** 创建搜索结果节点。标题与用户作品仅通过 DOM 文本接口插入。 */
  function showResults(cards){
    let dialog=document.querySelector('dialog.visual-results')
    if(!dialog){dialog=document.createElement('dialog');dialog.className='visual-results';root.append(dialog)}
    const nav=document.createElement('div'), title=document.createElement('h2'), close=document.createElement('button')
    nav.className='sectionhead'; title.textContent=labels.similar; close.textContent='×';close.onclick=()=>dialog.close()
    nav.append(title,close)
    const shelf=document.createElement('div');shelf.className='shelf'
    for(const item of cards){
      const tile=document.createElement('article'),a=document.createElement('a'),img=new Image(),text=document.createElement('strong'),frame=document.createElement('div')
      tile.className='specimen';a.className='specimen-link';frame.className='frame'
      a.href=item.url;img.src=item.src;img.alt=item.title;img.referrerPolicy='no-referrer';text.textContent=item.title
      frame.append(img);a.append(frame,text);tile.append(a);shelf.append(tile)
    }
    if(!cards.length)shelf.textContent=labels.empty
    dialog.replaceChildren(nav,shelf);dialog.showModal()
  }
  let searching=false
  all('[data-picture]').forEach(input=>input.onchange=async()=>{
    if(!input.files.length)return
    if(searching){input.value='';return}
    searching=true
    input.parentElement.setAttribute('aria-busy','true')
    try{
      const {vector,pixels}=await sample(input.files[0])
      // 用户选图后并行获取索引和运行一次本地编码，避免弱网串联等待。
      const [response,query]=await Promise.all([
        fetch(prefix+'api/v1/visual-index?features=1'),localFeature(pixels)
      ])
      if(!response.ok){toast(labels.empty);return}
      const {items}=await response.json()
      const unique=new Map()
      for(const item of items){
        const distances=[item.vector,...(item.references||[])].map((picture,i)=>
          comparePicture(vector,picture,query,item.features?.[i]))
        item.d=Math.min(...distances)
        const prior=unique.get(item.id)
        if(!prior||item.d<prior.d)unique.set(item.id,item)
      }
      showResults([...unique.values()].sort((a,b)=>a.d-b.d).slice(0,12))
    }catch{toast(labels.error)}finally{searching=false;input.value='';input.parentElement.removeAttribute('aria-busy')}
  })
})()
/** 左右两侧独立切换有来源的版本。 */
document.querySelectorAll('[data-compare]').forEach(select=>{
  select.addEventListener('change',()=>select.parentElement.querySelectorAll('[data-version]').forEach(item=>item.hidden=item.dataset.version!==select.value))
});

/** 外部画册偶尔在握手时断开。只重试页面已引用的 HTTPS 原图，保留署名与原链接。 */
(() => {
  const failed = new WeakMap()
  /** 仅处理加载失败的外部图片，防止同一错误触发多次重试。 */
  function retryPortrait(image) {
    if (image instanceof HTMLImageElement && image.complete && !image.naturalWidth && image.closest('.press-thumb')) {
      image.classList.add('temporarily-missing')
    }
    if (!(image instanceof HTMLImageElement) || !image.complete || image.naturalWidth ||
        !image.isConnected || image.srcset || !image.src.startsWith('https://') ||
        new URL(image.src).origin === location.origin) return
    const url = image.src
    const portrait = image.closest('[data-portrait-link]')
    if (portrait) portrait.classList.add('temporarily-missing')
    const previous = failed.get(image)
    const state = previous?.url === url ? previous : {url, attempts: 0, pending: false}
    if (state.pending || state.attempts >= 3) return
    failed.set(image, state)
    state.pending = true
    setTimeout(() => {
      state.pending = false
      if (!image.isConnected || image.src !== url || image.srcset || !image.complete || image.naturalWidth) return
      state.attempts++
      image.src = url
    }, [800, 2600, 6500][state.attempts])
  }
  document.addEventListener('error', event => retryPortrait(event.target), true)
  document.addEventListener('load', event => {
    if (event.target instanceof HTMLImageElement && event.target.naturalWidth){
      event.target.closest('[data-portrait-link]')?.classList.remove('temporarily-missing')
      if (event.target.closest('.press-thumb')) event.target.classList.remove('temporarily-missing')
    }
  },true)
  for (const image of document.images) retryPortrait(image)
})()
