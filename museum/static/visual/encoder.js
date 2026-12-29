/** 在独立线程内对单张图片提取 MobileNetV3 特征，完成后由主线程回收。 */
'use strict'
const modelHash='94502b8b941c685ef4c77a903782c578b06635895b6dc440b5777c7ad1fb698f'

/** 只接收本仓库核准的量化权重。每层按需查看同一块内存，不展开浮点权重副本。 */
async function readModel(bytes) {
  if (bytes.byteLength!==335012) throw Error('model length')
  const digest=await crypto.subtle.digest('SHA-256',bytes)
  if (Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('')!==modelHash)
    throw Error('model integrity')
  const info=new DataView(bytes), layers=[]
  for (let at=4;at<bytes.byteLength;) {
    const inputs=info.getUint16(at,true), outputs=info.getUint16(at+2,true)
    const kernel=info.getUint8(at+4), step=info.getUint8(at+5), op=info.getUint8(at+6)
    const wide=info.getUint8(at+7)>15, act=info.getUint8(at+7)%16
    const weights=[], scales=new Float32Array(outputs), offsets=new Float32Array(outputs)
    at+=8
    for (let o=0;o<outputs;o++) {
      scales[o]=info.getFloat32(at,true)
      offsets[o]=info.getFloat32(at+4,true)
      const count=inputs*kernel*kernel
      weights.push(wide ? new Int16Array(bytes,at+8,count) : new Int8Array(bytes,at+8,count))
      at+=count*(wide?2:1)+8
    }
    layers.push({inputs,outputs,kernel,step,op,act,weights,scales,offsets})
  }
  return layers
}

/** 整图白底输入，按照训练时 RGB 统计量归一化，保持通道各自连续。 */
function normalize(rgb,side) {
  const area=side*side, stride=rgb.length/area
  if (![160,224].includes(side) || (stride!==3 && stride!==4)) throw Error('input shape')
  const x=new Float32Array(area*3), mean=[.485,.456,.406], std=[.229,.224,.225]
  for(let c=0;c<3;c++) for(let i=0;i<area;i++) x[c*area+i]=(rgb[stride*i+c]/255-mean[c])/std[c]
  return x
}

/** 全局均值池化，仅保留每个通道的一项。 */
function average(x,area) {
  const out=new Float32Array(x.length/area)
  for (let c=0;c<out.length;c++) {
    let total=0
    for (let j=c*area;j<(c+1)*area;j++) total+=x[j]
    out[c]=total/area
  }
  return out
}

/** 对逐点卷积、深度卷积和第一层卷积做通道累加，最后折回浮点尺度。 */
function conv(x,side,layer) {
  const {inputs,outputs,kernel:k,step,op,act,weights,scales,offsets}=layer
  const area=side*side, dim=side/step, size=dim*dim, pad=k>>1
  const y=new Float32Array(size*outputs)
  for(let o=0;o<outputs;o++) {
    const w=weights[o], base=o*size
    if (k===1) {
      for(let c=0;c<inputs;c++) {
        const coeff=w[c], plane=c*area
        if (coeff===0) continue
        for(let j=0;j<size;j++) y[base+j]+=x[plane+j]*coeff
      }
    } else {
      for(let c=0;c<inputs;c++) {
        const plane=(op===3 ? o : c)*area
        for(let ky=0;ky<k;ky++) for(let kx=0;kx<k;kx++) {
          const coeff=w[(c*k+ky)*k+kx]
          if (coeff===0) continue
          const dx=kx-pad, dy=ky-pad
          const left=Math.max(0,Math.ceil(-dx/step)), right=Math.min(dim,Math.ceil((side-dx)/step))
          for(let r=0;r<dim;r++) {
            const source=r*step+dy
            if(source<0||source>=side) continue
            const start=plane+side*source+dx, out=base+r*dim
            for(let col=left;col<right;col++) y[out+col]+=x[start+col*step]*coeff
          }
        }
      }
    }
    for(let i=base;i<base+size;i++) {
      const z=y[i]*scales[o]+offsets[o]
      y[i]=act===1 ? Math.max(0,z) : act===2 ? z*Math.min(6,Math.max(0,z+3))/6 : z
    }
  }
  return y
}

/** 跳连与通道注意力只保留当前块的输入。结果为单位向量，不给出角色名。 */
function encode(layers,rgb,side=160) {
  let x=normalize(rgb,side), skip=null, reduced=null
  for(const layer of layers) {
    if (layer.op===4) {
      reduced=conv(average(x,side*side),1,layer)
    } else if (layer.op===5) {
      const gates=conv(reduced,1,layer)
      for(let c=0;c<gates.length;c++) {
        const scale=Math.min(6,Math.max(0,gates[c]+3))/6
        for(let i=c*side*side;i<(c+1)*side*side;i++) x[i]*=scale
      }
      reduced=null
    } else {
      if(layer.op===2) skip=x
      x=conv(x,side,layer)
      side/=layer.step
      if(layer.op===7) for(let i=0;i<x.length;i++) x[i]+=skip[i]
      if(layer.op===6||layer.op===7) skip=null
    }
  }
  const out=average(x,side*side), norm=Math.hypot(...out)
  if(out.length!==288||!(norm>0)) throw Error('feature shape')
  return out.map(v=>v/norm)
}

if (typeof module!=='undefined') {
  module.exports={readModel,encode}
} else {
  /** 权重只从同源固定地址读取。查询像素永远不进入请求，失败时由页面使用原算法。 */
  self.onmessage=async event=>{
    try {
      const response=await fetch('./encoder-v1.bin',{mode:'same-origin',redirect:'error',credentials:'omit'})
      if(!response.ok) throw Error('model unavailable')
      const feature=encode(await readModel(await response.arrayBuffer()),event.data)
      self.postMessage(feature,[feature.buffer])
    } catch {
      self.postMessage(null)
    }
  }
}
