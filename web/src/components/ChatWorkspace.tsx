import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUp, FileText, LoaderCircle, MessageCircle, Paperclip, RotateCcw, X } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, type ChatResource, type ChatConversation } from '@/api'
import { Button } from './ui/button'

interface Props {
  id:string
  documentsAvailable:boolean
  ocrTimeoutSeconds:number
  initialMessage?:string
  initialFiles?:File[]
  onInitialStarted:()=>void
}
const acceptedExtensions = new Set(['.pdf','.png','.jpg','.jpeg','.webp'])

export default function ChatWorkspace({id,documentsAvailable,ocrTimeoutSeconds,initialMessage,initialFiles=[],onInitialStarted}:Props) {
  const [draft,setDraft] = useState(initialMessage||'')
  const [files,setFiles] = useState<File[]>(initialFiles)
  const [processing,setProcessing] = useState('')
  const [fileError,setFileError] = useState('')
  const [removing,setRemoving] = useState('')
  const pendingIds = useRef<string[]>([])
  const sentInitial = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const client = useQueryClient()
  const conversation = useQuery({
    queryKey:['conversation',id], queryFn:({signal})=>api.conversation(id,signal),
  })
  const documents = useQuery({
    queryKey:['conversation-resources',id], queryFn:({signal})=>api.conversationResources(id,signal),
    enabled:conversation.isSuccess,
  })
  const attached = documents.data||[]

  const send = useMutation({
    mutationFn:async ({content,files:selected}:{content:string;files:File[]})=>{
      const question=content.trim()||'Summarize the attached documents and highlight their main points.'
      let ids=pendingIds.current
      if(!ids.length&&selected.length){
        setProcessing('Uploading documents…')
        const uploaded=await api.uploadResources(selected)
        ids=uploaded.resources.map(resource=>resource.resource_id)
        pendingIds.current=ids
      }
      if(ids.length){
        setProcessing('Attaching documents to this chat…')
        await api.attachConversationResources(id,ids)
        pendingIds.current=[]
        setFiles([])
        await client.invalidateQueries({queryKey:['conversation-resources',id]})
      }

      let current=await api.conversationResources(id)
      client.setQueryData(['conversation-resources',id],current)
      if(current.length){
        setProcessing('Reading attached documents locally…')
        const waitMs=Math.min(15*60_000,Math.max(120_000,ocrTimeoutSeconds*(current.length+1)*1000))
        const deadline=Date.now()+waitMs
        while(true){
          const statuses=await api.resourceStatuses(current.map(row=>row.resource_id))
          const byId=new Map(statuses.map(row=>[row.resource_id,row]))
          current=current.map(row=>({...row,...byId.get(row.resource_id)}))
          client.setQueryData<ChatResource[]>(['conversation-resources',id],current)
          const failed=current.find(row=>row.processing_status==='failed')
          if(failed){
            throw new Error(`${failed.original_filename} could not be processed. Retry it or remove it from this chat.`)
          }
          if(current.every(row=>row.processing_status==='processed'||row.processing_status==='partially_processed')) break
          if(Date.now()>=deadline) throw new Error('Document processing is taking longer than expected. The files remain attached; try sending again shortly.')
          await new Promise(resolve=>setTimeout(resolve,1500))
        }
      }
      setProcessing('')
      return api.sendChatMessage(id,question)
    },
    onSuccess: data=>{
      client.setQueryData<ChatConversation>(['conversation',id],data)
      client.invalidateQueries({queryKey:['conversation-resources',id]})
      client.invalidateQueries({queryKey:['conversations']})
      setDraft('')
      setFiles([])
      setProcessing('')
      setFileError('')
    },
    onError:()=>setProcessing(''),
  })

  const remove = useMutation({
    mutationFn:(resourceId:string)=>api.detachConversationResource(id,resourceId),
    onMutate:setRemoving,
    onSuccess:()=>client.invalidateQueries({queryKey:['conversation-resources',id]}),
    onSettled:()=>setRemoving(''),
  })
  const retry = useMutation({
    mutationFn:api.retryResource,
    onSuccess:()=>client.invalidateQueries({queryKey:['conversation-resources',id]}),
  })

  const messages = conversation.data?.messages||[]
  useEffect(()=>{bottom.current?.scrollIntoView({behavior:'smooth',block:'end'})},[messages.length,send.isPending])
  useEffect(()=>{
    if(sentInitial.current||(!initialMessage&&!initialFiles.length))return
    sentInitial.current=true
    onInitialStarted()
    if(initialMessage)send.mutate({content:initialMessage,files:initialFiles})
  },[initialMessage,initialFiles,onInitialStarted])

  function addFiles(fileList:FileList|null){
    if(!fileList?.length)return
    const selected=Array.from(fileList)
    const invalid=selected.find(file=>!acceptedExtensions.has(file.name.slice(file.name.lastIndexOf('.')).toLowerCase()))
    if(invalid){setFileError(`${invalid.name} is not supported. Choose PDF, PNG, JPG, JPEG, or WebP files.`);if(fileInput.current)fileInput.current.value='';return}
    if(attached.length+files.length+selected.length>5){setFileError('A chat can include up to five documents.');if(fileInput.current)fileInput.current.value='';return}
    setFiles(current=>[...current,...selected])
    setFileError('')
    if(fileInput.current)fileInput.current.value=''
  }
  function submit(){
    if((draft.trim()||files.length||pendingIds.current.length)&&!send.isPending){
      send.mutate({content:draft.trim()||'Summarize the attached documents and highlight their main points.',files})
    }
  }

  if(conversation.isPending)return <div className="load-screen">Opening chat…</div>
  if(conversation.isError)return <div className="load-screen flex-col gap-3">
    <p role="alert">{conversation.error.message}</p><Button variant="outline" onClick={()=>conversation.refetch()}>Try again</Button>
  </div>

  return <div className="chat-workspace fade-in">
    <div className="chat-title"><span><MessageCircle size={17}/>{conversation.data.title}</span><small>Chat</small></div>
    <section className="chat-messages" aria-label="Conversation" aria-live="polite">
      {messages.map(message=><article key={message.message_id} className={`chat-message ${message.role}`}>
        {message.role==='assistant'?<div className="chat-markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content}</ReactMarkdown></div>:<p>{message.content}</p>}
      </article>)}
      {send.isPending&&<article className="chat-message assistant" aria-label="Assistant is working">
        <LoaderCircle size={17} className="animate-spin text-brand"/><span>{processing||'Thinking…'}</span>
      </article>}
      <div ref={bottom}/>
    </section>

    {(attached.length>0||files.length>0)&&<div className="chat-documents" aria-label="Attached documents">
      {attached.map(row=><div key={row.resource_id} className="chat-document">
        <FileText size={15}/><span className="chat-document-name" title={row.original_filename}>{row.original_filename}</span>
        <small className={`chat-document-status ${row.processing_status}`}>{row.processing_status.replaceAll('_',' ')}</small>
        {row.processing_status==='failed'&&<button type="button" className="chat-document-action" disabled={retry.isPending}
          aria-label={`Retry processing ${row.original_filename}`} title="Retry local text extraction" onClick={()=>retry.mutate(row.resource_id)}><RotateCcw size={14}/></button>}
        <button type="button" className="chat-document-action" disabled={send.isPending||removing===row.resource_id}
          aria-label={`Remove ${row.original_filename} from chat`} title="Remove from chat" onClick={()=>remove.mutate(row.resource_id)}>
          {removing===row.resource_id?<LoaderCircle size={14} className="animate-spin"/>:<X size={14}/>}
        </button>
      </div>)}
      {files.map((file,index)=><div key={`${file.name}-${file.size}-${file.lastModified}-${index}`} className="chat-document pending">
        <FileText size={15}/><span className="chat-document-name" title={file.name}>{file.name}</span><small>ready to upload</small>
        <button type="button" className="chat-document-action" aria-label={`Remove ${file.name}`}
          disabled={send.isPending} onClick={()=>setFiles(current=>current.filter((_,i)=>i!==index))}><X size={14}/></button>
      </div>)}
      <p>Extracted text is processed locally, then sent to Gemini with your question.</p>
    </div>}

    <div className="chat-compose-wrap">
      {(send.isError||remove.isError||retry.isError||fileError)&&<div className="error-box" role="alert">
        {fileError||send.error?.message||remove.error?.message||retry.error?.message}
      </div>}
      {documents.isError&&<div className="error-box" role="alert">Could not load attached documents. Refresh the chat.</div>}
      <form className="chat-compose" onSubmit={event=>{event.preventDefault();submit()}}>
        <textarea aria-label="Message" placeholder="Ask a follow-up or a question about your documents…" rows={2} maxLength={4000}
          value={draft} disabled={send.isPending} onChange={event=>setDraft(event.target.value)}
          onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();submit()}}}/>
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            {documentsAvailable&&<>
              <input ref={fileInput} className="sr-only" type="file" multiple
                accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp"
                aria-label="Choose documents to analyze" disabled={send.isPending} onChange={event=>addFiles(event.currentTarget.files)}/>
              <button type="button" className="attach-button" disabled={send.isPending||attached.length+files.length>=5}
                onClick={()=>fileInput.current?.click()}><Paperclip size={15}/><span>Add files</span></button>
            </>}
            <span className="text-xs text-muted-foreground">Enter to send · Shift + Enter for a new line</span>
          </div>
          <button className="send" type="submit" aria-label="Send message"
            disabled={(!draft.trim()&&!files.length&&!pendingIds.current.length)||send.isPending}>
            {send.isPending?<LoaderCircle className="animate-spin" size={19}/>:<ArrowUp size={22}/>}
          </button>
        </div>
      </form>
      {!documentsAvailable&&<p className="chat-disclaimer">Document processing is unavailable right now.</p>}
      <p className="chat-disclaimer">Folio can make mistakes. Check important information against the sources.</p>
    </div>
  </div>
}
