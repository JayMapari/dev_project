import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ArrowUpRight, BookOpen, Check, ChevronDown, CircleAlert, Copy, Download, ExternalLink, FileSearch, LoaderCircle, Printer, RefreshCw, ShieldCheck } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, live, type DocumentTemplateId, type Research, type Report, type ResearchPaper, type Source } from '@/api'
import { article, citations, clean, documentText, host, paperDocumentText, safeUrl, sourceTitle, urlKey } from '@/lib/report'
import { Button } from './ui/button'
import { Dialog, DialogTitle, DialogContent } from './ui/dialog'
import Inspector, { type Panel, agentNames, ActivityList } from './Inspector'

function DocumentTools({data, text, downloadLabel='Download'}: {data:Research;text:string;downloadLabel?:string}) {
  const [status, setStatus] = useState('')
  useEffect(()=>{if (status) {
    const timer = setTimeout(()=>setStatus(''),2500)
    return ()=>clearTimeout(timer)
  }},[status])
  async function copy() {
    try { await navigator.clipboard.writeText(text); setStatus('Copied') }
    catch { setStatus('Copy unavailable. Try downloading instead.') }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([text],{type:'text/markdown;charset=utf-8'}))
    const link=document.createElement('a')
    link.href=url
    link.download=(data.query.replace(/[^\p{L}\p{N}]+/gu,'-').slice(0,75)||'research')+'.md'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  return <div className="flex flex-wrap items-center gap-1">
    <Button variant="ghost" size="sm" onClick={copy}>{status==='Copied'?<Check size={16}/>:<Copy size={16}/>}{status==='Copied'?'Copied':'Copy'}</Button>
    <Button variant="ghost" size="sm" onClick={download} title="Download Markdown"><Download size={16}/>{downloadLabel}</Button>
    <span role="status" className="text-xs">{status!=='Copied' && status}</span>
  </div>
}

function ReportTools({data, report}: {data:Research;report:Report}) {
  return <DocumentTools data={data} text={documentText(data, report)}/>
}

function PaperTools({data, paper}: {data:Research;paper:ResearchPaper}) {
  const [status, setStatus] = useState('')
  const [downloading, setDownloading] = useState(false)
  const client = useQueryClient()
  const regenerate = useMutation({
    mutationFn:()=>api.regeneratePaper(data.research_id),
    onSuccess:()=>client.invalidateQueries({queryKey:['session',data.research_id]}),
  })
  useEffect(()=>{if (status) {
    const timer = setTimeout(()=>setStatus(''),5000)
    return ()=>clearTimeout(timer)
  }},[status])
  async function downloadPdf() {
    setDownloading(true)
    setStatus('')
    try {
      const blob = await api.paperPdf(data.research_id)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = (paper.title.replace(/[^\p{L}\p{N}]+/gu,'-').slice(0,75)||'research-paper') + '.pdf'
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(()=>URL.revokeObjectURL(url),1000)
      setStatus('PDF downloaded')
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'The paper PDF could not be generated.')
    } finally {
      setDownloading(false)
    }
  }
  async function openPdfForPrinting() {
    // Open synchronously from the click so popup blockers allow the PDF tab.
    const printWindow = window.open('about:blank', '_blank')
    if (!printWindow) {
      setStatus('Allow pop-ups to open the PDF for printing or saving.')
      return
    }
    setDownloading(true)
    setStatus('')
    try {
      const blob = await api.paperPdf(data.research_id)
      const url = URL.createObjectURL(blob)
      printWindow.location.href = url
      printWindow.focus()
      window.setTimeout(()=>URL.revokeObjectURL(url),10*60*1000)
      setStatus('Opened the same PDF used by Download. Print or save it from the PDF viewer.')
    } catch (error) {
      printWindow.close()
      setStatus(error instanceof Error ? error.message : 'The paper PDF could not be generated.')
    } finally {
      setDownloading(false)
    }
  }
  return <div className="flex flex-wrap items-center gap-1 paper-tools">
    <Button size="sm" onClick={downloadPdf} disabled={downloading||live(data.status)}>
      {downloading?<LoaderCircle size={16} className="animate-spin"/>:<Download size={16}/>}{downloading?'Generating PDF…':'Download PDF'}
    </Button>
    <Button variant="ghost" size="sm" onClick={()=>regenerate.mutate()}
      disabled={!(data.status==='completed'||(data.status==='failed'&&(data.retry_stage==='reviewer'||data.retry_stage==='paper_writer')))||regenerate.isPending}
      title="Reuses the saved sources; no new web searches">
      {regenerate.isPending?<LoaderCircle size={16} className="animate-spin"/>:<RefreshCw size={16}/>}
      {regenerate.isPending?'Regenerating…':'Regenerate draft'}
    </Button>
    <DocumentTools data={data} text={paperDocumentText(data, paper)} downloadLabel="Markdown"/>
    <span role="status" className="text-xs">{status}</span>
    {regenerate.isError&&<span role="alert" className="text-xs">{regenerate.error.message}</span>}
    <Button variant="ghost" size="sm" onClick={openPdfForPrinting} disabled={downloading||live(data.status)}>
      {downloading?<LoaderCircle size={16} className="animate-spin"/>:<Printer size={16}/>}Print / Save PDF
    </Button>
  </div>
}

const documentTemplates:{id:DocumentTemplateId;label:string}[]=[
  {id:'general-research-paper',label:'General research paper'},
  {id:'ieee-conference',label:'IEEE conference paper'},
  {id:'technical-report',label:'Technical report'},
  {id:'literature-review',label:'Literature review'},
]

function DocumentExportTools({data}:{data:Research}) {
  const [templateId,setTemplateId]=useState<DocumentTemplateId>('general-research-paper')
  const [generating,setGenerating]=useState(false)
  const [pdfUrl,setPdfUrl]=useState('')
  const [validation,setValidation]=useState<Awaited<ReturnType<typeof api.documentPdf>>['validation']>(null)
  const [error,setError]=useState('')
  const [progress,setProgress]=useState('')
  const filename=(data.query.replace(/[^\p{L}\p{N}]+/gu,'-').replace(/^-|-$/g,'').slice(0,75)||'research-document')+'.pdf'
  useEffect(()=>()=>{if(pdfUrl) URL.revokeObjectURL(pdfUrl)},[pdfUrl])
  async function generate() {
    setGenerating(true);setError('');setProgress('Planning, rendering, compiling and validating the PDF…')
    try {
      const result=await api.documentPdf(data.research_id,templateId)
      const nextUrl=URL.createObjectURL(result.blob)
      setPdfUrl(nextUrl);setValidation(result.validation)
      setProgress(result.validation ? `PDF ready · ${result.validation.total_pages} page${result.validation.total_pages===1?'':'s'} · validation ${result.validation.status}` : 'PDF ready')
    } catch (reason) {
      setProgress('');setError(reason instanceof Error?reason.message:'The document PDF could not be generated.')
    } finally {setGenerating(false)}
  }
  return <section className="document-export" aria-label="Generate a formatted research PDF">
    <div className="document-export-controls">
      <label htmlFor={`document-template-${data.research_id}`}>PDF format</label>
      <select id={`document-template-${data.research_id}`} value={templateId} disabled={generating}
        onChange={event=>setTemplateId(event.target.value as DocumentTemplateId)}>
        {documentTemplates.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
      </select>
      <Button size="sm" onClick={generate} disabled={generating}>
        {generating?<LoaderCircle size={16} className="animate-spin"/>:<Download size={16}/>}
        {generating?'Generating PDF…':'Generate PDF'}
      </Button>
      {pdfUrl&&<a className="document-download" href={pdfUrl} download={filename}><Download size={15}/>Download</a>}
    </div>
    {progress&&<p className="document-export-status" role="status" aria-live="polite">{progress}</p>}
    {error&&<p className="document-export-error" role="alert">{error}</p>}
    {validation&&<div className="document-validation" aria-label="PDF validation results">
      <strong>PDF quality check · {validation.status}</strong>
      {validation.issues.length===0?<p>No validation issues found.</p>:<ul>
        {validation.issues.map((issue,index)=><li key={`${issue.issue_type}-${index}`}>
          <b>{issue.severity}</b>{issue.page_number?` · page ${issue.page_number}`:''}: {issue.description}
          <small>{issue.suggested_correction}</small>
        </li>)}
      </ul>}
      {validation.truncated&&<p className="note">Showing the first {validation.issues.length} of {validation.total_issues} issues.</p>}
    </div>}
    {pdfUrl&&<iframe className="document-preview" src={pdfUrl} title="Generated research PDF preview" />}
  </section>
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

function PaperReading({paper,refs,inspect,reviewPending=false}: {
  paper:ResearchPaper;refs:Source[];inspect:(url:string)=>void;reviewPending?:boolean
}) {
  const details=paper.paper_details||{author_name:'',department:'',institution:'',academic_year:'',acknowledgment:''}
  function markdown(body:string) {
    return <Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
      img:()=>null,
      h1:({children})=><h3>{children}</h3>,h2:({children})=><h3>{children}</h3>,
      a:({href,children})=>{
        const raw=href||''
        const match=/^#cite-(\d+)$/.exec(raw)
        const index=match?+match[1]-1:refs.findIndex(r=>urlKey(r.url)===urlKey(raw))
        const label=String(children)
        const readable=!/^(?:https?:\/\/|www\.|\[?\d+\]?$)/i.test(label)
        if(refs[index]) return <>{readable&&children}<button className="cite" title={sourceTitle(refs[index])}
          aria-label={`Inspect citation ${index+1}`} onClick={()=>inspect(refs[index].url)}>{index+1}</button></>
        return safeUrl(raw)?<a href={safeUrl(raw)} target="_blank" rel="noopener noreferrer">{readable?children:host(raw)}</a>:<>{children}</>
      },
    }}>{body.replace(/\[(\d{1,3})\](?!\()/g,(raw,n)=>refs[Number(n)-1]?`[${n}](#cite-${n})`:raw)}</Markdown>
  }
  return <article className="reading paper-reading paper-print-target">
    <header className="paper-title-block">
      <div className="paper-draft-label">College research paper draft</div>
      <h1>{clean(paper.title)}</h1>
      <p>{clean(details.author_name)||'[Student name]'}</p>
      <p>{clean(details.department)||'[Department / program]'}</p>
      <p>{clean(details.institution)||'[College / university]'}</p>
      <p>Academic Year: {clean(details.academic_year)||'[Academic year]'}</p>
    </header>
    <div className="paper-columns">
      <section className="paper-abstract"><h2>Abstract—</h2>{markdown(paper.abstract)}</section>
      {paper.keywords.length>0&&<p className="paper-keywords"><strong>Index Terms—</strong>{paper.keywords.map(clean).join(', ')}</p>}
      {paper.sections.map((section,i)=><section key={`${section.title}-${i}`}>
        <h2>{clean(section.title)}</h2>{markdown(section.content)}
      </section>)}
      {details.acknowledgment&&<section className="paper-acknowledgment"><h2>ACKNOWLEDGMENT</h2><p>{clean(details.acknowledgment)}</p></section>}
      {refs.length>0&&<section className="paper-reference-section"><h2>REFERENCES</h2><ol className="references">{refs.map((ref,i)=><li key={ref.url}>
        <button onClick={()=>inspect(ref.url)}><span className="ref-number">{i+1}</span>
          <span>{[ref.author,sourceTitle(ref),ref.publisher,ref.published_date].filter(Boolean).join('. ')}.<small>{host(ref.url)}</small></span></button>
        <a href={safeUrl(ref.url)} rel="noopener noreferrer" target="_blank" aria-label={`Open reference ${i+1}`}><ArrowUpRight size={18}/></a>
      </li>)}</ol></section>}
    </div>
    <p className="note paper-screen-note">{reviewPending?'Reviewer check is pending. This saved draft is available, but has not passed the reviewer. ':'This is a source-based draft, not evidence of original experiments. '}Verify each citation and follow your college’s submission and AI-use policies.</p>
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
  const retryLabel = stage==='analysis'?'analysis':stage==='claim_extraction'?'claim extraction':stage==='fact_check'?'fact-checking':
    stage==='reviewer'?'review':
    stage==='paper_writer'?'paper drafting':stage==='writer'?'report writing':null
  const issue = data.errors?.find(s=>!s.includes('Research workflow failed (RuntimeError)'))
  return <div className="error-box my-7" role="alert">
    <h2 className="flex items-center gap-2 font-semibold"><CircleAlert size={18}/>{stage==='paper_writer'?'Paper drafting paused':stage==='writer'?'Report writing paused':stage==='reviewer'?'Document review paused':'Research could not finish'}</h2>
    {issue && <p className="mt-3">{clean(issue)}</p>}
    <p className="my-3">{stage==='analysis'?'Your sources are saved. Retrying analysis reuses them and skips the searches.':stage?'Your research is saved. Retrying uses Gemini and skips the searches.':'Check provider access in Settings or start a new research session.'}</p>
    {stage ? <Button disabled={retry.isPending} size="sm" onClick={()=>retry.mutate()}><RefreshCw size={14}/>Retry {retryLabel}</Button> :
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
  const isPaper = data?.output_format==='ieee_paper'
  const reviewPending = data?.status==='failed'&&data.retry_stage==='reviewer'
  const report = useQuery({queryKey:['report',id], queryFn:({signal})=>api.report(id,signal), enabled:data?.status==='completed'&&!isPaper})
  const paper = useQuery({queryKey:['paper',id], queryFn:({signal})=>api.paper(id,signal), enabled:(data?.status==='completed'||reviewPending)&&isPaper})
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
  const refs = citations(data,isPaper?paper.data:report.data)
  const date = data.events?.[0]?.created_at
  return <div className="workspace fade-in">
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <p className="byline"><FileSearch size={16}/>{isPaper?'College research paper draft':`${data.depth} research`}{date && <> · {new Date(date).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})}</>}</p>
      {report.data && <ReportTools data={data} report={report.data}/>}
      {paper.data && <PaperTools data={data} paper={paper.data}/>}
    </div>
    {!isPaper&&<h1>{clean(data.query)}</h1>}
    <div className="tools">
      <Button variant="outline" size="sm" onClick={()=>show('Sources')}><BookOpen/>Sources <span>{data.sources.length}</span></Button>
      <Button variant="outline" size="sm" onClick={()=>show('Verification')}><ShieldCheck/>Verification <span>{data.verified_claims.length}</span></Button>
      <Button variant="outline" size="sm" onClick={()=>show('Activity')}><Activity/>Activity</Button>
    </div>
    {session.isError && <button role="alert" className="note" onClick={()=>session.refetch()}>Connection interrupted. Refresh status</button>}
    {live(data.status) && <Progress data={data}/>}
    {data.status==='failed' && <Failed data={data} fresh={fresh}/>}
    {reviewPending && isPaper && (paper.data ?
      <PaperReading paper={paper.data} refs={refs} inspect={url=>show('Sources',url)} reviewPending/> :
      paper.isError ? <Button className="mt-6" onClick={()=>paper.refetch()}>Retry loading saved paper</Button> :
      <p className="note">Loading the saved paper draft…</p>)}
    {data.status==='completed' && (isPaper ? paper.data ? <PaperReading paper={paper.data} refs={refs} inspect={url=>show('Sources',url)}/> :
      paper.isError ? <Button className="mt-6" onClick={()=>paper.refetch()}>Retry loading paper</Button> : <p className="note">Loading paper draft…</p> :
      report.data ? <Reading data={data} report={report.data} refs={refs} inspect={url=>show('Sources',url)}/> :
      report.isError ? <Button className="mt-6" onClick={()=>report.refetch()}>Retry loading report</Button> : <p className="note">Loading report…</p>)}
    {data.status==='completed' && (isPaper ? !!paper.data : !!report.data) && <DocumentExportTools data={data}/>}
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
