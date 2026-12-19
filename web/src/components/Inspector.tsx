import { ArrowUpRight, Check, ChevronDown, Circle, CircleAlert, LoaderCircle } from 'lucide-react'
import type { Research, Source } from '@/api'
import { clean, host, safeUrl, sourceTitle, urlKey } from '@/lib/report'

const tabs = ['Sources','Verification','Activity'] as const
export type Panel = typeof tabs[number]
export const agentNames:Record<string,string> = {
  planner:'Planning the research',researcher:'Searching for sources',extraction:'Reading source material',
  credibility:'Evaluating credibility',analysis:'Analyzing the evidence',fact_checker:'Checking claims',
  writer:'Writing the report',paper_writer:'Drafting the research paper',reviewer:'Reviewing the document',
}
const label = (key:string)=>key.replaceAll('_',' ')
export function ActivityList({data}:{data:Research}) {
  return <ul className="activity-list">{Object.entries(data.agent_status).filter(([key])=>key!=='workflow').map(([name,state])=>
    <li key={name}>
      {state==='running'?<LoaderCircle className="animate-spin text-brand"/>:state==='completed'?<Check className="success"/>:state==='failed'?<CircleAlert className="text-brand"/>:<Circle/>}
      {agentNames[name] || label(name)}<small className="ml-auto capitalize">{state}</small>
    </li>)}</ul>
}

function Facts({values}:{values?:Record<string,unknown>}) {
  const entries=Object.entries(values||{}).filter(([,v])=>typeof v==='string'||typeof v==='number'||typeof v==='boolean')
  return <dl className="facts">{entries.map(([key,v])=><div key={key}><dt>{label(key)}</dt><dd>{clean(String(v))}</dd></div>)}</dl>
}

function SourceCard({source,selected,number}:{source:Source;selected:boolean;number:number}) {
  const score=source.credibility_score
  const href=safeUrl(source.url)
  return <details className="source-card" open={selected||undefined}>
    <summary>
      {number>0 && <span className="ref-number">{number}</span>}
      <span className="flex-1"><small>{host(source.url)}</small>{sourceTitle(source)}</span>
      {score!=null && <b className="score">{score}</b>} <ChevronDown size={15}/>
    </summary>
    <div className="source-body">
      <p className="font-medium">{source.source_type || 'Type unavailable'}</p>
      <p>{[source.author,source.published_date].filter(v=>typeof v==='string').join(' · ')}</p>
      {href && <a className="outbound" href={href} target="_blank" rel="noreferrer">Open source <ArrowUpRight size={15}/></a>}
      {score!=null && <>
        <p className="small-heading">Credibility · {score}/100</p>
        <p>{source.credibility_explanation}</p>
        <Facts values={source.credibility_components}/>
        {source.metadata_completeness!=null && <p>Metadata completeness · {source.metadata_completeness}%</p>}
        {source.evaluation_warnings?.map((w,i)=><p key={i} className="mt-2 text-muted-foreground">{w}</p>)}
      </>}
      {source.content && <details><summary>Excerpt</summary><p>{clean(source.content.slice(0,1400))}</p></details>}
      {source.source_metadata && <details><summary>Source metadata</summary><Facts values={source.source_metadata}/></details>}
      {source.extraction && <details><summary>Extraction</summary><Facts values={source.extraction}/>
        {source.extraction.metadata_recovered?.length ? <p>Recovered {source.extraction.metadata_recovered.map(label).join(', ')}</p> : null}</details>}
    </div>
  </details>
}

function Technical({data}:{data:Research}) {
  const tasks=Object.entries(data.task_progress || {})
  return <>
    <ActivityList data={data}/>
    {tasks.length>0 && <details className="details" open><summary>Search tasks ({tasks.length})</summary>
      {tasks.map(([name,t])=><div key={name} className="task">{clean(name)}<small>{[t.status,t.source_count!=null && t.source_count+' sources',t.duration_ms!=null && t.duration_ms+' ms', t.error].filter(Boolean).join(' · ')}</small></div>)}
    </details>}
    {data.research_plan?.subtopics?.length ? <details className="details"><summary>Research plan</summary>{data.research_plan.subtopics.map((s,i)=><p key={i} className="task">{clean(s)}</p>)}</details>:null}
    {data.analysis?.summary && <details className="details"><summary>Analysis</summary><p className="task">{clean(data.analysis.summary)}</p>
      {[...(data.analysis.patterns_and_trends || []),...(data.analysis.contradictions || [])].map((s,i)=><p key={i} className="task">{clean(s)}</p>)}</details>}
    {Object.keys(data.extraction_stats||{}).length>0 && <details className="details"><summary>Content extraction</summary><Facts values={data.extraction_stats}/></details>}
    {Object.keys(data.source_credibility||{}).length>0 && <details className="details"><summary>Scoring details</summary>
      <Facts values={data.source_credibility}/><p className="small-heading">Weights (%)</p>
      <Facts values={data.source_credibility?.weights as Record<string,unknown>}/></details>}
    <details className="details"><summary>Session details</summary>
      <Facts values={{session:data.research_id,stage:data.stage,search_time_ms:data.research_duration_ms}}/>
      {data.events?.map((e,i)=><div key={i} className="flex justify-between py-1 text-xs"><span>{label(e.event)}</span>{new Date(e.created_at).toLocaleTimeString()}</div>)}
    </details>
  </>
}

interface Props {
  panel:Panel; data:Research; refs:Source[]; show:(p:Panel,url?:string)=>void; focus:string
}
export default function Inspector({data,panel,show,refs,focus}:Props) {
  const sources=[...data.sources,...refs.filter(r=>!data.sources.some(s=>urlKey(s.url)===urlKey(r.url)))]
  const scores = sources.flatMap(s=>s.credibility_score!=null?[s.credibility_score]:[])
  const picked = (s:Source)=>!!focus && urlKey(s.url)===urlKey(focus)
  if (focus) sources.sort((a,b)=>Number(picked(b))-Number(picked(a)))
  return <>
    <div className="tabs">{tabs.map(t=><button aria-pressed={t===panel} key={t} onClick={()=>show(t)}>{t}</button>)}</div>
    <div className="panel-scroll" key={panel+focus}>
      {panel==='Sources' ? <>
        <h3>Source credibility</h3>
        {scores.length ? <>
          <p className="note">{scores.length} evaluated · {sources.filter(s=>s.prioritized).length} prioritized. Scores guide reading order and do not establish accuracy.</p>
          <details className="details"><summary>Score distribution</summary>
            {[0,20,40,60,80].map(v=>{
              const count=scores.filter(score=>score>=v && (score<v+20||v===80)).length
              return <div key={v} className="flex items-center gap-3 py-1 text-xs"><span className="w-16">{v}–{v===80?'100':'<'+(v+20)}</span><progress value={count} max={scores.length} className="h-2 flex-1 accent-brand"/>{count}</div>
            })}
          </details>
        </> : <p className="note">{sources.length?'Credibility scores are unavailable for this session.':'No sources collected yet.'}</p>}
        {Array.isArray(data.source_credibility?.warnings) && data.source_credibility.warnings.map((w,i)=><p key={i} className="note">{String(w)}</p>)}
        {sources.map((s,i)=><SourceCard key={s.url+i} selected={picked(s)} source={s} number={refs.findIndex(r=>urlKey(r.url)===urlKey(s.url))+1}/>)}
      </> : panel==='Verification' ? <>
        <h3>Claim verification</h3>
        <p className="note">{data.verified_claims.length ? 'These checks compare claims with the collected evidence. Review the original sources for context.' : 'No claim checks available yet.'}</p>
        {data.verified_claims.map((claim,i)=><div key={i} className="claim">
          <strong className={claim.status.toLowerCase()==='verified'?'success':'text-brand'}>{label(claim.status)}</strong>
          <h4>{clean(claim.claim)}</h4><p>{clean(claim.explanation)}</p>
          {claim.source_urls?.map((url,j)=>safeUrl(url)&&<button key={j} className="outbound mr-2" onClick={()=>show('Sources',url)}>{host(url)}<ArrowUpRight size={14}/></button>)}
          {claim.citation_issue && <p className="mt-3">{claim.citation_issue}</p>}
        </div>)}
      </> : <Technical data={data}/>}
    </div>
  </>
}
