import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronDown, CircleHelp, Clock3, FileText, History, Library, Menu, Moon, PanelLeft, Plus, Search, Settings2, Sun } from 'lucide-react'
import { api, live, type Depth, type Session } from './api'
import { clean } from './lib/report'
import { Button } from './components/ui/button'
import { Dialog, DialogContent, DialogTitle } from './components/ui/dialog'
import Home from './components/Home'
const Workspace = lazy(() => import('./components/Workspace'))

type Modal = 'settings' | 'help' | 'search' | 'reports' | 'menu' | null
const currentId = () => /^#\/research\/([a-f0-9-]+)$/i.exec(location.hash)?.[1] || ''
const depths: Depth[] = ['brief', 'standard', 'detailed']
const iconClass = 'text-muted-foreground hover:text-foreground'

function groupDate(when: string) {
  const today = new Date()
  const day = new Date(when).toDateString()
  if (day === today.toDateString()) return 'Today'
  today.setDate(today.getDate() - 1)
  if (day === today.toDateString()) return 'Yesterday'
  return new Date(when).toLocaleDateString(undefined, { month:'short', day:'numeric', year:'numeric' })
}

function SessionList({ rows, active, select, group = false }: {
  rows: Session[]; active: string; select: (id: string) => void; group?: boolean
}) {
  const [expanded, setExpanded] = useState<string[]>([])
  const topics = new Map<string, Session[]>()
  for (const row of rows) {
    const key = group ? row.query.trim().toLowerCase() : row.research_id
    const list = topics.get(key) || []
    list.push(row)
    topics.set(key, list)
  }
  let last = ''
  return [...topics.entries()].map(([key, runs]) => {
    const row = runs.find(s => s.research_id === active) || runs[0]
    const date = groupDate(runs[0].created_at)
    const show = last !== date
    last = date
    const open = expanded.includes(key)
    return <div key={key}>
      {show && <h3 className="day">{date}</h3>}
      <div className={'session-line ' + (active === row.research_id ? 'selected' : '')}>
        <button onClick={() => select(row.research_id)} title={clean(row.query) + ' · ' + row.status}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
          <FileText size={15} className="shrink-0 text-muted-foreground"/>
          <span className="min-w-0 flex-1 truncate">{clean(row.query)}</span>
          {live(row.status) && <span className="live-dot" aria-label="In progress" />}
          {!group && <span className="session-state">{row.status} · {new Date(row.created_at).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</span>}
        </button>
        {runs.length > 1 && <button aria-label={`Show ${runs.length} runs`} aria-expanded={open}
          className="runs" onClick={() => setExpanded(open ? expanded.filter(v=>v!==key) : [...expanded, key])}>
          {runs.length}<ChevronDown size={12} className={open ? 'rotate-180' : ''}/>
        </button>}
      </div>
      {open && <div className="ml-5 border-l pl-2">{runs.map(run =>
        <button key={run.research_id} onClick={()=> select(run.research_id)}
          className={`run ${active === run.research_id ? 'selected' : ''}`}>
          <span>{run.status}</span><span>{new Date(run.created_at).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})}</span>
        </button>)}</div>}
    </div>
  })
}

function ProviderCheck({provider}: {provider: 'gemini' | 'tavily'}) {
  const check = useMutation({mutationFn: () => api.access(provider)})
  return <div className="flex items-center justify-between gap-3 py-2">
    <span className="capitalize">{provider}</span>
    <span className="text-sm text-muted-foreground" role="status">{check.data?.status || (check.isError ? 'Unavailable' : '')}</span>
    <Button size="sm" variant="outline" onClick={()=>check.mutate()} disabled={check.isPending}>{check.isPending ? 'Checking…' : 'Check access'}</Button>
  </div>
}

export default function App() {
  const [id,setId] = useState(currentId)
  const [dark,setDark] = useState(() => localStorage.getItem('folio.theme') === 'dark')
  const [collapsed,setCollapsed] = useState(() => localStorage.getItem('folio.collapsed') === 'true')
  const [modal,setModal] = useState<Modal>(null)
  const [term,setTerm] = useState('')
  const [draft,setDraft] = useState('')
  const [defaultDepth, setDefaultDepth] = useState<Depth>(() => depths.find(d=>d===localStorage.getItem('folio.depth')) || 'detailed')
  const [depth,setDepth] = useState<Depth>(defaultDepth)
  const main = useRef<HTMLElement>(null)
  const client = useQueryClient()
  const history = useQuery({ queryKey:['history'], queryFn:({signal}) => api.history(signal), refetchInterval: 15000 })
  const ready = useQuery({ queryKey:['ready'], queryFn:({signal})=>api.ready(signal), refetchInterval:60000 })
  const sessions = history.data || []
  function navigate(next: string) {
    setModal(null)
    location.hash = next ? '/research/' + next : '/'
    setId(next)
    main.current?.scrollTo(0,0)
  }
  const submit = useMutation({
    mutationFn: ({topic,depth}: {topic:string; depth:Depth}) => api.submit(topic,depth),
    onSuccess: ({ research_id }) => {
      setDraft('')
      client.invalidateQueries({queryKey:['history']})
      navigate(research_id)
    }
  })
  function fresh() {
    if (submit.isPending) return
    setDepth(defaultDepth)
    setDraft('')
    submit.reset()
    navigate('')
    requestAnimationFrame(()=>document.getElementById('topic')?.focus())
  }
  function open(next: Modal) {
    setTerm('')
    setModal(next)
  }
  useEffect(()=>{
    const changed = () => { setId(currentId()); setModal(null); main.current?.scrollTo(0,0) }
    const keyboard = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault(); open('search')
      }
    }
    window.addEventListener('hashchange', changed)
    window.addEventListener('keydown', keyboard)
    return () => { window.removeEventListener('hashchange',changed); window.removeEventListener('keydown', keyboard) }
  },[])
  useEffect(()=>{
    document.documentElement.classList.toggle('dark',dark)
    localStorage.setItem('folio.theme',dark ? 'dark' : 'light')
    localStorage.setItem('folio.collapsed',String(collapsed))
    localStorage.setItem('folio.depth',defaultDepth)
  },[dark,collapsed,defaultDepth])

  const toggle = <Button size="icon" variant="ghost" className={iconClass} aria-label={collapsed?'Expand sidebar':'Collapse sidebar'}
    onClick={()=>setCollapsed(!collapsed)}><PanelLeft size={19}/></Button>
  const list = (group: boolean) => {
    const rows = group ? sessions : sessions.filter(s => (modal!=='reports'|| s.status==='completed') && s.query.toLowerCase().includes(term.trim().toLowerCase()))
    if (history.isLoading) return <p className="note">Loading history…</p>
    if (history.isError && !rows.length) return <Button variant="ghost" onClick={()=>history.refetch()}>Reload history</Button>
    if (!rows.length) return <p className="note">{term ? 'No matching research.' : modal==='reports' ? 'No completed reports yet.' : 'Your research will appear here.'}</p>
    return <SessionList rows={rows} group={group} active={id} select={navigate}/>
  }
  const side = (mobile: boolean) => <div className="sidebar">
    <div className="side-brand">
      <button className="brand" onClick={fresh}><img src="/folio.svg" alt="" width="34" height="34" />Folio</button>
      {!mobile && toggle}
    </div>
    <Button className="new-topic" onClick={fresh} disabled={submit.isPending}><Plus size={18}/> New research</Button>
    <button className="search-trigger" onClick={()=>open('search')}><Search size={17}/> Search history <kbd>Ctrl K</kbd></button>
    <nav aria-label="Research history" className="history">{list(true)}</nav>
    <div className="side-bottom">
      <button onClick={()=>open('reports')}><Library size={18}/>My reports</button>
      <button onClick={()=>open('settings')}><Settings2 size={18}/>Settings</button>
    </div>
  </div>
  return <div className={'shell '+(collapsed?'collapsed':'')}>
    {!collapsed && <aside className="desktop-side">{side(false)}</aside>}
    <main ref={main}>
      <header className="top">
        <Button className="mobile-toggle" size="icon" variant="ghost" aria-label="Open sidebar" onClick={()=>open('menu')}><Menu size={21}/></Button>
        {collapsed && <div className="desktop-side">{toggle}</div>}
        <span className="mobile-brand"><img width="25" alt="" src="/folio.svg"/>Folio</span>
        <div className="breadcrumb"><button onClick={()=>navigate('')}>Workspace</button><span>/</span>{id?'Research':'New research'}</div>
        <div className="ml-auto flex items-center gap-1">
          {id && <Button className="quick-new" variant="ghost" size="sm" onClick={fresh}><Plus size={16}/> New research</Button>}
          <Button variant="ghost" className={iconClass} size="icon" aria-label={dark?'Use light theme':'Use dark theme'} onClick={()=>setDark(!dark)}>{dark?<Sun size={19}/>:<Moon size={19}/>}</Button>
          <Button variant="ghost" className={iconClass} size="icon" aria-label="Help" onClick={()=>open('help')}><CircleHelp size={19}/></Button>
        </div>
      </header>
      {id ? <Suspense fallback={<div className="load-screen">Opening research…</div>}><Workspace key={id} id={id} fresh={fresh}/></Suspense> :
        <Home {...{draft,setDraft,depth,setDepth}} busy={submit.isPending}
          ready={!!ready.data && !ready.data.missing_keys.length && !ready.isError}
          unavailable={ready.isError?'Cannot connect to the research service.':ready.data?.missing_keys.length?'Research providers need to be configured on the host.':''}
          refresh={()=>ready.refetch()} error={submit.error?.message}
          submit={()=>submit.mutate({topic:draft.trim(),depth})}/>}
    </main>
    <Dialog open={!!modal} onOpenChange={o=>{if (!o) open(null)}}>
      {modal==='menu' ? <DialogContent drawer className="mobile-side"><DialogTitle className="sr-only">Navigation</DialogTitle>{side(true)}</DialogContent> :
      modal && <DialogContent key={modal}>
        <DialogTitle className="dialog-title">{{settings:'Settings',help:'Using Folio',search:'Search history',reports:'My reports'}[modal]}</DialogTitle>
        {modal==='settings' ? <>
          <p className="small-heading">Default research depth</p>
          <div className="flex gap-1 rounded-xl bg-muted p-1">{depths.map(d => <Button key={d} variant="ghost" size="sm" className={'flex-1 capitalize '+(d===defaultDepth?'bg-card shadow-sm':'')}
            aria-pressed={d===defaultDepth} onClick={()=>{setDefaultDepth(d);setDepth(d)}}>{d===defaultDepth&&<Check size={14}/>}{d}</Button>)}</div>
          <p className="small-heading">Provider access</p>
          <ProviderCheck provider="gemini"/><ProviderCheck provider="tavily"/>
          <p className="note">Keys stay on the API host. Each check contacts the provider without submitting a research question.</p>
        </> : modal==='help' ? <div className="help">
          <p><Search/>Enter a question, choose a depth and press Enter. Shift + Enter adds a line.</p>
          <p><Clock3/>You can leave a running session and return through history. People sharing this host can see the same reports.</p>
          <p><FileText/>Select a numbered citation to inspect the source. Check original publications before relying on a claim.</p>
          <p><History/>Press Ctrl or ⌘ + K to find any recent session, including earlier attempts.</p>
        </div> : <>
          <input className="filter" aria-label="Search sessions" placeholder="Search by topic…" value={term} onChange={e=>setTerm(e.target.value)}/>
          <div className="max-h-[55dvh] overflow-y-auto">{list(false)}</div>
        </>}
      </DialogContent>}
    </Dialog>
  </div>
}
