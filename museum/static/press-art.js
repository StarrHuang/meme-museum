/** 分享图仅用站内公开字段。版式也供离线制刊器调用。 */
import { stamp } from './museum-qr.js?v=1'

const ink = '#161d1a', paper = '#faf9f4', lime = '#d5fa61'
const sans = '"Helvetica Neue","PingFang SC",Arial,sans-serif'
const serif = 'Georgia,"Times New Roman",serif'

/** 所有字形用真实宽度排版，窄屏与桌面导出相同尺寸。 */
function type(ctx, px, family=sans, weight=650) {
  ctx.font = weight + ' ' + px + 'px ' + family
  ctx.letterSpacing = (px > 49 ? '-2.2' : px > 32 ? '-1' : '0') + 'px'
}

/** 优先在单词之间折行，遇到长单词或连续汉字再按字符拆分。 */
function lines(ctx, value, width) {
  const result = []
  let line = ''
  for (const word of value.split(/(\s+|[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff])/u).filter(Boolean)) {
    if (ctx.measureText(line + word).width > width && line.trim()) {
      result.push(line.trim())
      line = ''
    }
    for (const char of word) {
      if (ctx.measureText(line + char).width > width) { result.push(line.trim()); line = '' }
      line += char
    }
  }
  if (line.trim()) result.push(line.trim())
  return result
}

/** 完整保留短标题，长摘要用省略号收尾。 */
function paragraph(ctx, value, x, y, width, px, min, max, weight=650, family=sans) {
  let parts
  for (;;) {
    type(ctx, px, family, weight)
    parts = lines(ctx, value, width)
    const orphan = parts.length === 2 && Array.from(parts[1]).length < 4
    if (px <= min || (parts.length <= max && !orphan)) break
    px -= 2
  }
  if (parts.length > max) {
    const sentence = value.match(/^.+?[。！？]|^.+?[.!?](?=\s)/u)?.[0]
    if (sentence && lines(ctx, sentence, width).length <= max) parts = lines(ctx, sentence, width)
  }
  if (parts.length > max) {
    parts = parts.slice(0, max)
    const tail = Array.from(parts[max - 1])
    while (tail.length && ctx.measureText(tail.join('') + '…').width > width) tail.pop()
    parts[max - 1] = tail.join('').trimEnd() + '…'
  }
  if (parts.length > 1 && parts.at(-1).length < 5) {
    for (let i=parts.length - 1; i>0; i--) {
      if (!/[\u3040-\u9fff]/.test(parts[i-1])) break
      const previous = Array.from(parts[i-1])
      const take = Math.max(0, Math.floor((previous.length - Array.from(parts[i]).length) / 2))
      if (take > 1) {
        const join = previous.slice(-take).join('') + parts[i]
        if (ctx.measureText(join).width <= width) {
          parts[i] = join
          parts[i-1] = previous.slice(0, -take).join('')
        }
      }
    }
  }
  ctx.save()
  ctx.textBaseline = 'top'
  for (const part of parts) {
    ctx.fillText(part, x, y, width)
    y += Math.ceil(px * 1.17)
  }
  ctx.restore()
  return y
}

/** 单行数值和日期维持右侧基线。 */
function label(ctx, value, x, y, width, px, align='left', weight=650, family=sans) {
  type(ctx, px, family, weight)
  while (ctx.measureText(value).width > width && px > 17) type(ctx, --px, family, weight)
  ctx.save()
  ctx.textAlign = align
  ctx.fillText(value, x, y, width)
  ctx.restore()
}

/** 使用和网站一致的斜体印记，插图独立于标记区域。 */
function masthead(ctx, reverse=false) {
  ctx.save()
  ctx.translate(75, 67)
  ctx.rotate(-8 * Math.PI / 180)
  ctx.fillStyle = reverse ? lime : ink
  ctx.beginPath()
  ctx.roundRect(-29, -29, 58, 58, [19, 19, 24, 24])
  ctx.fill()
  ctx.fillStyle = reverse ? ink : lime
  label(ctx, 'm', 0, 13, 47, 54, 'center', 700, serif)
  ctx.restore()
  ctx.fillStyle = reverse ? paper : ink
  label(ctx, 'Meme Museum', 119, 80, 296, 40, 'left', 700, serif)
}

/** 二维码的匿名渠道参数只标记载体，永不包含用户标识。 */
function mark(ctx, data, cx, cy, size) {
  const url = new URL(data.url)
  url.searchParams.set('via', 'card')
  stamp(ctx, url.href, cx, cy, size)
}

/** 榜图印出期末日期、样本分母和具体计数单位。 */
function chart(ctx, data) {
  masthead(ctx)
  label(ctx, data.dates, 815, 77, 374, 29, 'right', 550)
  ctx.fillRect(46, 119, 769, 3)
  const [heading, phase] = data.title.split(' · ')
  label(ctx, heading, 40, 216, 533, 84, 'left', 700, serif)
  ctx.fillStyle = lime
  ctx.fillRect(581, 163, 234, 60)
  ctx.fillStyle = ink
  label(ctx, phase, 698, 204, 208, 31, 'center')
  ctx.fillStyle = '#48534b'
  label(ctx, data.scope, 49, 281, 400, 24, 'left', 500)
  label(ctx, data.metric, 815, 281, 364, 24, 'right', 500)
  if (data.single) {
    const row = data.rows[0]
    ctx.fillStyle = ink
    ctx.fillRect(46, 302, 769, 3)
    label(ctx, row.name, 43, 410, 763, 80)
    label(ctx, '#' + row.rank, 43, 566, 416, 124, 'left', 700, serif)
    label(ctx, String(row.count), 816, 566, 290, 123, 'right', 750)
    ctx.fillStyle = lime
    ctx.fillRect(46, 595, 768, 9)
  }
  const rowHeight = 308 / data.rows.length
  if (!data.single) data.rows.forEach((row, i) => {
    const y = 302 + i * rowHeight
    ctx.fillStyle = i ? '#c7ccc3' : ink
    ctx.fillRect(46, Math.round(y), 769, i ? 2 : 3)
    ctx.fillStyle = ink
    const base = y + rowHeight / 2 + (rowHeight > 80 ? 17 : 14)
    label(ctx, '#' + row.rank, 46, base, 86, 39, 'left', 500, serif)
    label(ctx, row.name, 140, base, 552, rowHeight > 80 ? 48 : 39)
    label(ctx, String(row.count), 815, base, 117, rowHeight > 80 ? 56 : 47, 'right', 750)
  })
  ctx.fillStyle = ink
  ctx.fillRect(859, 0, 341, 630)
  ctx.fillStyle = lime
  const [ratio,...unit] = data.sample.split(' ')
  label(ctx, ratio, 1029, 143, 276, 82, 'center', 700)
  ctx.fillStyle = paper
  label(ctx, unit.join(' '), 1029, 194, 285, 30, 'center', 530)
  ctx.fillStyle = '#53615b'
  ctx.fillRect(903, 237, 255, 2)
  mark(ctx, data, 1029, 390, 269)
  ctx.fillStyle = lime
  label(ctx, new URL(data.url).host + '/memes', 1029, 562, 291, 23, 'center')
}

/** 只加载馆内已核权的完整图片，不请求任意外部地址，加载失败则使用纯文字版。 */
async function art(path) {
  if (!path || !/^\/memes\/static\/(pixel-frog|frog|portraits)\/[\w.-]+\.(?:jpg|jpeg|webp|png|gif)$/.test(path)) return null
  const img = new Image()
  img.src = path
  try { await img.decode(); return img } catch { return null }
}

/** 署名、链接和二维码独立于原作，按原比例展示图片，避免裁切。 */
async function record(ctx, data) {
  const img = await art(data.image)
  const width = img ? 705 : 1200
  ctx.fillStyle = ink
  ctx.fillRect(0, 0, width, 630)
  masthead(ctx, true)
  ctx.fillStyle = lime
  label(ctx, data.eyebrow, width-48, 78, 210, 28, 'right', 550)
  ctx.fillStyle = '#627066'
  ctx.fillRect(45, 119, width-90, 2)
  if (img) {
    const s = Math.min(471 / img.naturalWidth, 600 / img.naturalHeight)
    const w = Math.round(s*img.naturalWidth), h = Math.round(s*img.naturalHeight)
    ctx.imageSmoothingEnabled = !data.image.includes('/pixel-frog/')
    ctx.drawImage(img, Math.round(953-w/2), Math.round(315-h/2), w, h)
  }
  ctx.fillStyle = paper
  const after = paragraph(ctx, data.title, 43, 160, img ? 616 : 1070, img ? 78 : 88, 38, 2, 700)
  ctx.fillStyle = '#d6ded5'
  const bottom = img ? 399 : 425
  const available = Math.min(3, Math.floor((bottom - after - 15) / 32))
  if (available > 0 && data.excerpt !== data.title) {
    paragraph(ctx, data.excerpt, 46, after + 15, img ? 606 : 809, 28, 25, available, 450)
  }
  ctx.fillStyle = '#627066'
  ctx.fillRect(45, 413, img ? 612 : 800, 2)
  const left = img ? 249 : 48
  const availableWidth = img ? 409 : 782
  ctx.fillStyle = paper
  if (data.credit) paragraph(ctx, data.credit, left, 465, availableWidth, img ? 22 : 29, 17, 3, 500)
  ctx.fillStyle = lime
  label(ctx, new URL(data.url).host + '/memes', left, 578, availableWidth, img ? 25 : 33)
  if (img) mark(ctx, data, 134, 513, 194)
  else mark(ctx, data, 1022, 466, 274)
}

/** 固定 1200 × 630 输出，复用到站内下载和 X 链接预览。 */
export async function paint(canvas, data) {
  canvas.width = 1200
  canvas.height = 630
  const ctx = canvas.getContext('2d', {alpha:false})
  ctx.fillStyle = paper
  ctx.fillRect(0, 0, 1200, 630)
  if (data.type === 'chart') chart(ctx, data)
  else await record(ctx, data)
}
