/** 只有用户点击时才制作图片，浏览器不访问 X 的脚本和像素。 */
const node = document.getElementById('press-packet')
const basePacket = JSON.parse(node.textContent)
let packet = basePacket
const dialog = document.getElementById('press-dialog')
const status = dialog.querySelector('.press-status')
const save = dialog.querySelector('[data-download-card]')
const send = dialog.querySelector('[data-send-card]')
const copyCard = dialog.querySelector('[data-copy-card]')
const canvas = dialog.querySelector('canvas')
const fileStem = 'meme-museum-' + packet.key.split('/').slice(1).join('-')
let filename, bytes, notice, generation = 0

/** 同意统计的入口由 discover.js 统一处理，打开编辑页不视为已经发帖。 */
function signal(action) {
  document.dispatchEvent(new CustomEvent('museum:cite',{detail:{action, id:packet.key}}))
}

/** 复制后在当前可见的界面播报。 */
function tell(message) {
  if (dialog.open) {
    status.textContent = message
    return
  }
  const hint = document.querySelector('.toast')
  hint.textContent = message
  hint.hidden = false
  clearTimeout(notice)
  notice = setTimeout(() => { hint.hidden = true }, 2500)
}

/** 打开时预生成文件，保留下一次触发原生分享时的用户手势。 */
async function prepare(data, epoch) {
  status.textContent = status.dataset.wait
  try {
    const {paint} = await import('./press-art.js?v=1')
    if (epoch !== generation) return
    await paint(canvas, data)
    const result = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    if (epoch !== generation) return
    if (!result) throw new Error('PNG')
    bytes = result
    save.disabled = copyCard.disabled = false
    status.textContent = ''
    if (navigator.share && navigator.canShare && typeof File === 'function') {
      try { send.hidden = !navigator.canShare({files:[new File([bytes], filename, {type:bytes.type})]}) } catch {}
    }
  } catch {
    if (epoch !== generation) return
    status.textContent = status.dataset.unavailable
  }
}

/** 将单个名次定位到固定刊期中的证据行。引用和二维码共用同一锚点。 */
function ranked(btn) {
  const name = btn.closest('li').querySelector('h2').textContent
  const row = {rank:Number(btn.dataset.rank), name, count:Number(btn.dataset.points)}
  const url = basePacket.url + '#rank-' + btn.dataset.slug
  const intent = new URL(basePacket.intent)
  const target = new URL(url)
  target.searchParams.set('via', 'x')
  const head = basePacket.quote.split('\n').slice(0, 4)
  const quote = [...head, '#' + row.rank + ' ' + name + ' · ' + row.count].join('\n')
  const brief = name.replace(/@/g, '＠').replace(/https?:\/\/\S+/ig, '')
  const draft = [...head, '#' + row.rank + ' ' + Array.from(brief).slice(0, 37).join('') + ' · ' + row.count].join('\n')
  const cost = Array.from(draft).reduce((len, char) => len + (char.codePointAt(0) > 4351 ? 2 : 1), 0)
  intent.searchParams.set('text', cost <= 245 ? draft : head.join('\n'))
  intent.searchParams.set('url', target.href)
  return {...basePacket, url, single:true, rows:[row], quote, intent:intent.href, alt:quote.replaceAll('\n', '. ')}
}

for (const btn of document.querySelectorAll('[data-open-card], [data-rank-card]')) {
  btn.addEventListener('click', () => {
    const single = btn.hasAttribute('data-rank-card')
    packet = single ? ranked(btn) : basePacket
    filename = fileStem + (single ? '-' + btn.dataset.slug : '') + '.png'
    save.disabled = copyCard.disabled = true
    bytes = null
    send.hidden = true
    canvas.width = 1200
    canvas.setAttribute('aria-label', packet.alt)
    dialog.querySelector('[data-compose]').href = packet.intent
    dialog.showModal()
    prepare(packet, ++generation)
    signal('card_open')
  })
}
// 静态嵌入只引用公开地址。所有字段由 DOM 输出并转义，不给引用方植入脚本。
function embedCode(data) {
  const figure = document.createElement('figure')
  const link = document.createElement('a')
  const dest = new URL(data.url)
  dest.searchParams.set('via','embed')
  link.href = dest.href
  link.rel = 'nofollow noopener noreferrer'
  let image = ''
  if (data.type === 'chart' && !data.single && document.querySelector('meta[property="og:image"]')?.content === data.url+'card.png') {
    image = data.url+'card.png'
  } else if (data.type === 'record' && data.image?.startsWith('/memes/static/')) {
    image = new URL(data.image, dest.origin).href
  }
  if (image) {
    const thumbnail = document.createElement('img')
    thumbnail.width = data.type === 'chart' ? 560 : 240
    thumbnail.alt = data.alt
    thumbnail.loading = 'lazy'
    thumbnail.referrerPolicy = 'no-referrer'
    thumbnail.src = image
    thumbnail.style.maxWidth = '100%'
    thumbnail.style.height = 'auto'
    link.append(thumbnail,document.createElement('br'))
  }
  link.append(document.createTextNode(data.type === 'chart' ? 'Meme Charts by Meme Museum' : data.title+' · Meme Museum'))
  const info = document.createElement('figcaption')
  info.textContent = data.type === 'chart' ? data.quote.split('\n').slice(1).join(' · ') : data.credit
  figure.append(link)
  if (info.textContent) figure.append(info)
  return figure.outerHTML
}

/** 只有用户点击后才向设备写入指定字段。 */
async function copyText(data, eventName) {
  try {
    await navigator.clipboard.writeText(data)
    tell(document.body.dataset.copied)
    signal(eventName)
  } catch { window.prompt(packet.title, data) }
}
dialog.querySelector('[data-embed]').addEventListener('click',()=>copyText(embedCode(packet),'embed_copy'))
dialog.querySelector('[data-caption]')?.addEventListener('click',()=>copyText(packet.caption,'caption_copy'))
dialog.querySelector('[data-remix-link]')?.addEventListener('click',()=>{
  const dest = new URL(packet.remix,packet.url)
  dest.searchParams.set('via','remix')
  copyText(dest.href,'remix_copy')
})
copyCard.addEventListener('click',async()=>{
  if (!bytes) return
  const epoch = generation
  try {
    await navigator.clipboard.write([new ClipboardItem({'image/png':bytes})])
    if (epoch !== generation) return
    tell(document.body.dataset.copied)
    signal('card_copy')
  } catch {
    if (epoch !== generation) return
    save.click()
    tell(status.dataset.saved)
  }
})
for (const btn of document.querySelectorAll('[data-copy-quote]')) {
  btn.addEventListener('click', async () => {
    const text = packet.quote + '\n' + packet.url
    await copyText(text,'cite_copy')
  })
}
for (const btn of document.querySelectorAll('[data-compose]')) {
  btn.addEventListener('click', () => signal('x_intent'))
}
save.addEventListener('click', () => {
  if (!bytes) return
  const url = URL.createObjectURL(bytes)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 15000)
  signal('card_download')
})
send.addEventListener('click', async () => {
  if (!bytes || send.disabled) return
  send.disabled = true
  try {
    const files = [new File([bytes], filename, {type:bytes.type})]
    await navigator.share({files, title:packet.title, text:packet.quote + '\n' + packet.url})
    signal('card_share')
  } catch (error) {
    if (error.name !== 'AbortError') save.click()
  } finally { send.disabled = false }
})
dialog.addEventListener('click', event => {
  const box = dialog.getBoundingClientRect()
  if (event.target === dialog && (event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom)) dialog.close()
})
// 日期短链须展开整行。当目标日期不是默认值时，不让首日挤占首屏。
function revealDay() {
  if (!/^#day-\d{4}-\d{2}-\d{2}$/.test(location.hash)) return
  const details = document.getElementById(location.hash.slice(1))
  if (!details?.matches('.day-slice details')) return
  for (const record of document.querySelectorAll('.day-slice details')) record.open = record === details
  for (const link of document.querySelectorAll('.day-slice nav a')) {
    if (link.hash === location.hash) link.setAttribute('aria-current','true')
    else link.removeAttribute('aria-current')
  }
  requestAnimationFrame(()=>details.scrollIntoView({block:'start'}))
}
window.addEventListener('hashchange', revealDay)
document.querySelector('.day-slice nav')?.addEventListener('click',e=>{
  if (e.target.closest('a')?.hash === location.hash) revealDay()
})
revealDay()

dialog.addEventListener('close', () => {
  generation++
  packet = basePacket
  status.textContent = ''
  bytes = null
})
