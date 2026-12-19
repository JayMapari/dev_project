export type Depth = 'brief' | 'standard' | 'detailed'
export type OutputFormat = 'report' | 'ieee_paper'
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
export type Reference = { title?: string; url: string; author?: string; publisher?: string; published_date?: string }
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
  output_format?: OutputFormat
  agent_status: Record<string, string>
  retry_stage?: 'analysis' | 'claim_extraction' | 'fact_check' | 'writer' | 'paper_writer' | 'reviewer' | null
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
export interface ResearchPaper extends Report {
  document_type: 'ieee_style_research_paper_draft'
  format_style?: 'ieee_two_column'
  paper_details?: PaperDetails
  title: string
  abstract: string
  keywords: string[]
  sections: {title:string; content:string}[]
  references: Reference[]
}
export type DocumentTemplateId = 'general-research-paper' | 'ieee-conference' | 'technical-report' | 'literature-review'
export interface DocumentValidationIssue {
  page_number:number|null
  issue_type:string
  severity:'error'|'warning'|'info'
  description:string
  suggested_correction:string
}
export interface DocumentValidation {
  status:'passed'|'warning'|'failed'
  total_pages:number
  total_issues:number
  truncated:boolean
  issues:DocumentValidationIssue[]
}
export type Accepted = {research_id: string; status: Status}
export interface PaperDetails {
  author_name: string
  department: string
  institution: string
  academic_year: string
  acknowledgment: string
}
export const live = (s?: Status) => s === 'running' || s === 'queued'
const path = (id: string) => '/' + encodeURIComponent(id)

export interface Account {
  user_id: string
  full_name: string
  email: string
}

export interface Resource {
  resource_id: string
  research_id: string | null
  original_filename: string
  mime_type: string
  file_size: number
  content_hash: string
  uploaded_at: string
  processing_status: 'uploaded' | 'processing' | 'processed' | 'partially_processed' | 'failed'
  processing_error: string | null
}
export interface ResourceStatus {
  resource_id: string
  processing_status: Resource['processing_status']
  processing_error: string | null
}
export type ChatResource = Pick<Resource, 'resource_id' | 'original_filename' | 'mime_type' | 'file_size' | 'uploaded_at' | 'processing_status' | 'processing_error'>
export interface ChatReadiness {
  available:boolean
  documents_available:boolean
  ocr_timeout_seconds:number
}

export interface ChatMessage {
  message_id: string
  conversation_id: string
  role: 'user' | 'assistant'
  content: string
  created_at: string
}
export interface ChatConversation {
  conversation_id: string
  title: string
  created_at: string
  updated_at: string
  messages: ChatMessage[]
}
export type ChatSummary = Omit<ChatConversation, 'messages'>

async function readError(response: Response, fallback: string, safeServerStatuses: number[] = []) {
  const error = await response.json().catch(() => null)
  return typeof error?.detail === 'string' && (response.status < 500 || safeServerStatuses.includes(response.status))
    ? error.detail : fallback
}

async function request<T>(route: string, signal?: AbortSignal, data?: object): Promise<T> {
  const timeout = AbortSignal.timeout(25000)
  const response = await fetch('/api/research' + route, {
    credentials: 'include',
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    ...(data && {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data)}),
  })
  if (!response.ok) throw new Error(await readError(response, 'The research service is unavailable. Please try again.'))
  return response.json()
}

async function authRequest<T>(route: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  const response = await fetch('/api/auth' + route, {
    credentials: 'include',
    ...init,
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  })
  if (!response.ok) throw new Error(await readError(response, 'The account service is unavailable. Please try again.'))
  return response.json()
}

async function resourceRequest<T>(route: string, init: RequestInit, timeoutMs = 15000): Promise<T> {
  const response = await fetch('/api/resources' + route, {
    credentials: 'include',
    ...init,
    signal: AbortSignal.timeout(timeoutMs),
  })
  if (!response.ok) throw new Error(await readError(response, 'The resource service is unavailable. Please try again.'))
  if (response.status === 204) return undefined as T
  return response.json()
}

async function chatRequest<T>(route: string, init: RequestInit = {}, timeoutMs = 100000): Promise<T> {
  const timeout = AbortSignal.timeout(timeoutMs)
  const response = await fetch('/api/chat' + route, {
    credentials: 'include', ...init,
    signal: init.signal ? AbortSignal.any([init.signal, timeout]) : timeout,
  })
  if (!response.ok) throw new Error(await readError(
    response, 'The assistant is unavailable. Please try again.', [503, 504],
  ))
  if (response.status === 204) return undefined as T
  return response.json()
}

const jsonBody = (data: object) => ({
  method: 'POST' as const,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(data),
})

export const api = {
  history: (signal: AbortSignal) => request<Session[]>('/history?limit=100', signal),
  ready: (signal: AbortSignal) => request<{missing_keys: string[]}>('/readiness', signal),
  access: (provider: 'gemini'|'tavily') => request<{status: string}>('/' + provider + '-access'),
  research: (id: string, signal: AbortSignal) => request<Research>(path(id), signal),
  report: (id: string, signal: AbortSignal) => request<Report>(path(id) + '/report', signal),
  paper: (id: string, signal: AbortSignal) => request<ResearchPaper>(path(id) + '/paper', signal),
  paperPdf: async (id: string): Promise<Blob> => {
    const response = await fetch('/api/research' + path(id) + '/paper.pdf', {
      credentials: 'include', signal: AbortSignal.timeout(60000),
    })
    if (!response.ok) throw new Error(await readError(response, 'The paper PDF could not be generated.'))
    return response.blob()
  },
  documentPdf: async (id: string, templateId: DocumentTemplateId): Promise<{blob:Blob;validation:DocumentValidation|null}> => {
    const response = await fetch('/api/research' + path(id) + '/document/pdf', {
      method:'POST', credentials:'include', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({template_id:templateId}), signal:AbortSignal.timeout(240000),
    })
    if (!response.ok) throw new Error(await readError(response, 'The document PDF could not be generated.', [503,504]))
    let validation:DocumentValidation|null = null
    const encoded=response.headers.get('X-Document-Validation')
    if (encoded) {
      try {
        const binary=atob(encoded.replace(/-/g,'+').replace(/_/g,'/'))
        const bytes=Uint8Array.from(binary,char=>char.charCodeAt(0))
        validation=JSON.parse(new TextDecoder().decode(bytes)) as DocumentValidation
      } catch { validation=null }
    }
    return {blob:await response.blob(),validation}
  },
  regeneratePaper: (id: string) => request<Accepted>(path(id) + '/paper/regenerate', undefined, {}),
  submit: (topic: string, depth: Depth, outputFormat: OutputFormat = 'report', paperDetails?: PaperDetails) =>
    request<Accepted>('', undefined, {topic, depth, output_format:outputFormat, paper_details:paperDetails}),
  retry: (id: string) => request<Accepted>(path(id) + '/retry', undefined, {}),
  me: (signal?: AbortSignal) => authRequest<Account>('/me', {}, signal),
  login: (email: string, password: string) => authRequest<Account>('/login', jsonBody({ email, password })),
  register: (full_name: string, email: string, password: string) =>
    authRequest<Account>('/register', jsonBody({ full_name, email, password })),
  logout: () => authRequest<{ status: string }>('/logout', { method: 'POST' }),
  chatReady: (signal?: AbortSignal) => chatRequest<ChatReadiness>('/readiness', {signal}),
  conversations: (signal?: AbortSignal) => chatRequest<ChatSummary[]>('/conversations?limit=100', {signal}),
  conversation: (id: string, signal?: AbortSignal) => chatRequest<ChatConversation>(`/conversations/${encodeURIComponent(id)}`, {signal}),
  startConversation: (message: string, resourceIds: string[] = []) => chatRequest<ChatConversation>('/conversations', jsonBody({message, resource_ids:resourceIds})),
  createEmptyConversation: () => chatRequest<ChatConversation>('/conversations/blank', {method:'POST'}),
  sendChatMessage: (id: string, content: string) => chatRequest<ChatConversation>(
    `/conversations/${encodeURIComponent(id)}/messages`, jsonBody({content}),
  ),
  conversationResources: (id: string, signal?: AbortSignal) => chatRequest<ChatResource[]>(
    `/conversations/${encodeURIComponent(id)}/resources`, {signal},
  ),
  attachConversationResources: (id: string, resourceIds: string[]) => chatRequest<ChatResource[]>(
    `/conversations/${encodeURIComponent(id)}/resources`, jsonBody({resource_ids:resourceIds}),
  ),
  detachConversationResource: (id: string, resourceId: string) => chatRequest<void>(
    `/conversations/${encodeURIComponent(id)}/resources/${encodeURIComponent(resourceId)}`, {method:'DELETE'},
  ),
  resourceStatuses: (resourceIds: string[]) => {
    const query = new URLSearchParams()
    resourceIds.forEach(resourceId=>query.append('resource_ids',resourceId))
    return resourceRequest<ResourceStatus[]>(`/status?${query.toString()}`, {method:'GET'})
  },
  retryResource: (resourceId: string) => resourceRequest<ResourceStatus>(`/${encodeURIComponent(resourceId)}/process`, {method:'POST'}),
  uploadResources: (files: File[], researchId?: string) => {
    const body = new FormData()
    files.forEach(file => body.append('files', file, file.name))
    if (researchId) body.append('research_id', researchId)
    return resourceRequest<{resources: Resource[]; count: number}>(
      '', { method: 'POST', body }, 120000,
    )
  },
  associateResource: (resourceId: string, researchId: string) => resourceRequest<Resource>(`/${encodeURIComponent(resourceId)}/research`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ research_id: researchId }),
  }),
  deleteResource: (resourceId: string) => resourceRequest<void>(`/${encodeURIComponent(resourceId)}`, { method: 'DELETE' }),
}
