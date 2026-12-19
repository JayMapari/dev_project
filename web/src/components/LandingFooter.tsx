import { ArrowUpRight } from 'lucide-react'

function FlowerDoodle() {
  return <svg className="landing-footer-flowers" viewBox="0 0 520 190" fill="none" aria-hidden="true">
    <g stroke="#397557" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
      <path d="M15 188c19-28 23-51 18-83m-18 79c-4-31-7-46-17-57m31 40c14-25 18-42 17-63m16 67c8-29 8-55-3-83m-8 61c-16-17-26-25-41-29m48 9c14-15 22-28 24-47m-6 86c9-29 22-48 43-67m-23 49c-18-7-31-8-46-4m70 23c8-37 4-61-5-89m9 64c15-14 23-29 27-45m-22 27c-18-4-30-2-45 5m76 38c6-40 20-65 45-89m-30 63c-15-4-29-3-43 3m94 24c-4-32-1-56 12-77m-7 59c16-10 27-25 35-43"/>
      <path d="M18 140c-13-2-19-8-23-17 14 0 22 5 23 17Zm23 7c11-10 21-12 33-9-7 12-18 16-33 9Zm22-34c-10-9-12-18-9-29 12 7 16 17 9 29Zm64 41c-13-7-20-7-31-2 11 10 21 11 31 2Zm33-48c-10-8-13-17-11-27 13 5 18 15 11 27Zm61 64c-11-8-22-9-35-4 12 11 25 13 35 4Zm57-34c-13-4-22-2-32 7 15 7 26 5 32-7Zm46 39c-5-13-3-23 5-34 7 14 5 25-5 34Z" fill="#79a875" stroke="#397557"/>
    </g>
    <g stroke="#4d5962" strokeWidth="2.2">
      <g transform="translate(18 95)"><ellipse cy="-12" rx="6" ry="12" fill="#f3a5ae"/><ellipse cy="12" rx="6" ry="12" fill="#f3a5ae"/><ellipse cx="-12" rx="12" ry="6" fill="#f3a5ae"/><ellipse cx="12" rx="12" ry="6" fill="#f3a5ae"/><circle r="5" fill="#f2d165"/></g>
      <g transform="translate(58 78)"><ellipse cy="-13" rx="7" ry="13" fill="#a9c4e8"/><ellipse cy="13" rx="7" ry="13" fill="#a9c4e8"/><ellipse cx="-13" rx="13" ry="7" fill="#a9c4e8"/><ellipse cx="13" rx="13" ry="7" fill="#a9c4e8"/><circle r="5" fill="#f4db7b"/></g>
      <g transform="translate(102 113)"><ellipse cy="-10" rx="6" ry="10" fill="#f5c84d"/><ellipse cy="10" rx="6" ry="10" fill="#f5c84d"/><ellipse cx="-10" rx="10" ry="6" fill="#f5c84d"/><ellipse cx="10" rx="10" ry="6" fill="#f5c84d"/><circle r="4" fill="#e68457"/></g>
      <g transform="translate(163 74)"><ellipse cy="-13" rx="7" ry="13" fill="#789ed3"/><ellipse cy="13" rx="7" ry="13" fill="#789ed3"/><ellipse cx="-13" rx="13" ry="7" fill="#789ed3"/><ellipse cx="13" rx="13" ry="7" fill="#789ed3"/><circle r="5" fill="#f4db7b"/></g>
      <g transform="translate(241 95)"><ellipse cy="-14" rx="7" ry="14" fill="#f3a5ae"/><ellipse cy="14" rx="7" ry="14" fill="#f3a5ae"/><ellipse cx="-14" rx="14" ry="7" fill="#f3a5ae"/><ellipse cx="14" rx="14" ry="7" fill="#f3a5ae"/><circle r="5" fill="#f2d165"/></g>
      <g transform="translate(336 86)"><ellipse cy="-13" rx="7" ry="13" fill="#f5c84d"/><ellipse cy="13" rx="7" ry="13" fill="#f5c84d"/><ellipse cx="-13" rx="13" ry="7" fill="#f5c84d"/><ellipse cx="13" rx="13" ry="7" fill="#f5c84d"/><circle r="5" fill="#e68457"/></g>
    </g>
  </svg>
}

const products = [
  { label:'Features', href:'#features' },
  { label:'Research Workspace', href:'#/register?intent=research' },
  { label:'Document Generation', href:'#documents' },
  { label:'Research Templates', href:'#documents' },
]
const resources = [
  { label:'How It Works', href:'#how-it-works' },
  { label:'GitHub', href:'https://github.com/JayMapari/dev_project', external:true },
]
const company = [
  { label:'About Us', href:'#about' },
  { label:'Founding Team', href:'#founders' },
]

function FooterLinks({title,links}:{title:string;links:{label:string;href:string;external?:boolean}[]}) {
  return <div className="landing-footer-column">
    <h3>{title}</h3>
    <ul>{links.map(link=><li key={link.label}>
      <a href={link.href} {...(link.external?{target:'_blank',rel:'noreferrer'}:{})}>
        {link.label}{link.external&&<ArrowUpRight size={12} aria-hidden="true"/>}
      </a>
    </li>)}</ul>
  </div>
}

export default function LandingFooter() {
  return <footer className="landing-footer" aria-label="Folio footer">
    <FlowerDoodle/>
    <div className="landing-footer-main">
      <div className="landing-footer-brand">
        <a className="landing-brand" href="#top" aria-label="Folio home">
          <img src="/folio.svg" width="31" height="31" alt=""/>Folio
        </a>
        <p className="landing-footer-tagline">Intelligent Research.<br/>Collaborative AI.</p>
        <p className="landing-footer-description">A thoughtful space to turn research questions into structured, evidence-backed work.</p>
      </div>
      <FooterLinks title="Product" links={products}/>
      <FooterLinks title="Resources" links={resources}/>
      <FooterLinks title="Company" links={company}/>
    </div>
    <div className="landing-footer-attribution">
      <span><b>Founder</b> Aditya Kharade</span>
      <span><b>Co-Founder</b> Jay Mapari</span>
    </div>
    <div className="landing-footer-bottom">
      <span>© {new Date().getFullYear()} Folio. All rights reserved.</span>
      <span>Research, with its sources in view.</span>
    </div>
  </footer>
}
