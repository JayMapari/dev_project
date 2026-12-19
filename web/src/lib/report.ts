import type { Report, Research, ResearchPaper, Source } from '@/api'

export function safeUrl(raw?: string) {
  try {
    const url = new URL(raw || '')
    if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) return url.href
  } catch { /* Unusable addresses remain plain text. */ }
  return ''
}

export const host = (url: string) => safeUrl(url) ? new URL(url).hostname.replace(/^www\./, '') : 'Source'
export const urlKey = (url: string) => safeUrl(url).replace(/\/$/, '')
export const clean = (text?: string) => (text || '').replace(/https?:\/\/[^\s)\]]+/gi, host)
export const sourceTitle = (source: Source) =>
  source.title && source.title !== 'Untitled source' ? clean(source.title) : host(source.url)

export function citations(data: Research, report?: Report) {
  const sources = new Map(data.sources.map(s => [urlKey(s.url), s]))
  const mapped = new Map<string, Source>()
  function add(ref: Source) {
    const key = urlKey(ref.url)
    if (!key || mapped.has(key)) return
    const source = sources.get(key)
    mapped.set(key, { ...ref, ...source, title: source?.title || ref.title })
  }
  report?.references?.forEach(add)
  const content = JSON.stringify([report, data.analysis?.key_points])
  for (const source of data.sources) {
    if (content.includes(source.url)) add(source)
  }
  return [...mapped.values()]
}

export function article(data: Research, report: Report) {
  const parts: { title: string; body: string }[] = []
  const add = (title: string, body?: string) => {
    if (body?.trim()) parts.push({title, body:body.trim()})
  }
  const list = (items?: string[]) => items?.map(text => '- ' + text).join('\n')
  add('Executive summary', report.executive_summary || data.analysis?.summary)
  if (!report.sections?.some(s => /^key findings$/i.test(s.title || ''))) {
    add('Key findings', list(data.analysis?.key_points))
  }
  report.sections?.forEach(section => add(section.title || 'Research findings', section.content))
  add('Conclusion', report.conclusion)
  const limits = report.limitations || data.analysis?.limitations
  if (!parts.some(p => /limitations/i.test(p.title))) {
    add('Limitations', Array.isArray(limits) ? list(limits) : limits)
  }
  return parts
}

export function documentText(data: Research, report: Report) {
  const refs = citations(data, report)
  const sections = article(data, report).map(s => '## ' + s.title + '\n\n' + s.body)
  if (refs.length) sections.push('## References\n\n' + refs.map((ref, index) =>
    `${index + 1}. [${sourceTitle(ref).replace(/[[\]]/g,'')}](<${safeUrl(ref.url)}>)`).join('\n'))
  return ['# ' + data.query, ...sections].join('\n\n')
}

export function paperDocumentText(data: Research, paper: ResearchPaper) {
  const details=paper.paper_details||{author_name:'',department:'',institution:'',academic_year:'',acknowledgment:''}
  const sections = [
    '# ' + paper.title,
    [details.author_name||'[Student name]',details.department||'[Department / program]',
      details.institution||'[College / university]',`Academic Year: ${details.academic_year||'[Academic year]'}`].join('\n'),
    '## Abstract\n\n' + paper.abstract,
    paper.keywords.length ? '**Index Terms—** ' + paper.keywords.join(', ') : '',
    ...paper.sections.map(s => '## ' + s.title + '\n\n' + s.content),
  ].filter(Boolean)
  if (details.acknowledgment) sections.push('## Acknowledgment\n\n' + details.acknowledgment)
  if (paper.references.length) sections.push('## References\n\n' + paper.references.map((ref,index) =>
    `${index + 1}. ${[ref.author,sourceTitle(ref),ref.publisher,ref.published_date].filter(Boolean).join('. ')}. ${safeUrl(ref.url)}`).join('\n'))
  sections.push('---\n\nCollege research paper draft based on cited secondary sources. Verify claims, references, and the college’s format and AI-use requirements before submission.')
  return sections.join('\n\n')
}
