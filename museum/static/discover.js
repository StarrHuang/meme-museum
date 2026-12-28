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
    const b=event.target.closest('button[data-save],button[data-share]')
    if(!b)return
    if(b.dataset.save){
      const id=b.dataset.save
      if(favorites.has(id))favorites.delete(id)
      else {favorites.add(id);count('save',id)}
      persist(key,[...favorites]); refresh()
    }else{
      try{
        const url=location.origin+location.pathname
        if(navigator.share)await navigator.share({url,title:document.title})
        else {await navigator.clipboard.writeText(url);toast(labels.copied)}
        count('share',b.dataset.share)
      }catch(error){if(error.name!=='AbortError')toast(location.href)}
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
      return ctx.getImageData(0,0,12,12).data.filter((_,i)=>i%4!==3)
    }finally{URL.revokeObjectURL(url)}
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
  all('[data-picture]').forEach(input=>input.onchange=async()=>{
    if(!input.files.length)return
    input.parentElement.setAttribute('aria-busy','true')
    try{
      const vector=await sample(input.files[0])
      const response=await fetch(prefix+'api/v1/visual-index')
      if(!response.ok){toast(labels.empty);return}
      const {items}=await response.json()
      const unique=new Map()
      for(const item of items){
        const distances=[distance(vector,item.vector),...(item.references||[]).map(reference=>distance(vector,reference))]
        item.d=Math.min(...distances)
        const prior=unique.get(item.id)
        if(!prior||item.d<prior.d)unique.set(item.id,item)
      }
      showResults([...unique.values()].sort((a,b)=>a.d-b.d).slice(0,12))
    }catch{toast(labels.error)}finally{input.value='';input.parentElement.removeAttribute('aria-busy')}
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
    if (!(image instanceof HTMLImageElement) || !image.complete || image.naturalWidth ||
        !image.isConnected || image.srcset || !image.src.startsWith('https://') ||
        new URL(image.src).origin === location.origin) return
    const url = image.src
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
  for (const image of document.images) retryPortrait(image)
})()
