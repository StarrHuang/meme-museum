// 仅在用户打开分享卡时加载。许可证见 museum-qr.js.LICENSE.txt。
import qrcode from 'qrcode-generator'

/** 在画布上按整数像素绘制含四格静区的二维码，不向第三方提交站内地址。 */
export function stamp(ctx, href, cx, cy, size) {
  const qr = qrcode(0, 'M')
  qr.addData(new URL(href).href, 'Byte')
  qr.make()
  const n = qr.getModuleCount()
  const step = Math.floor(size / (n + 8))
  if (step < 2) throw new RangeError('QR')
  const x = Math.round(cx - step * n / 2)
  const y = Math.round(cy - step * n / 2)
  ctx.fillStyle = '#fff'
  ctx.fillRect(x - 4 * step, y - 4 * step, (n + 8) * step, (n + 8) * step)
  ctx.fillStyle = '#151b19'
  for (let j = 0; j < n; j++) {
    for (let i = 0; i < n; i++) {
      if (qr.isDark(j, i)) ctx.fillRect(x + step * i, y + step * j, step, step)
    }
  }
}
