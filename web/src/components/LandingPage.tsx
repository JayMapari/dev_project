import { useEffect, useRef, useState, type CSSProperties, type MouseEvent } from 'react'
import {
  ArrowRight, ArrowUpRight, BookOpen, Check, ChevronRight, FileCheck2, FileText,
  Layers, Menu, Search, ShieldCheck, Users, X,
} from 'lucide-react'
import LandingFooter from './LandingFooter'
import './landing.css'

const navigation = [
  { label:'Home', href:'#top' },
  { label:'Features', href:'#features' },
  { label:'How It Works', href:'#how-it-works' },
  { label:'About', href:'#about' },
]

const steps = [
  { title:'Research question', detail:'Start with the question you want to understand.', icon:Search },
  { title:'Planning', detail:'A planner breaks the topic into focused research tasks.', icon:Layers },
  { title:'Research', detail:'Research agents gather source material for those tasks.', icon:BookOpen },
  { title:'Evidence synthesis', detail:'Analysis and claim checks connect findings back to sources.', icon:ShieldCheck },
  { title:'Document generation', detail:'Choose a format and prepare a structured, typeset document.', icon:FileText },
  { title:'Final report', detail:'Review the result, its sources, and available PDF validation notes.', icon:FileCheck2 },
]

const capabilities = [
  { title:'Multi-agent research', detail:'Use a dedicated research flow when a question needs source gathering and structured analysis.', icon:Users },
  { title:'Structured planning', detail:'Break a broad question into smaller tasks before research begins.', icon:Layers },
  { title:'Evidence and citations', detail:'Keep source references close to findings and claim checks.', icon:ShieldCheck },
  { title:'Research paper generation', detail:'Create a college-style paper draft from a saved research result.', icon:FileText },
  { title:'LaTeX document formatting', detail:'Render through bundled research paper, IEEE, report, and literature review templates.', icon:BookOpen },
  { title:'PDF preview and checks', detail:'Review the compiled PDF with deterministic layout and content warnings.', icon:Check },
]

const templates = [
  { name:'General Research Paper', tag:'Single-column paper', style:'general' },
  { name:'IEEE Conference Paper', tag:'Two-column conference layout', style:'ieee' },
  { name:'Technical Report', tag:'Numbered report sections', style:'technical' },
  { name:'Literature Review', tag:'Thematic review layout', style:'review' },
]

function useLandingMotion() {
  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reduced || !('IntersectionObserver' in window)) return
    const root = document.documentElement
    root.classList.add('landing-motion-ready')
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible')
          observer.unobserve(entry.target)
        }
      })
    }, { threshold:.14, rootMargin:'0px 0px -5% 0px' })
    document.querySelectorAll('.landing-reveal:not(.is-visible)').forEach(node => observer.observe(node))
    return () => {
      observer.disconnect()
      root.classList.remove('landing-motion-ready')
    }
  }, [])
}

function Workflow() {
  const section = useRef<HTMLElement>(null)
  const [visible,setVisible] = useState(false)
  const [paused,setPaused] = useState(false)
  const [active,setActive] = useState(0)
  const reduced = useRef(false)

  useEffect(() => {
    reduced.current = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const target = section.current
    if (!target || reduced.current || !('IntersectionObserver' in window)) return
    const observer = new IntersectionObserver(entries => {
      setVisible(entries.some(entry=>entry.isIntersecting))
    }, { threshold:.2 })
    observer.observe(target)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!visible || paused || reduced.current) return
    const timer = window.setTimeout(() => setActive(value=>(value+1)%steps.length), 1750)
    return () => window.clearTimeout(timer)
  }, [visible,paused,active])

  return <section ref={section} className="landing-workflow" id="how-it-works" aria-labelledby="workflow-title">
    <div className="workflow-stars" aria-hidden="true" />
    <div className="landing-section-inner">
      <div className="workflow-heading landing-reveal">
        <p className="landing-eyebrow"><span/>A connected process</p>
        <h2 id="workflow-title">One question.<br/><em>A clearer path forward.</em></h2>
        <p>Each stage builds on the work before it, carrying the original question and source context through to the document.</p>
      </div>
      <div className="workflow-visual landing-reveal" onMouseEnter={()=>setPaused(true)} onMouseLeave={()=>setPaused(false)}
        onFocusCapture={()=>setPaused(true)} onBlurCapture={event=>{
          if (!event.currentTarget.contains(event.relatedTarget as Node|null)) setPaused(false)
        }}>
        <div className="workflow-progress" style={{'--workflow-progress':`${active/(steps.length-1)*100}%`} as CSSProperties} aria-hidden="true"/>
        <div className="workflow-steps" role="group" aria-label="Research workflow stages">
          {steps.map(({title,detail,icon:Icon},index)=><button type="button" key={title}
            className={`workflow-step ${active===index?'active':''} ${active>index?'complete':''}`}
            aria-pressed={active===index} onClick={()=>setActive(index)}>
            <span className="workflow-node">{active>index?<Check size={15}/>:<Icon size={16}/>}</span>
            <span className="workflow-step-title">{title}</span>
            <span className="workflow-step-detail">{detail}</span>
          </button>)}
        </div>
        <div className="workflow-selected" aria-live="polite">
          <span className="workflow-selected-label">{String(active+1).padStart(2,'0')} / {String(steps.length).padStart(2,'0')}</span>
          <p>{steps[active].detail}</p>
          <span className="workflow-selected-arrow"><ArrowRight size={16}/></span>
        </div>
      </div>
      <p className="workflow-note">Research output is source-based. Check original sources and review the final document before relying on it.</p>
    </div>
  </section>
}

function DocumentPreview({style}:{style:string}) {
  return <div className={`template-paper template-paper-${style}`} aria-hidden="true">
    <div className="template-paper-kicker"><span/>FOLIO · DOCUMENT PREVIEW</div>
    <div className="template-paper-title"/>
    <div className="template-paper-subtitle"/>
    <div className="template-paper-rule"/>
    <div className="template-paper-columns">
      <div><i/><i/><i/><i/><i/><i/></div>
      {style==='ieee'&&<div><i/><i/><i/><i/><i/><i/></div>}
    </div>
    <div className="template-paper-foot"/>
  </div>
}

export default function LandingPage({onStartResearch}:{onStartResearch:()=>void}) {
  const [menuOpen,setMenuOpen] = useState(false)
  useLandingMotion()
  function scrollToSection(event:MouseEvent<HTMLAnchorElement>,id:string) {
    event.preventDefault()
    setMenuOpen(false)
    document.getElementById(id)?.scrollIntoView({
      behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',
      block:'start',
    })
    history.replaceState(null,'',`#${id}`)
  }
  return <main className="landing-page" id="top">
    <a className="landing-skip" href="#landing-content">Skip to content</a>
    <header className="landing-nav">
      <a className="landing-brand" href="#top" aria-label="Folio home"><img src="/folio.svg" width="33" height="33" alt=""/>Folio</a>
      <button type="button" className="landing-menu-toggle" aria-label={menuOpen?'Close navigation':'Open navigation'}
        aria-expanded={menuOpen} aria-controls="landing-navigation" onClick={()=>setMenuOpen(value=>!value)}>
        {menuOpen?<X size={20}/>:<Menu size={20}/>}<span>{menuOpen?'Close':'Menu'}</span>
      </button>
      <nav id="landing-navigation" className={`landing-links ${menuOpen?'menu-open':''}`} aria-label="Main navigation">
        {navigation.map(link=><a key={link.label} href={link.href} onClick={()=>setMenuOpen(false)}>{link.label}</a>)}
        <div className="landing-nav-actions">
          <a className="landing-sign-in" href="#/login" onClick={()=>setMenuOpen(false)}>Sign in</a>
          <a className="landing-button landing-button-dark landing-nav-cta" href="#/register?intent=research" onClick={event=>{event.preventDefault();setMenuOpen(false);onStartResearch()}}>Get Started <ArrowUpRight size={15}/></a>
        </div>
      </nav>
    </header>

    <div id="landing-content">
      <section className="landing-hero" aria-labelledby="hero-title">
        <div className="hero-grain" aria-hidden="true"/>
        <div className="hero-orb hero-orb-one" aria-hidden="true"/>
        <div className="hero-orb hero-orb-two" aria-hidden="true"/>
        <div className="hero-copy">
          <p className="landing-eyebrow hero-eyebrow"><span/>Research, orchestrated with care</p>
          <h1 id="hero-title"><span className="hero-line"><span>From Curiosity</span></span><span className="hero-line hero-line-italic"><em>to Discovery.</em></span></h1>
          <p className="hero-description">An intelligent multi-agent research platform that transforms complex questions into structured insights, evidence-backed findings, and professionally formatted documents.</p>
          <div className="hero-actions">
            <a className="landing-button landing-button-primary" href="#/register?intent=research" onClick={event=>{event.preventDefault();onStartResearch()}}>Get Started <ArrowRight size={17}/></a>
            <a className="landing-text-link" href="#how-it-works" onClick={event=>scrollToSection(event,'how-it-works')}>See how it works <ChevronRight size={16}/></a>
          </div>
          <p className="hero-footnote"><Check size={14}/> Sources stay in view from first question to final draft.</p>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="hero-art-halo"/>
          <div className="hero-orbit hero-orbit-a"/><div className="hero-orbit hero-orbit-b"/>
          <span className="hero-orbit-dot dot-a"/><span className="hero-orbit-dot dot-b"/><span className="hero-orbit-dot dot-c"/>
        </div>
        <a className="hero-scroll" href="#features"><span/>Scroll to explore</a>
      </section>

      <section className="landing-capabilities" id="features" aria-labelledby="capabilities-title">
        <div className="landing-section-inner">
          <div className="section-intro landing-reveal">
            <p className="landing-eyebrow"><span/>Built for the whole research journey</p>
            <h2 id="capabilities-title">A thoughtful workspace<br/><em>for questions that matter.</em></h2>
            <p>Move from an open question to organized, source-aware work without losing the thread.</p>
          </div>
          <div className="capability-grid">
            {capabilities.map(({title,detail,icon:Icon},index)=><article className="capability-card landing-reveal" key={title} style={{'--reveal-delay':`${index*65}ms`} as CSSProperties}>
              <span className="capability-icon"><Icon size={19}/></span>
              <h3>{title}</h3>
              <p>{detail}</p>
              <span className="capability-index">0{index+1}</span>
            </article>)}
          </div>
        </div>
      </section>

      <Workflow/>

      <section className="landing-documents" id="documents" aria-labelledby="documents-title">
        <div className="landing-section-inner">
          <div className="documents-intro landing-reveal">
            <div>
              <p className="landing-eyebrow"><span/>From evidence to a document</p>
              <h2 id="documents-title">Choose a format.<br/><em>Keep the substance.</em></h2>
            </div>
            <p>Generate a formatted PDF from a completed research result. Review its sources and validation notes before sharing or submitting.</p>
          </div>
          <div className="template-grid">
            {templates.map((template,index)=><article key={template.name} className="template-card landing-reveal" style={{'--reveal-delay':`${index*80}ms`} as CSSProperties}>
              <div className="template-card-top"><span>{template.tag}</span><ArrowUpRight size={15}/></div>
              <DocumentPreview style={template.style}/>
              <h3>{template.name}</h3>
            </article>)}
          </div>
          <p className="template-disclaimer">Templates provide structure and formatting. Review your sources, institutional requirements, and the final PDF; no venue compliance is implied.</p>
        </div>
      </section>

      <section className="landing-about" id="about" aria-labelledby="about-title">
        <div className="about-wash" aria-hidden="true"/>
        <div className="landing-section-inner about-layout">
          <div className="about-copy landing-reveal">
            <p className="landing-eyebrow"><span/>A shared vision</p>
            <h2 id="about-title">Research should feel<br/><em>more human.</em></h2>
            <p>Built with a shared vision to make AI-powered research more intelligent, accessible, structured, and reliable.</p>
            <a className="landing-text-link" href="#founders">Meet the founders <ArrowRight size={16}/></a>
          </div>
          <div className="founder-grid landing-reveal" id="founders">
            <article className="founder-card">
              <div className="founder-avatar founder-avatar-orange" aria-hidden="true">AK</div>
              <p className="founder-role">Founder</p><h3>Aditya Kharade</h3>
            </article>
            <article className="founder-card">
              <div className="founder-avatar founder-avatar-blue" aria-hidden="true">JM</div>
              <p className="founder-role">Co-Founder</p><h3>Jay Mapari</h3>
            </article>
            <div className="founder-note"><Users size={17}/><span>Built together, with curiosity at the center.</span></div>
          </div>
        </div>
      </section>

      <section className="landing-cta" aria-labelledby="cta-title">
        <div className="cta-orbit cta-orbit-one" aria-hidden="true"/><div className="cta-orbit cta-orbit-two" aria-hidden="true"/>
        <div className="landing-section-inner cta-content landing-reveal">
          <p className="landing-eyebrow"><span/>Make room for a better question</p>
          <h2 id="cta-title">Your next discovery<br/><em>starts with a question.</em></h2>
          <a className="landing-button landing-button-light" href="#/register?intent=research" onClick={event=>{event.preventDefault();onStartResearch()}}>Start Research <ArrowRight size={17}/></a>
          <a className="cta-sign-in" href="#/login">Already have an account? Sign in <ArrowUpRight size={13}/></a>
        </div>
      </section>
    </div>
    <LandingFooter/>
  </main>
}
