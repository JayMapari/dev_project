import * as Menu from '@radix-ui/react-dropdown-menu'
import { ArrowUp, ArrowUpRight, Check, ChevronDown, Cpu, Globe2, Layers, Leaf, Lightbulb, LoaderCircle, Orbit as Planet, RefreshCw, TrendingUp } from 'lucide-react'
import { useRef, useState } from 'react'
import type { Depth } from '@/api'
import Orbit from './Orbit'

const options: [Depth,string][] = [
  ['brief','A quick overview'],['standard','A balanced exploration'],['detailed','A comprehensive report']
]
const ideas = [
  {icon:Cpu, label:'Technology', text:'How are AI agents changing the way we work?'},
  {icon:TrendingUp, label:'Economy', text:'What’s driving the next wave of global growth?'},
  {icon:Leaf, label:'Climate', text:'Can green hydrogen reshape clean energy?'},
  {icon:Planet, label:'Science', text:'What will the next decade of space exploration look like?'},
  {icon:Globe2, label:'Society', text:'How are cities adapting to extreme heat?'},
  {icon:Lightbulb, label:'Innovation', text:'Which battery technologies could replace lithium-ion?'},
]
interface Props {
  draft: string; setDraft: (s:string)=>void; depth:Depth; setDepth:(d:Depth)=>void
  busy:boolean; ready:boolean; unavailable:string; refresh:()=>void; error?:string; submit:()=>void
}

export default function Home({draft,setDraft,depth,setDepth,busy,ready,unavailable,refresh,error,submit}:Props) {
  const [page, setPage] = useState(0)
  const input = useRef<HTMLTextAreaElement>(null)
  const valid = draft.trim().length >= 3 && draft.trim().length <= 500
  return <div className="home fade-in">
    <div className="launch">
      <div className="intro">
        <div className="hero-copy">
          <div className="kicker"><span className="star" aria-hidden="true">✳</span> AI research assistant</div>
          <h1>What should we<br/><em>research today?</em></h1>
          <p>Explore a question and get a research report backed by sources.</p>
        </div>
        <Orbit/>
      </div>
      <form className="composer" onSubmit={e=>{e.preventDefault(); if (valid && !busy && ready) submit()}}>
        <textarea id="topic" ref={input} rows={2} placeholder="Ask a research question…" value={draft}
          aria-label="Research question" maxLength={500} disabled={busy}
          onKeyDown={e=>{if (e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault(); e.currentTarget.form?.requestSubmit()
          }}} onChange={e=>setDraft(e.target.value)}/>
        <div className="flex items-center gap-3">
          <Menu.Root>
            <Menu.Trigger className="depth" aria-label={`Research depth, ${depth}`}>
              <Layers size={16}/><span>{depth}</span><ChevronDown size={14}/>
            </Menu.Trigger>
            <Menu.Portal><Menu.Content sideOffset={8} align="start" collisionPadding={12} className="depth-menu">
              <Menu.Label>Research depth</Menu.Label>
              {options.map(([d,description])=><Menu.Item className="option" key={d} onSelect={()=>setDepth(d)}>
                <span><b className="capitalize">{d}</b><small>{description}</small></span>
                {depth===d&&<Check size={17} className="text-brand"/>}
              </Menu.Item>)}
            </Menu.Content></Menu.Portal>
          </Menu.Root>
          <span className="ml-auto text-xs text-muted-foreground" aria-live="polite">{draft.length>430 ? draft.length+'/500' : draft && !valid ? 'Min. 3 characters' : ''}</span>
          <button type="submit" className="send" disabled={!valid || !ready || busy} aria-label="Start research" title="Start research">
            {busy ? <LoaderCircle className="animate-spin" size={20}/> : <ArrowUp size={23} strokeWidth={2.3}/>}
          </button>
        </div>
      </form>
      {(unavailable || error) && <div className="error-box" role="alert">{unavailable || error} {unavailable && <button className="underline" onClick={refresh}>Check again</button>}</div>}
      <div className="ideas-title">
        <h2>Try a topic</h2>
        <button aria-label="Show more topics" onClick={()=>setPage(page ? 0 : 3)}><RefreshCw size={14}/> More ideas</button>
      </div>
      <div className="ideas" key={page}>
        {ideas.slice(page,page+3).map(({icon:Icon,label,text})=><button key={label} disabled={busy} onClick={()=>{setDraft(text);input.current?.focus()}}>
          <span><Icon size={16}/>{label}<ArrowUpRight className="ml-auto" size={15}/></span>
          {text}
        </button>)}
      </div>
    </div>
    <footer>Folio can make mistakes. Check important information against the sources.</footer>
  </div>
}
