/** 以一次一张的形式读取审核端 RGB 缩略图，与浏览器共用同一编码器。 */
'use strict'
const fs=require('node:fs')
const path=require('node:path')
const {readModel,encode}=require('../museum/static/visual/encoder.js')

/** 输出单位向量的逐图 8 位量化值。零长度输入表示已经结束。 */
async function run() {
  const data=fs.readFileSync(path.join(__dirname,'../museum/static/visual/encoder-v1.bin'))
  const net=await readModel(data.buffer.slice(data.byteOffset,data.byteOffset+data.byteLength))
  const rgb=Buffer.alloc(160*160*3)
  let pos=0
  for await(const input of process.stdin) {
    let off=0
    while(off<input.length) {
      const count=input.copy(rgb,pos,off,off+rgb.length-pos)
      pos+=count
      off+=count
      if(pos!==rgb.length) continue
      const v=encode(net,rgb)
      const scale=127/Math.max(...v.map(Math.abs))
      const packed=Int8Array.from(v,x=>Math.round(x*scale))
      process.stdout.write(Buffer.from(packed.buffer).toString('base64')+'\n')
      pos=0
    }
  }
  if(pos!==0) throw Error('truncated input')
}
run().catch(()=>{process.exitCode=1})
