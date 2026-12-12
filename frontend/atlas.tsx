import React, {useState,useRef} from 'react'
import {createRoot} from 'react-dom/client'

type Card={id:string,title:string,slug:string,src:string,kind:string,url:string,label?:string}
type Graph={center:Card,nodes:Card[],lang:string,labels:string[]}

/** 将角色与有资料依据的关系放在同一视野。窄屏采用交错双列，点击节点可重新定位。 */
function Atlas({center,nodes,lang,labels}:Graph){
  const container=useRef<HTMLDivElement>(null)
  const [scale,setScale]=useState(1)
  const [choice,setChoice]=useState(center)
  const [mobile,setMobile]=useState(false)
  React.useEffect(()=>{
    const observer=new ResizeObserver(([el])=>setMobile(el.contentRect.width<600))
    if(container.current)observer.observe(container.current)
    return ()=>observer.disconnect()
  },[])
  const width=mobile?340:900, cols=mobile?2:4,top=mobile?84:102, gap=mobile?138:182
  const h=top+84+Math.ceil(nodes.length/cols)*gap,half=width/2
  const at=nodes.map((node,i)=>{
    const count=Math.min(cols,nodes.length-Math.floor(i/cols)*cols)
    return {node,x:width/count*((i%cols)+.5),y:top+gap+Math.floor(i/cols)*gap}
  })
  const selected=(choice.id===center.id)
  const to='/memes/'+lang+'/universe/'+choice.slug+'/'
  /** 还原当前中心和比例。 */
  function reset(){setScale(1);setChoice(center);container.current?.scrollTo(0,0)}
  return <section className="orbit">
    <div className="orbit-tools">
      <input type="range" min={1} max={2.5} step={.1} value={scale} aria-label={labels[0]} onChange={e=>setScale(+e.target.value)}/>
      <button onClick={reset}>{labels[1]}</button>
    </div>
    <div ref={container} className="orbit-scroll">
    <div className="orbit-plane" style={{width:scale*100+'%',aspectRatio:width+'/'+h}}>
      <svg viewBox={'0 0 '+width+' '+h} aria-hidden="true">
      {at.map(({x,y,node})=><path key={node.id} d={'M'+half+','+top+' C'+half+','+(top+105)+' '+x+','+(y-100)+' '+x+','+y} stroke={node.id===choice.id?'#bde73e':'#7f9186'} strokeWidth={node.id===choice.id?3:1.6} strokeDasharray={node.kind==='works'?'4 5':'none'} fill="none"/>)}
      </svg>
      {[{node:center,x:half,y:top},...at].map(({node,x,y})=>
        <button key={node.id} className="satellite" aria-pressed={node.id===choice.id} onClick={()=>setChoice(node)} style={{left:x*100/width+'%',top:y*100/h+'%'}}>
          {node.src?<img src={node.src} alt="" referrerPolicy="no-referrer"/>:<b>{node.title.slice(0,1)}</b>}
          <span>{node.title}</span>
        </button>)}
    </div></div>
    <div className="orbit-caption" aria-live="polite"><strong>{choice.title}</strong>{!selected&&<span>{choice.label}</span>}<a href={choice.url}>{choice.kind==='wiki'?labels[2]:choice.title} ↗</a>
    {!selected&&choice.kind==='wiki'&&<a href={to}>{labels[3]} →</a>}</div>
  </section>
}
const target=document.getElementById('constellation')
if(target)createRoot(target).render(<Atlas {...JSON.parse(document.getElementById('graph-data')!.textContent!)}/>)
