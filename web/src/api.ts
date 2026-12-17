export type Depth = 'brief' | 'standard' | 'detailed'
export type Status = 'queued' | 'running' | 'completed' | 'failed'
export interface Session {
  research_id: string
  query: string
  depth: Depth
  status: Status
  stage: string
  created_at: string
  updated_at: string
}
export type Reference = { title?: string; url: string }
export interface Source extends Reference {
  content?: string
  author?: string
  published_date?: string
  source_type?: string
  credibility_score?: number
  credibility_components?: Record<string, number>
  metadata_completeness?: number
  credibility_explanation?: string
  evaluation_warnings?: string[]
  prioritized?: boolean
  evidence_group?: number
  duplicate_of?: string
  source_metadata?: Record<string, unknown>
  extraction?: { status: string; method?: string; reason?: string; metadata_recovered?: string[] }
}
export type Claim = {
  claim: string
  status: string
  explanation?: string
  source_urls?: string[]
  citation_valid?: boolean
  citation_issue?: string
}
export interface Research extends Omit<Session, 'created_at' | 'updated_at'> {
  agent_status: Record<string, string>
  retry_stage?: 'writer' | 'reviewer' | null
  research_plan?: { subtopics?: string[] }
  task_progress?: Record<string, {status: string; error?: string; source_count?: number; duration_ms?: number}>
  research_started_at?: string
  research_duration_ms?: number
  sources: Source[]
  extraction_stats?: Record<string, number | string>
  source_credibility?: Record<string, unknown>
  analysis?: { summary?: string; key_points?: string[]; patterns_and_trends?: string[]; contradictions?: string[]; limitations?: string[] }
  verified_claims: Claim[]
  errors: string[]
  events: { event: string; created_at: string }[]
}
export interface Report {
  executive_summary?: string
  sections?: {title?: string; content?: string}[]
  conclusion?: string
  limitations?: string | string[]
  references?: Reference[]
}
export type Accepted = {research_id: string; status: Status}
export const live = (s?: Status) => s === 'running' || s === 'queued'
const path = (id: string) => '/' + encodeURIComponent(id)

async function request<T>(route: string, signal?: AbortSignal, data?: object): Promise<T> {
  const timeout = AbortSignal.timeout(25000)
  const response = await fetch('/api/research' + route, {
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    ...(data && {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data)}),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' && response.status < 500 ? error.detail :
      'The research service is unavailable. Please try again.')
  }
  return response.json()
}

export const api = {
  history: (signal: AbortSignal) => request<Session[]>('/history?limit=100', signal),
  ready: (signal: AbortSignal) => request<{missing_keys: string[]}>('/readiness', signal),
  access: (provider: 'gemini'|'tavily') => request<{status: string}>('/' + provider + '-access'),
  research: (id: string, signal: AbortSignal) => request<Research>(path(id), signal),
  report: (id: string, signal: AbortSignal) => request<Report>(path(id) + '/report', signal),
  submit: (topic: string, depth: Depth) => request<Accepted>('', undefined, {topic, depth}),
  retry: (id: string) => request<Accepted>(path(id) + '/retry', undefined, {}),
}
