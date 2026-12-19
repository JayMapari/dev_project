import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronDown, CircleHelp, Clock3, FileText, History, Library, Menu, MessageCircle, Moon, PanelLeft, Plus, Search, Settings2, Sun } from 'lucide-react'
import { api, live, type ChatSummary, type Depth, type OutputFormat, type PaperDetails, type Session } from './api'
import { clean } from './lib/report'
import { Button } from './components/ui/button'
import { Dialog, DialogContent, DialogTitle } from './components/ui/dialog'
import { LoginPage, RegisterPage } from './components/AuthPages'
import Home from './components/Home'
import ChatWorkspace from './components/ChatWorkspace'
import LandingPage from './components/LandingPage'
const Workspace = lazy(() => import('./components/Workspace'))

type Modal = 'settings' | 'help' | 'search' | 'reports' | 'menu' | null
type Screen = 'landing' | 'login' | 'register' | 'app'
type InitialChat = {conversationId:string; message:string; files:File[]}
function currentScreen(): Screen {
  const hash = location.hash.replace(/^#/, '') || '/'
  if (hash === '/login' || hash.startsWith('/login?')) return 'login'
  if (hash === '/register' || hash.startsWith('/register?')) return 'register'
  if (hash === '/' || !hash.startsWith('/')) return 'landing'
  return 'app'
}
const currentId = () => /^#\/research\/([a-f0-9-]+)$/i.exec(location.hash)?.[1] || ''
const currentChatId = () => /^#\/chat\/([a-f0-9-]+)$/i.exec(location.hash)?.[1] || ''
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

function ConversationList({rows,active,select}:{rows:ChatSummary[];active:string;select:(id:string)=>void}) {
  if (!rows.length) return <p className="note">Your chats will appear here.</p>
  return <div className="conversation-list">{rows.map(row=><button key={row.conversation_id}
    className={'conversation-link '+(active===row.conversation_id?'selected':'')}
    onClick={()=>select(row.conversation_id)} title={row.title}>
    <MessageCircle size={14}/><span>{row.title}</span>
  </button>)}</div>
}

function ProviderCheck({provider}: {provider: 'gemini' | 'tavily'}) {
  const check = useMutation({mutationFn: () => api.access(provider)})
  const label = check.data?.status === 'accepted'
    ? (provider === 'gemini' ? 'Key accepted' : 'Access accepted')
    : check.data?.status === 'rejected' ? 'Rejected'
    : check.data?.status || (check.isError ? 'Unavailable' : '')
  return <div className="flex items-center justify-between gap-3 py-2">
    <span className="capitalize">{provider}</span>
    <span className="text-sm text-muted-foreground" role="status">{label}</span>
    <Button size="sm" variant="outline" onClick={()=>check.mutate()} disabled={check.isPending}>{check.isPending ? 'Checking…' : 'Check access'}</Button>
  </div>
}

export default function App() {
  const [id,setId] = useState(currentId)
  const [chatId,setChatId] = useState(currentChatId)
  const [initialChat,setInitialChat] = useState<InitialChat|null>(null)
  const [agent,setAgent] = useState<'chat'|'research'|'paper'>('chat')
  const [screen,setScreen] = useState<Screen>(currentScreen)
  const [dark,setDark] = useState(() => localStorage.getItem('folio.theme') === 'dark')
  const [collapsed,setCollapsed] = useState(() => localStorage.getItem('folio.collapsed') === 'true')
  const [modal,setModal] = useState<Modal>(null)
  const [notice,setNotice] = useState('')
  const [term,setTerm] = useState('')
  const [draft,setDraft] = useState('')
  const [defaultDepth, setDefaultDepth] = useState<Depth>(() => depths.find(d=>d===localStorage.getItem('folio.depth')) || 'detailed')
  const [depth,setDepth] = useState<Depth>(defaultDepth)
  const main = useRef<HTMLElement>(null)
  const client = useQueryClient()
  const account = useQuery({
    queryKey: ['me'],
    queryFn: ({ signal }) => api.me(signal),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const history = useQuery({
    queryKey:['history'], queryFn:({signal}) => api.history(signal), refetchInterval: 15000,
    enabled: account.isSuccess,
  })
  const ready = useQuery({
    queryKey:['ready'], queryFn:({signal})=>api.ready(signal), refetchInterval:60000,
    enabled: account.isSuccess,
  })
  const chatReady = useQuery({
    queryKey:['chat-ready'], queryFn:({signal})=>api.chatReady(signal), refetchInterval:60000,
    enabled: account.isSuccess,
  })
  const conversations = useQuery({
    queryKey:['conversations'], queryFn:({signal})=>api.conversations(signal), refetchInterval:30000,
    enabled: account.isSuccess,
  })
  const sessions = history.data || []
  function go(hash: string) {
    setModal(null)
    location.hash = hash
    setScreen(currentScreen())
    setId(currentId())
    setChatId(currentChatId())
    main.current?.scrollTo(0,0)
  }
  function navigate(next: string) {
    go(next ? '/research/' + next : '/')
  }
  function navigateChat(next: string) {
    go(next ? '/chat/' + next : '/')
  }
  function chooseAgent(next:'chat'|'research'|'paper') {
    if (next!=='chat') setDraft(value=>value.slice(0,500))
    setAgent(next)
  }
  useEffect(() => {
    if (account.data && screen !== 'app') {
      location.hash = '/'
      setScreen('app')
      setId('')
    }
  }, [account.data, screen])
  async function signedIn() {
    const intent = new URLSearchParams(location.hash.split('?')[1] || '').get('intent')
    if (intent === 'research') setAgent('research')
    const returnTo = currentId()
    await client.invalidateQueries({ queryKey: ['me'] })
    await client.invalidateQueries({ queryKey: ['history'] })
    navigate(returnTo)
  }
  const signOut = useMutation({
    mutationFn: api.logout,
    onSuccess: () => {
      client.clear()
      go('/login')
    },
  })
  const startChat = useMutation({
    mutationFn:async ({message,files}:{message:string;files:File[]})=>{
      if(files.length){
        const conversation=await api.createEmptyConversation()
        return {conversation,initial:{conversationId:conversation.conversation_id,message,files}}
      }
      return {conversation:await api.startConversation(message),initial:null}
    },
    onSuccess: ({conversation,initial})=>{
      client.setQueryData(['conversation',conversation.conversation_id],conversation)
      client.invalidateQueries({queryKey:['conversations']})
      setDraft('')
      setAgent('chat')
      setInitialChat(initial)
      navigateChat(conversation.conversation_id)
    },
  })
  const submit = useMutation({
    mutationFn: async ({topic,depth,files,outputFormat,paperDetails}: {topic:string; depth:Depth; files:File[]; outputFormat:OutputFormat; paperDetails?:PaperDetails}) => {
      const selectedFiles = outputFormat === 'report' ? files : []
      const uploaded = selectedFiles.length ? await api.uploadResources(selectedFiles) : {resources:[], count:0}
      try {
        const accepted = await api.submit(topic,depth,outputFormat,paperDetails)
        const associations = await Promise.allSettled(
          uploaded.resources.map(resource => api.associateResource(resource.resource_id, accepted.research_id)),
        )
        return {accepted, associationFailed:associations.some(result=>result.status==='rejected')}
      } catch (error) {
        await Promise.allSettled(uploaded.resources.map(resource=>api.deleteResource(resource.resource_id)))
        throw error
      }
    },
    onSuccess: ({ accepted, associationFailed }) => {
      setDraft('')
      client.invalidateQueries({queryKey:['history']})
      setNotice(associationFailed ? 'Research started, but one or more files could not be linked. The uploads are still saved to your account.' : '')
      navigate(accepted.research_id)
    }
  })
  function fresh() {
    if (submit.isPending || startChat.isPending) return
    setNotice('')
    setAgent('chat')
    setDepth(defaultDepth)
    setDraft('')
    submit.reset()
    startChat.reset()
    navigate('')
    requestAnimationFrame(()=>document.getElementById('topic')?.focus())
  }
  function newResearch() {
    if (submit.isPending || startChat.isPending) return
    setNotice('')
    setAgent('research')
    setDepth(defaultDepth)
    setDraft('')
    submit.reset()
    startChat.reset()
    navigate('')
    requestAnimationFrame(()=>document.getElementById('topic')?.focus())
  }
  function newPaper() {
    if (submit.isPending || startChat.isPending) return
    setNotice('')
    setAgent('paper')
    setDepth(defaultDepth)
    setDraft('')
    submit.reset()
    startChat.reset()
    navigate('')
    requestAnimationFrame(()=>document.getElementById('topic')?.focus())
  }
  function open(next: Modal) {
    setTerm('')
    setModal(next)
  }
  useEffect(()=>{
    const changed = () => { setScreen(currentScreen()); setId(currentId()); setChatId(currentChatId()); setModal(null); main.current?.scrollTo(0,0) }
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

  if (screen === 'login') return <LoginPage dark={dark} setDark={setDark} onSuccess={signedIn}/>
  if (screen === 'register') return <RegisterPage dark={dark} setDark={setDark} onSuccess={signedIn}/>
  if (screen === 'landing' && !account.data) return <LandingPage onStartResearch={()=>go('/register?intent=research')}/>
  if (account.isPending) return <div className="auth-loading" role="status">Opening your workspace…</div>
  if (account.isError) return <LoginPage dark={dark} setDark={setDark} onSuccess={signedIn}/>
  const user = account.data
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
    <Button className="new-topic" onClick={fresh} disabled={startChat.isPending}><Plus size={18}/> New chat</Button>
    <Button className="new-research" variant="outline" onClick={newResearch} disabled={submit.isPending||startChat.isPending}><FileText size={16}/> New research</Button>
    <Button className="new-research" variant="outline" onClick={newPaper} disabled={submit.isPending||startChat.isPending}><FileText size={16}/> New research paper</Button>
    <button className="search-trigger" onClick={()=>open('search')}><Search size={17}/> Search history <kbd>Ctrl K</kbd></button>
    <nav aria-label="Conversations and research history" className="history">
      <h3 className="day">Recent chats</h3>
      {conversations.isLoading?<p className="note">Loading chats…</p>:conversations.isError?<button className="note" onClick={()=>conversations.refetch()}>Reload chats</button>:
        <ConversationList rows={conversations.data||[]} active={chatId} select={navigateChat}/>}
      <h3 className="day">Research</h3>{list(true)}
    </nav>
    <div className="side-bottom">
      <button onClick={()=>open('reports')}><Library size={18}/>My reports</button>
      <button onClick={()=>open('settings')}><Settings2 size={18}/>Settings</button>
    </div>
  </div>
  return <div className={'shell '+(collapsed?'collapsed':'')}>
    {notice && <div className="app-notice" role="status"><span>{notice}</span>
      <button aria-label="Dismiss notice" onClick={()=>setNotice('')}><span aria-hidden="true">×</span></button>
    </div>}
    {!collapsed && <aside className="desktop-side">{side(false)}</aside>}
    <main ref={main}>
      <header className="top">
        <Button className="mobile-toggle" size="icon" variant="ghost" aria-label="Open sidebar" onClick={()=>open('menu')}><Menu size={21}/></Button>
        {collapsed && <div className="desktop-side">{toggle}</div>}
        <span className="mobile-brand"><img width="25" alt="" src="/folio.svg"/>Folio</span>
        <div className="breadcrumb"><button onClick={fresh}>Workspace</button><span>/</span>{id?'Research':chatId?'Chat':agent==='research'?'New research':'New chat'}</div>
        <div className="ml-auto flex items-center gap-1">
          {id && <Button className="quick-new" variant="ghost" size="sm" onClick={newResearch}><Plus size={16}/> New research</Button>}
          {chatId && <Button className="quick-new" variant="ghost" size="sm" onClick={fresh}><Plus size={16}/> New chat</Button>}
          {user ? <div className="account-chip">
            <span className="note !m-0 hidden sm:inline">{user.full_name.split(' ')[0]}</span>
            {signOut.isError && <span className="field-error" role="alert">Could not sign out. Try again.</span>}
            <Button variant="ghost" size="sm" disabled={signOut.isPending} onClick={()=>signOut.mutate()}>
              {signOut.isPending ? 'Signing out…' : 'Sign out'}
            </Button>
          </div> : <>
            <Button className="quick-new" variant="ghost" size="sm" onClick={()=>go('/login')}>Sign in</Button>
            <Button className="quick-new" variant="accent" size="sm" onClick={()=>go('/register')}>Create account</Button>
          </>}
          <Button variant="ghost" className={iconClass} size="icon" aria-label={dark?'Use light theme':'Use dark theme'} onClick={()=>setDark(!dark)}>{dark?<Sun size={19}/>:<Moon size={19}/>}</Button>
          <Button variant="ghost" className={iconClass} size="icon" aria-label="Help" onClick={()=>open('help')}><CircleHelp size={19}/></Button>
        </div>
      </header>
      {id ? <Suspense fallback={<div className="load-screen">Opening research…</div>}><Workspace key={id} id={id} fresh={newResearch}/></Suspense> :
       chatId ? <ChatWorkspace key={chatId} id={chatId} documentsAvailable={!!chatReady.data?.documents_available}
          ocrTimeoutSeconds={chatReady.data?.ocr_timeout_seconds||120}
          initialMessage={initialChat?.conversationId===chatId?initialChat.message:undefined}
          initialFiles={initialChat?.conversationId===chatId?initialChat.files:undefined}
          onInitialStarted={()=>setInitialChat(null)}/> :
        <Home {...{draft,setDraft,depth,setDepth,agent}} setAgent={chooseAgent} busy={submit.isPending||startChat.isPending}
          chatReady={!!chatReady.data?.available && !chatReady.isError}
          documentsAvailable={!!chatReady.data?.documents_available}
          researchReady={!!ready.data && !ready.data.missing_keys.length && !ready.isError}
          unavailable={agent==='chat' ? (chatReady.isError?'Cannot connect to the chat service.':chatReady.data&&!chatReady.data.available?'Chat needs Gemini configured on the API host.':'') :
            (ready.isError?'Cannot connect to the research service.':ready.data?.missing_keys.length?'Research providers need to be configured on the host.':'')}
          refresh={()=>agent==='chat'?chatReady.refetch():ready.refetch()}
          error={agent==='chat'?startChat.error?.message:submit.error?.message}
          startChat={(files)=>startChat.mutate({message:draft.trim(),files})}
          submit={(files,paperDetails)=>submit.mutate({topic:draft.trim(),depth,files,outputFormat:agent==='paper'?'ieee_paper':'report',paperDetails})}/>}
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
          <p className="note">Keys stay on the API host. Gemini checks key and model metadata only; it does not test generation or quota. A valid key can still receive HTTP 503 when Google cannot serve a request. Tavily checks provider access without submitting a research query.</p>
        </> : modal==='help' ? <div className="help">
          <p><MessageCircle/>Use Chat for everyday questions. Choose Research Agent when you need a sourced report and research depth.</p>
          <p><Clock3/>You can return to saved chats and research reports through the sidebar history.</p>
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
