import * as Menu from '@radix-ui/react-dropdown-menu'
import { ArrowUp, ArrowUpRight, BookOpen, Check, ChevronDown, Cpu, FileText, Globe2, Layers, Leaf, Lightbulb, LoaderCircle, MessageCircle, Orbit as Planet, Paperclip, RefreshCw, TrendingUp, X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { Depth, PaperDetails } from '@/api'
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
  agent:'chat'|'research'|'paper'; setAgent:(agent:'chat'|'research'|'paper')=>void
  busy:boolean; chatReady:boolean; documentsAvailable:boolean; researchReady:boolean; unavailable:string; refresh:()=>void
  error?:string; submit:(files:File[],paperDetails?:PaperDetails)=>void; startChat:(files:File[])=>void
}

export default function Home({draft,setDraft,depth,setDepth,agent,setAgent,busy,chatReady,documentsAvailable,researchReady,unavailable,refresh,error,submit,startChat}:Props) {
  const [page, setPage] = useState(0)
  const [files, setFiles] = useState<File[]>([])
  const [fileError, setFileError] = useState('')
  const [paperDetails, setPaperDetails] = useState<PaperDetails>({
    author_name:'', department:'', institution:'', academic_year:'', acknowledgment:'',
  })
  const input = useRef<HTMLTextAreaElement>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const limit = agent === 'chat' ? 4000 : 500
  const valid = (draft.trim().length >= 3 && draft.trim().length <= limit)
    || (agent==='chat' && files.length>0 && !draft.trim())
  const ready = agent === 'chat' ? chatReady : researchReady
  const agentName = agent === 'chat' ? 'Chat' : agent === 'paper' ? 'Research Paper Agent' : 'Research Agent'
  function changeAgent(next:'chat'|'research'|'paper') {
    if (next==='paper') { setFiles([]); setFileError('') }
    setAgent(next)
  }
  function addFiles(fileList: FileList | null) {
    if (!fileList?.length) return
    const selected = Array.from(fileList)
    const allowed = new Set(['.pdf', '.png', '.jpg', '.jpeg', '.webp'])
    const invalid = selected.find(file => !allowed.has(file.name.slice(file.name.lastIndexOf('.')).toLowerCase()))
    if (invalid) {
      setFileError(`${invalid.name} is not supported. Choose PDF, PNG, JPG, JPEG, or WebP files.`)
      if (fileInput.current) fileInput.current.value = ''
      return
    }
    if (files.length + selected.length > 5) {
      setFileError('You can attach up to 5 files to a research session.')
      if (fileInput.current) fileInput.current.value = ''
      return
    }
    setFiles(current => [...current, ...selected])
    setFileError('')
    if (fileInput.current) fileInput.current.value = ''
  }
  return <div className="home fade-in">
    <div className="launch">
      <div className="intro">
        <div className="hero-copy">
          <div className="kicker"><span className="star" aria-hidden="true">✳</span> Your space to think</div>
          <h1>A clearer mind<br/><em>for a brighter idea.</em></h1>
          <p>Ask a quick question in Chat, or choose Research Agent when you want a source-backed report.</p>
        </div>
        <Orbit/>
      </div>
      <form className="composer" onSubmit={e=>{e.preventDefault(); if (valid && !busy && ready) agent === 'chat' ? startChat(files) : submit(files,agent==='paper'?paperDetails:undefined)}}>
        <textarea id="topic" ref={input} rows={2} placeholder={agent === 'chat' ? 'Ask anything…' : agent === 'paper' ? 'What topic should the paper investigate?' : 'Ask a research question…'} value={draft}
          aria-label={agent === 'chat' ? 'Message the assistant' : 'Research question'} maxLength={limit} disabled={busy}
          onKeyDown={e=>{if (e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault(); e.currentTarget.form?.requestSubmit()
          }}} onChange={e=>setDraft(e.target.value)}/>
        {agent==='paper'&&<fieldset className="paper-details">
          <legend>Paper title page <span>(optional)</span></legend>
          <div className="paper-details-grid">
            <label>Student name<input maxLength={120} value={paperDetails.author_name} placeholder="Name as it should appear"
              onChange={e=>setPaperDetails({...paperDetails,author_name:e.target.value})}/></label>
            <label>Department<input maxLength={160} value={paperDetails.department} placeholder="Department or program"
              onChange={e=>setPaperDetails({...paperDetails,department:e.target.value})}/></label>
            <label>College / university<input maxLength={180} value={paperDetails.institution} placeholder="Institution name"
              onChange={e=>setPaperDetails({...paperDetails,institution:e.target.value})}/></label>
            <label>Academic year<input maxLength={32} value={paperDetails.academic_year} placeholder="e.g. 2026–27"
              onChange={e=>setPaperDetails({...paperDetails,academic_year:e.target.value})}/></label>
          </div>
          <label className="paper-ack-label">Acknowledgment <span>(optional; included as supplied)</span>
            <textarea rows={2} maxLength={1200} value={paperDetails.acknowledgment} placeholder="Add a thank-you only if you want one in the paper"
              onChange={e=>setPaperDetails({...paperDetails,acknowledgment:e.target.value})}/>
          </label>
          <small>These details stay in your paper title block and are not sent to the writing model.</small>
        </fieldset>}
        <div className="flex items-center gap-3">
          <Menu.Root>
            <Menu.Trigger className="depth assistant-choice" aria-label={`Assistant, ${agentName}`}>
              {agent === 'chat' ? <MessageCircle size={16}/> : <BookOpen size={16}/>}<span>{agentName}</span><ChevronDown size={14}/>
            </Menu.Trigger>
            <Menu.Portal><Menu.Content sideOffset={8} align="start" collisionPadding={12} className="depth-menu">
              <Menu.Label>Choose an assistant</Menu.Label>
              <Menu.Item className="option" onSelect={()=>changeAgent('chat')}>
                <span><b>Chat</b><small>Everyday questions and conversation</small></span>
                {agent==='chat'&&<Check size={17} className="text-brand"/>}
              </Menu.Item>
              <Menu.Item className="option" onSelect={()=>changeAgent('research')}>
                <span><b>Research Agent</b><small>Source-backed research report</small></span>
                {agent==='research'&&<Check size={17} className="text-brand"/>}
              </Menu.Item>
              <Menu.Item className="option" onSelect={()=>changeAgent('paper')}>
                <span><b>Research Paper Agent</b><small>Full college paper structure with cited sources</small></span>
                {agent==='paper'&&<Check size={17} className="text-brand"/>}
              </Menu.Item>
            </Menu.Content></Menu.Portal>
          </Menu.Root>
          {agent !== 'chat' && <Menu.Root>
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
          </Menu.Root>}
          {(agent === 'research' || (agent==='chat' && documentsAvailable)) && <input ref={fileInput} className="sr-only" type="file" multiple
            accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp"
            aria-label="Choose documents" disabled={busy} onChange={e=>addFiles(e.currentTarget.files)}/>}
          {(agent === 'research' || (agent==='chat' && documentsAvailable)) && <button type="button" className="attach-button" disabled={busy || files.length >= 5} onClick={()=>fileInput.current?.click()}>
            <Paperclip size={16}/><span>Add files</span>
          </button>}
          <span className="ml-auto text-xs text-muted-foreground" aria-live="polite">{draft.length>(agent==='chat'?3900:430) ? `${draft.length}/${limit}` : draft && !valid ? 'Min. 3 characters' : ''}</span>
          <button type="submit" className="send" disabled={!valid || !ready || busy} aria-label={agent==='chat'?'Send message':agent==='paper'?'Generate research paper':'Start research'} title={agent==='chat'?'Send message':agent==='paper'?'Generate paper draft':'Start research'}>
            {busy ? <LoaderCircle className="animate-spin" size={20}/> : <ArrowUp size={23} strokeWidth={2.3}/>}
          </button>
        </div>
        {(agent === 'research' || (agent==='chat' && (files.length>0 || !documentsAvailable))) && <div className="attachment-area">
          <div className="attachment-heading"><span><Paperclip size={13}/>{files.length} of 5 files</span>
            <small>{agent==='chat'?'Chat document context':'Will be stored privately and linked when research starts'}</small></div>
          {agent==='chat' && !documentsAvailable && <small className="attachment-note">Document processing is unavailable right now.</small>}
          {files.length > 0 && <ul className="attachment-list" aria-label="Files to attach">
            {files.map((file,index)=><li key={`${file.name}-${file.size}-${file.lastModified}-${index}`}>
              <FileText size={15}/><span className="attachment-name" title={file.name}>{file.name}</span>
              <small>{file.size < 1024*1024 ? `${Math.max(1,Math.round(file.size/1024))} KB` : `${(file.size/1024/1024).toFixed(1)} MB`}</small>
              <button type="button" aria-label={`Remove ${file.name}`} title="Remove file" disabled={busy}
                onClick={()=>{setFiles(current=>current.filter((_,i)=>i!==index));setFileError('')}}><X size={14}/></button>
            </li>)}
          </ul>}
          {agent==='chat' && documentsAvailable && <small className="attachment-note">PDF, PNG, JPG, JPEG, and WebP. Files are OCR processed locally; extracted text is sent to Gemini with your question.</small>}
          {agent==='research' && <small className="attachment-note">PDF, PNG, JPG, JPEG, and WebP. Uploaded files are not analyzed in this research workflow yet.</small>}
        </div>}
      </form>
      {(unavailable || error || fileError) && <div className="error-box" role="alert">{unavailable || error || fileError} {(unavailable && (agent==='research'||!chatReady)) && <button className="underline" onClick={refresh}>Check again</button>}</div>}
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
      {agent==='paper' && <p className="note">Creates a structured, source-based college paper draft. Check your college’s rules, verify citations, and add any original work required before submission.</p>}
      <footer>Folio can make mistakes. Check important information against the sources.</footer>
  </div>
}
