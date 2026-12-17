import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ArrowUpRight, BookOpen, Check, ChevronDown, CircleAlert, Copy, Download, ExternalLink, FileSearch, LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, live, type Research, type Report, type Source } from '@/api'
import { article, citations, clean, documentText, host, safeUrl, sourceTitle, urlKey } from '@/lib/report'
import { Button } from './ui/button'
import { Dialog, DialogTitle, DialogContent } from './ui/dialog'
import Inspector, { type Panel, agentNames, ActivityList } from './Inspector'

function ReportTools({data, report}: {data:Research;report:Report}) {
  const [status, setStatus] = useState('')
  useEffect(()=>{if (status) {
    const timer = setTimeout(()=>setStatus(''),2500)
    return ()=>clearTimeout(timer)
  }},[status])
  async function copy() {
    try { await navigator.clipboard.writeText(documentText(data, report)); setStatus('Copied') }
    catch { setStatus('Copy unavailable. Try downloading instead.') }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([documentText(data,report)],{type:'text/markdown;charset=utf-8'}))
    const link=document.createElement('a')
    link.href=url
    link.download=(data.query.replace(/[^\p{L}\p{N}]+/gu,'-').slice(0,75)||'research')+'.md'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  return <div className="flex flex-wrap items-center gap-1">
    <Button variant="ghost" size="sm" onClick={copy}>{status==='Copied'?<Check size={16}/>:<Copy size={16}/>}{status==='Copied'?'Copied':'Copy'}</Button>
    <Button variant="ghost" size="sm" onClick={download} title="Download Markdown"><Download size={16}/>Download</Button>
    <span role="status" className="text-xs">{status!=='Copied' && status}</span>
  </div>
}

function Reading({data,report,refs,inspect}: {data:Research;report:Report;refs:Source[];inspect:(url:string)=>void}) {
  return <article className="reading">
    {article(data,report).map(({title,body},i)=><section key={i}>
      <h2>{clean(title)}</h2>
      <Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
        img:()=>null,
        h1:({children})=><h3>{children}</h3>,h2:({children})=><h3>{children}</h3>,
        a:({href,children})=>{
          const raw = href || ''
          const n = /^#cite-(\d+)$/.exec(raw)
          const index = n ? +n[1]-1 : refs.findIndex(r=>urlKey(r.url)===urlKey(raw))
          const label=String(children)
          const readable = !/^(?:https?:\/\/|www\.|\[?\d+\]?$)/i.test(label)
          if (refs[index]) return <>{readable && children}<button className="cite" title={sourceTitle(refs[index])}
            aria-label={`Inspect citation ${index+1}`} onClick={()=>inspect(refs[index].url)}>{index+1}</button></>
          return safeUrl(raw) ? <a href={safeUrl(raw)} target="_blank" rel="noopener noreferrer">{readable?children:host(raw)}</a> : <>{children}</>
        },
      }}>{body.replace(/\[(\d{1,3})\](?!\()/g,(raw,n)=>refs[Number(n)-1]?`[${n}](#cite-${n})`:raw)}</Markdown>
    </section>)}
    {refs.length>0 && <section><h2>References</h2><ol className="references">{refs.map((ref,i)=>
      <li key={ref.url}><button onClick={()=>inspect(ref.url)}><span className="ref-number">{i+1}</span>
        <span>{sourceTitle(ref)}<small>{host(ref.url)}</small></span></button>
        <a href={safeUrl(ref.url)} rel="noopener noreferrer" target="_blank" aria-label={`Open reference ${i+1}`}><ArrowUpRight size={18}/></a>
      </li>)}</ol></section>}
  </article>
}

function Progress({data}:{data:Research}) {
  const current = Object.keys(data.agent_status).find(k=>data.agent_status[k]==='running')
  const tasks = Object.values(data.task_progress || {})
  const count = tasks.filter(t=>['completed','failed'].includes(t.status)).length
  const last = data.events?.at(-1)?.created_at
  const idle = last && Date.now()-Date.parse(last)>360000
  return <div className="progress-box">
    <div role="status" className="flex items-center gap-3 font-semibold"><LoaderCircle size={20} className="animate-spin text-brand"/>
      {data.status==='queued'?'Research queued':current?agentNames[current] || clean(current):'Preparing your research'}
    </div>
    {idle && <p className="note">No recent updates. The server still lists this session as {data.status}.</p>}
    {tasks.length>0 && <p className="note">{count} of {tasks.length} searches finished · {data.sources.length} sources collected</p>}
    <ActivityList data={data}/>
  </div>
}

function Failed({data,fresh}:{data:Research;fresh:()=>void}) {
  const client = useQueryClient()
  const retry = useMutation({mutationFn:()=>api.retry(data.research_id), onSuccess:()=>{
    client.invalidateQueries({queryKey:['session',data.research_id]})
    client.invalidateQueries({queryKey:['history']})
  }})
  const stage = data.retry_stage
  const issue = data.errors?.find(s=>!s.includes('Research workflow failed (RuntimeError)'))
  return <div className="error-box my-7" role="alert">
    <h2 className="flex items-center gap-2 font-semibold"><CircleAlert size={18}/>{stage==='writer'?'Report writing paused':stage==='reviewer'?'Report review paused':'Research could not finish'}</h2>
    {issue && <p className="mt-3">{clean(issue)}</p>}
    <p className="my-3">{stage?'Your research is saved. Retrying uses Gemini and skips the searches.':'Check provider access in Settings or start a new research session.'}</p>
    {stage ? <Button disabled={retry.isPending} size="sm" onClick={()=>retry.mutate()}><RefreshCw size={14}/>Retry report {stage==='reviewer'?'review':'writing'}</Button> :
      <Button size="sm" onClick={fresh}>New research</Button>}
    {retry.isError && <p>{retry.error.message}</p>}
  </div>
}

export default function Workspace({id,fresh}:{id:string;fresh:()=>void}) {
  const client=useQueryClient()
  const [panel,setPanel]=useState<Panel|null>(null)
  const [focus,setFocus]=useState('')
  const session = useQuery({
    queryKey:['session',id], queryFn:({signal})=>api.research(id,signal),
    refetchInterval:q=>live(q.state.data?.status)?3000:false,
  })
  const data = session.data
  const report = useQuery({queryKey:['report',id], queryFn:({signal})=>api.report(id,signal), enabled:data?.status==='completed'})
  const last = useRef<string>('')
  useEffect(()=>{
    if (data && last.current!==data.status) {
      last.current=data.status
      client.invalidateQueries({queryKey:['history']})
    }
  },[client,data])
  function show(tab:Panel, url='') {
    setFocus(url)
    setPanel(tab)
  }
  if (!data) return <div className="load-screen">{session.isError ? <>
    <p>{session.error.message}</p><Button onClick={()=>session.refetch()}>Try again</Button>
  </> : <><LoaderCircle className="animate-spin text-brand" />Opening research…</>}</div>
  const refs = citations(data,report.data)
  const date = data.events?.[0]?.created_at
  return <div className="workspace fade-in">
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <p className="byline"><FileSearch size={16}/>{data.depth} research {date && <> · {new Date(date).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})}</>}</p>
      {report.data && <ReportTools data={data} report={report.data}/>}
    </div>
    <h1>{clean(data.query)}</h1>
    <div className="tools">
      <Button variant="outline" size="sm" onClick={()=>show('Sources')}><BookOpen/>Sources <span>{data.sources.length}</span></Button>
      <Button variant="outline" size="sm" onClick={()=>show('Verification')}><ShieldCheck/>Verification <span>{data.verified_claims.length}</span></Button>
      <Button variant="outline" size="sm" onClick={()=>show('Activity')}><Activity/>Activity</Button>
    </div>
    {session.isError && <button role="alert" className="note" onClick={()=>session.refetch()}>Connection interrupted. Refresh status</button>}
    {live(data.status) && <Progress data={data}/>}
    {data.status==='failed' && <Failed data={data} fresh={fresh}/>}
    {data.status==='completed' && (report.data ? <Reading data={data} report={report.data} refs={refs} inspect={url=>show('Sources',url)}/> :
      report.isError ? <Button className="mt-6" onClick={()=>report.refetch()}>Retry loading report</Button> : <p className="note">Loading report…</p>)}
    <details className="activity"><summary>Agent activity <ChevronDown size={16}/></summary><ActivityList data={data}/>
      <Button variant="ghost" className="mt-2" onClick={()=>show('Activity')}>Technical details <ExternalLink size={15}/></Button></details>
    <Dialog open={!!panel} onOpenChange={o=>{if (!o) setPanel(null)}}>
      {panel && <DialogContent drawer className="inspector">
        <DialogTitle className="dialog-title">Research details</DialogTitle>
        <Inspector data={data} panel={panel} show={show} focus={focus} refs={refs}/>
      </DialogContent>}
    </Dialog>
  </div>
}
